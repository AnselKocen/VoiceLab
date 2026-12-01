"""Service contracts that do not require a model, a microphone, or a driver."""
import http.client
import json
import math
import tempfile
import threading
import unittest
import wave
from concurrent.futures import Future
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from backend.server import Handler, Service
from backend.storage import DEFAULT_PRESET, Store


class LocalFixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / '参考声音.wav'
        with wave.open(str(self.source), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b'\x00\x00' * 1600)

    def tearDown(self):
        self.temp.cleanup()


class StoreTests(LocalFixture):
    def setUp(self):
        super().setUp()
        self.store = Store(self.root / 'library')
        self.voice = self.store.import_voice(self.source, '  测试声线  ')

    def test_import_copies_the_reference_and_preserves_original(self):
        copied = Path(self.voice['reference_path'])
        self.assertEqual(self.voice['name'], '测试声线')
        self.assertNotEqual(copied, self.source)
        self.assertEqual(copied.read_bytes(), self.source.read_bytes())
        self.assertEqual(copied.stat().st_mode & 0o777, 0o600)
        self.source.unlink()
        self.assertTrue(copied.exists())

    def test_empty_and_unsupported_reference_files_are_rejected(self):
        for filename, content in [('empty.wav', b''), ('settings.json', b'{}')]:
            source = self.root / filename
            source.write_bytes(content)
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                self.store.import_voice(source, '测试')
        self.assertEqual(len(self.store.snapshot()['voices']), 1)

    def test_failed_import_write_rolls_back_copied_audio(self):
        files_before = set(self.store.voices_dir.iterdir())
        with mock.patch.object(self.store, '_write', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.store.import_voice(self.source, '无法保存')
        self.assertEqual(set(self.store.voices_dir.iterdir()), files_before)
        self.assertEqual(len(self.store.snapshot()['voices']), 1)

    def test_preset_defaults_and_edits_persist(self):
        preset = self.store.save_preset(dict(name='日常通话', voice_id=self.voice['id']))
        for field, value in DEFAULT_PRESET.items():
            self.assertEqual(preset[field], value)
        updated = self.store.save_preset(dict(preset, name='游戏聊天', steps=6, block_ms=319))
        self.assertEqual(updated['id'], preset['id'])
        self.assertEqual(updated['block_ms'], 320)
        restored = Store(self.store.root).snapshot()
        self.assertEqual(restored['presets'], [updated])
        self.assertEqual(restored['voices'], [self.voice])
        self.assertEqual(self.store.path.stat().st_mode & 0o777, 0o600)

    def test_unsafe_or_non_numeric_preset_values_are_rejected(self):
        invalid = [('steps', 0), ('steps', 31), ('steps', True), ('cfg', math.nan),
                   ('cfg', math.inf), ('cfg', -0.1), ('block_ms', 80),
                   ('crossfade_ms', 200), ('context_ms', 0), ('gate_db', 0),
                   ('gain_db', 13), ('gain_db', '12')]
        for field, value in invalid:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                self.store.save_preset(dict(name='无效预设', voice_id=self.voice['id'], **{field: value}))
        self.assertEqual(self.store.snapshot()['presets'], [])

    def test_missing_reference_or_removed_preset_cannot_be_saved(self):
        with self.assertRaises(ValueError):
            self.store.save_preset(dict(name='无效', voice_id='missing'))
        with self.assertRaises(ValueError):
            self.store.save_preset(dict(id='missing', name='无效', voice_id=self.voice['id']))

    def test_delete_reference_cascades_only_its_own_presets(self):
        other_voice = self.store.import_voice(self.source, '另一个声线')
        self.store.save_preset(dict(name='删除', voice_id=self.voice['id']))
        preserved = self.store.save_preset(dict(name='保留', voice_id=other_voice['id']))
        self.store.delete_voice(self.voice['id'])
        self.assertFalse(Path(self.voice['reference_path']).exists())
        self.assertTrue(self.source.exists())
        self.assertEqual(self.store.snapshot()['presets'], [preserved])
        self.assertEqual(Store(self.store.root).snapshot()['voices'], [other_voice])

    def test_snapshot_changes_cannot_mutate_the_library(self):
        snapshot = self.store.snapshot()
        snapshot['voices'][0]['name'] = '外部修改'
        self.assertEqual(self.store.voice(self.voice['id'])['name'], '测试声线')


class ServiceTests(LocalFixture):
    def setUp(self):
        super().setUp()
        self.service = Service(self.root)
        self.voice = self.service.store.import_voice(self.source, '测试')
        self.preset = self.service.store.save_preset(dict(name='通话', voice_id=self.voice['id']))
        self.service.engine['phase'] = 'ready'
        self.service.voice_id = self.voice['id']
        self.service.devices = [
            dict(id=1, name='MacBook Pro 麦克风', input_channels=1, output_channels=0, is_virtual=False),
            dict(id=2, name='耳机', input_channels=0, output_channels=2, is_virtual=False),
            dict(id=3, name='BlackHole 2ch', input_channels=2, output_channels=2, is_virtual=True),
        ]
        self.service.rpc = mock.Mock(return_value={'running': True})
        self.start_payload = dict(preset_id=self.preset['id'], input_device=1, output_device=3)

    def tearDown(self):
        self.service.close()
        super().tearDown()

    def test_start_requires_matching_loaded_reference(self):
        for phase, voice_id in [('idle', self.voice['id']), ('loading', self.voice['id']),
                                ('error', self.voice['id']), ('ready', 'another-reference')]:
            self.service.engine['phase'] = phase
            self.service.voice_id = voice_id
            with self.subTest(phase=phase, voice=voice_id), self.assertRaises(ValueError):
                self.service.start(self.start_payload)
        self.service.rpc.assert_not_called()

    def test_start_refuses_physical_speaker_output_and_audio_feedback(self):
        for input_device, output_device in [(1, 2), (1, 99), (3, 3), (3, 2), (2, 3)]:
            with self.subTest(input=input_device, output=output_device), self.assertRaises(ValueError):
                self.service.start(dict(self.start_payload, input_device=input_device, output_device=output_device))
        self.service.rpc.assert_not_called()

    def test_start_refuses_virtual_or_missing_monitor(self):
        for monitor in (1, 3, 99):
            with self.subTest(monitor=monitor), self.assertRaises(ValueError):
                self.service.start(dict(self.start_payload, monitor_device=monitor))
        self.service.rpc.assert_not_called()

    def test_start_passes_saved_parameters_and_explicit_devices(self):
        self.service.start(dict(self.start_payload, monitor_device=2))
        self.service.rpc.assert_called_once_with('start', dict(preset=self.preset, input_device=1,
                                                             output_device=3, monitor_device=2,
                                                             input_device_name='MacBook Pro 麦克风',
                                                             output_device_name='BlackHole 2ch', monitor_device_name='耳机'), timeout=120)

    def test_model_operation_blocks_start_and_second_job(self):
        self.service.operation.acquire()
        try:
            with self.assertRaises(ValueError):
                self.service.start(self.start_payload)
            with self.assertRaises(ValueError):
                self.service.start_job(lambda: None, '重复加载')
        finally:
            self.service.operation.release()
        self.service.rpc.assert_not_called()

    def test_load_without_runtime_fails_before_changing_current_voice(self):
        with self.assertRaises(ValueError):
            self.service.load(self.voice['id'])
        self.assertEqual(self.service.voice_id, self.voice['id'])
        self.service.rpc.assert_not_called()

    def test_preview_releases_operation_lock_after_engine_failure(self):
        self.service.rpc.side_effect = RuntimeError('模型错误')
        with self.assertRaises(RuntimeError):
            self.service.preview(dict(preset_id=self.preset['id'], source_path=str(self.source)))
        self.assertFalse(self.service.operation.locked())
        self.assertFalse(self.service.engine['previewing'])

    def test_environment_install_cannot_interrupt_a_preview(self):
        self.service.operation.acquire()
        try:
            with self.assertRaises(ValueError):
                self.service.install()
        finally:
            self.service.operation.release()
        self.assertFalse(self.service.installing)

    def test_stopping_worker_fails_outstanding_requests_immediately(self):
        pending = Future()
        self.service.pending['in-progress-preview'] = pending
        process = mock.Mock()
        process.poll.return_value = None
        self.service.worker = process
        self.service.stop_worker()
        self.assertIsNone(self.service.worker)
        self.assertEqual(self.service.pending, {})
        self.assertTrue(pending.done())
        self.assertIsInstance(pending.exception(timeout=0), RuntimeError)
        process.stdin.write.assert_called_once()
        process.wait.assert_called_once_with(timeout=4)


class APITests(LocalFixture):
    def setUp(self):
        super().setUp()
        self.service = Service(self.root)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.httpd.service = self.service
        self.httpd.token = 'local-test-token'
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)
        self.service.close()
        super().tearDown()

    def request(self, method, path, payload=None, token='local-test-token'):
        connection = http.client.HTTPConnection('127.0.0.1', self.httpd.server_port, timeout=5)
        headers = {'Content-Type': 'application/json'}
        if token is not None:
            headers['X-VoiceLab-Token'] = token
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_every_method_requires_launch_token(self):
        for method, path in [('GET', '/api/state'), ('POST', '/api/voices/import'), ('DELETE', '/api/voices/id')]:
            for token in (None, 'incorrect'):
                with self.subTest(method=method, token=token):
                    status, data = self.request(method, path, {}, token)
                    self.assertEqual(status, 401)
                    self.assertFalse(data['ok'])

    def test_initial_state_honestly_reports_uninstalled_runtime(self):
        status, data = self.request('GET', '/api/state')
        self.assertEqual(status, 200)
        self.assertFalse(data['runtime']['ready'])
        self.assertEqual(data['engine']['phase'], 'idle')
        self.assertEqual(data['voices'], [])
        self.assertEqual(data['presets'], [])
        self.assertEqual(data['devices'], [])

    def test_import_save_reload_and_delete_flow(self):
        status, data = self.request('POST', '/api/voices/import', dict(path=str(self.source), name='自定义声音'))
        self.assertEqual(status, 200)
        voice_id = data['voice']['id']
        status, data = self.request('POST', '/api/presets/save', dict(name='直播', voice_id=voice_id, steps=6))
        self.assertEqual(status, 200)
        self.assertEqual(data['preset']['steps'], 6)
        status, data = self.request('GET', '/api/state')
        self.assertEqual(len(data['voices']), 1)
        self.assertEqual(len(data['presets']), 1)
        status, data = self.request('DELETE', '/api/voices/' + voice_id)
        self.assertEqual(status, 200)
        status, data = self.request('GET', '/api/state')
        self.assertEqual(data['voices'], [])
        self.assertEqual(data['presets'], [])

    def test_invalid_payload_returns_error_without_starting_engine(self):
        for payload in ([], dict(name='缺少声线'), dict(name='错误', voice_id='missing', cfg=999)):
            with self.subTest(payload=payload):
                status, data = self.request('POST', '/api/presets/save', payload)
                self.assertEqual(status, 400)
                self.assertFalse(data['ok'])
        self.assertIsNone(self.service.worker)

    def test_running_audio_blocks_preset_change_and_voice_deletion(self):
        voice = self.service.store.import_voice(self.source, '使用中')
        self.service.engine['phase'] = 'running'
        status, data = self.request('POST', '/api/presets/save', dict(name='直播', voice_id=voice['id']))
        self.assertEqual(status, 400)
        status, data = self.request('DELETE', '/api/voices/' + voice['id'])
        self.assertEqual(status, 400)
        self.assertTrue(Path(voice['reference_path']).exists())

    def test_preview_blocks_reference_deletion(self):
        voice = self.service.store.import_voice(self.source, '试听中')
        self.service.operation.acquire()
        try:
            status, data = self.request('DELETE', '/api/voices/' + voice['id'])
        finally:
            self.service.operation.release()
        self.assertEqual(status, 400)
        self.assertTrue(Path(voice['reference_path']).exists())


if __name__ == '__main__':
    unittest.main()
