"""Continuous neural monitor routing; all audio devices are simulated."""
import importlib.util
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest import mock

from backend.server import Service


DEVICES = [
    dict(id=1, name='实体麦克风', input_channels=1, output_channels=0, sample_rate=48000, is_virtual=False),
    dict(id=2, name='耳机', input_channels=0, output_channels=2, sample_rate=48000, is_virtual=False),
    dict(id=3, name='BlackHole 2ch', input_channels=2, output_channels=2, sample_rate=48000, is_virtual=True),
    dict(id=4, name='USB 双工耳机', input_channels=1, output_channels=2, sample_rate=48000, is_virtual=False),
]
HAS_AUDIO = all(importlib.util.find_spec(name) is not None for name in ('numpy', 'scipy', 'sounddevice'))


class MonitorServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        source = root / '参考.wav'
        with wave.open(str(source), 'wb') as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b'\x00\x00' * 1600)
        self.service = Service(root)
        voice = self.service.store.import_voice(source, '测试声线')
        self.preset = self.service.store.save_preset(dict(name='高质量试听', voice_id=voice['id'],
                                                         steps=30, cfg=1, block_ms=1000, context_ms=1000))
        self.service.engine['phase'] = 'ready'
        self.service.voice_id = voice['id']
        self.service.devices = [dict(device) for device in DEVICES]
        self.service.rpc = mock.Mock(return_value={'running': True, 'mode': 'monitor'})
        self.payload = dict(mode='monitor', preset_id=self.preset['id'], input_device=1, output_device=2)

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def test_monitor_can_start_without_any_virtual_driver(self):
        self.service.devices = [d for d in self.service.devices if not d['is_virtual']]
        result = self.service.start(self.payload)
        self.assertTrue(result['running'])
        command = self.service.rpc.call_args.args[1]
        self.assertEqual(command['mode'], 'monitor')
        self.assertEqual(command['input_device'], 1)
        self.assertEqual(command['output_device'], 2)
        self.assertEqual(command['preset'], self.preset)
        self.assertEqual(command['preset']['steps'], 30)
        self.assertEqual(command['preset']['cfg'], 1)

    def test_physical_duplex_headset_is_valid_for_both_ends(self):
        self.service.start(dict(self.payload, input_device=4, output_device=4))
        command = self.service.rpc.call_args.args[1]
        self.assertEqual((command['input_device'], command['output_device']), (4, 4))

    def test_monitor_rejects_virtual_or_invalid_signal_paths(self):
        for change in (dict(output_device=3), dict(output_device=1), dict(output_device=99),
                       dict(input_device=3), dict(input_device=2), dict(input_device=99),
                       dict(mode='speaker'), dict(mode='')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.service.start(dict(self.payload, **change))
        self.service.rpc.assert_not_called()

    def test_monitor_uses_only_one_physical_output(self):
        with self.assertRaises(ValueError):
            self.service.start(dict(self.payload, monitor_device=4))
        self.service.rpc.assert_not_called()
        for absent in (None, -1, '-1', ''):
            with self.subTest(absent=absent):
                self.service.start(dict(self.payload, monitor_device=absent))
                self.assertIsNone(self.service.rpc.call_args.args[1]['monitor_device'])

    def test_chat_mode_still_requires_a_virtual_output(self):
        payload = dict(self.payload)
        payload.pop('mode')
        with self.assertRaises(ValueError):
            self.service.start(payload)
        self.service.rpc.assert_not_called()
        self.service.start(dict(payload, output_device=3, monitor_device=2))
        # Existing chat clients remain compatible and retain optional listening.
        self.service.rpc.assert_called_once_with('start', dict(preset=self.preset, input_device=1,
                                                             output_device=3, monitor_device=2,
                                                             input_device_name='实体麦克风',
                                                             output_device_name='BlackHole 2ch', monitor_device_name='耳机'), timeout=120)


class SimulatedStream:
    def __init__(self, **kwargs):
        self.options = kwargs
        self.callback = kwargs.get('callback')
        self.starts = self.aborts = self.closes = 0
        self.fail_start = False
        self.active = False
        self.block_writes = False
        self.write_error = None
        self.release_write = threading.Event()
        self.write_entered = threading.Event()
        self.written = threading.Event()
        self.converted_written = threading.Event()
        self.write_lock = threading.Lock()
        self.writes = []
        self.write_count = 0

    def start(self):
        self.starts += 1
        if self.fail_start:
            raise RuntimeError('device became unavailable')
        self.active = True

    def write(self, audio):
        import numpy as np
        self.write_entered.set()
        if self.write_error is not None:
            raise self.write_error
        if self.block_writes:
            self.release_write.wait(2)
        if not self.active:
            raise RuntimeError('stream aborted')
        with self.write_lock:
            self.writes.append(audio.copy())
            self.writes = self.writes[-32:]
            self.write_count += 1
        if float(np.min(audio)) < -.05:
            self.converted_written.set()
        self.written.set()
        # A tiny simulated device clock prevents an unbounded busy writer.
        self.release_write.wait(.003)
        return False

    def abort(self):
        self.aborts += 1
        self.active = False
        self.release_write.set()

    def close(self):
        self.closes += 1
        self.active = False
        self.release_write.set()


@unittest.skipUnless(HAS_AUDIO, 'Run with the project audio runtime installed')
class ContinuousMonitorTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from backend.engine import AudioSession
        self.np = np
        self.finished = threading.Event()
        self.error = threading.Event()
        self.events = []
        self.input_streams = []
        self.output_streams = []
        outer = self

        class ConvertedVoice:
            model_sr = 22050
            device_name = 'simulated neural engine'
            reference_path = 'reference.wav'
            calls = 0
            fail = False
            last_context = None

            def prepare(self, config):
                pass

            def infer(self, context, head_frames, tail_frames, return_frames, config):
                self.calls += 1
                self.last_context = context.copy()
                if self.fail:
                    raise RuntimeError('neural conversion failed')
                # Deliberately distinct from the positive input. The real
                # ChunkConverter resampling and SOLA path is still exercised.
                return outer.np.full(return_frames * self.model_sr // 50, -.125, dtype=outer.np.float32)

        self.engine = ConvertedVoice()

        def notify(**event):
            self.events.append(event)
            if event.get('phase') == 'running' and 'input_level' in event:
                self.finished.set()
            if event.get('phase') == 'error':
                self.error.set()

        self.session = AudioSession(self.engine, notify)
        self.patches = [
            mock.patch('backend.engine.make_speech_gate', return_value=None),
            mock.patch('backend.engine.devices', return_value=[dict(d) for d in DEVICES]),
            mock.patch('sounddevice.check_input_settings'),
            mock.patch('sounddevice.check_output_settings'),
            mock.patch('sounddevice.InputStream', side_effect=self.make_input),
            mock.patch('sounddevice.OutputStream', side_effect=self.make_output),
        ]
        for patch in self.patches:
            patch.start()
        self.payload = dict(mode='monitor', input_device=1, output_device=2,
                            preset=dict(steps=30, cfg=1, block_ms=160, context_ms=1000,
                                        crossfade_ms=40, gate_db=-80, gain_db=0))

    def tearDown(self):
        self.session.stop()
        for patch in reversed(self.patches):
            patch.stop()

    def make_input(self, **options):
        stream = SimulatedStream(**options)
        self.input_streams.append(stream)
        return stream

    def make_output(self, **options):
        stream = SimulatedStream(**options)
        self.output_streams.append(stream)
        return stream

    def capture(self, value=.4):
        frames = self.session.converter.frames
        audio = self.np.full((frames, 1), value, dtype=self.np.float32)
        self.input_streams[0].callback(audio, frames, None, None)

    def converted_playback(self):
        output = self.output_streams[0]
        self.assertTrue(output.converted_written.wait(2), 'converted samples did not reach blocking output')
        with output.write_lock:
            played = [chunk for chunk in output.writes if float(self.np.min(chunk)) < -.05]
        self.assertTrue(played)
        return self.np.concatenate(played)

    def assert_playback_stopped(self):
        for output in self.output_streams:
            count = output.write_count
            output.written.clear()
            self.assertFalse(output.written.wait(.025))
            self.assertEqual(output.write_count, count)

    def test_continuous_physical_output_contains_converted_audio_not_raw_mic(self):
        result = self.session.start(self.payload)
        self.assertEqual(result['mode'], 'monitor')
        self.assertEqual(len(self.input_streams), 1)
        self.assertEqual(len(self.output_streams), 1)
        self.assertIsNone(self.session.monitor)
        self.assertEqual(self.output_streams[0].options['device'], 2)
        self.assertIsNone(self.output_streams[0].callback)
        self.assertFalse(self.output_streams[0].written.wait(.025))
        for _ in range(2):
            self.finished.clear()
            self.output_streams[0].converted_written.clear()
            self.capture()
            self.assertTrue(self.finished.wait(2), 'continuous conversion did not run')
            result = self.converted_playback()
            self.assertLess(float(self.np.min(result)), -.1)
            self.assertLessEqual(float(self.np.max(result)), .001)
            # Ignore the resampling filter's finite boundary transient.
            self.np.testing.assert_allclose(self.engine.last_context[-1000:-32], .4, atol=.002)
        self.assertEqual(self.engine.calls, 2)

    def test_duplex_headset_opens_both_sides_and_stop_releases_them(self):
        self.session.start(dict(self.payload, input_device=4, output_device=4))
        self.assertEqual(self.input_streams[0].options['device'], 4)
        self.assertEqual(self.output_streams[0].options['device'], 4)
        self.output_streams[0].block_writes = True
        self.capture()
        self.assertTrue(self.output_streams[0].write_entered.wait(2))
        progress = self.session.thread
        writers = list(self.session.playbacks)
        self.session.stop()
        self.assertFalse(progress.is_alive())
        self.assertTrue(all(not writer.thread.is_alive() for writer in writers))
        self.assertFalse(self.session.running)
        self.assertEqual(self.session.mode, '')
        self.assertEqual(self.session.streams, [])
        for stream in self.input_streams + self.output_streams:
            self.assertGreaterEqual(stream.aborts, 1)
            self.assertEqual(stream.closes, 1)
        self.assertFalse(self.error.is_set())
        self.assert_playback_stopped()

    def test_engine_rejects_invalid_monitor_paths_before_opening_devices(self):
        for change in (dict(input_device=3), dict(output_device=3), dict(output_device=1),
                       dict(mode='invalid'), dict(monitor_device=4), dict(mode='chat')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.session.start(dict(self.payload, **change))
        self.assertEqual(self.input_streams, [])
        self.assertEqual(self.output_streams, [])
        self.assertFalse(self.session.running)

    def test_device_start_failure_releases_both_streams(self):
        original = self.make_output
        def fail_output(**options):
            stream = original(**options)
            stream.fail_start = True
            return stream
        with mock.patch('sounddevice.OutputStream', side_effect=fail_output):
            with self.assertRaisesRegex(RuntimeError, 'unavailable'):
                self.session.start(self.payload)
        self.assertFalse(self.session.running)
        self.assertEqual(self.session.mode, '')
        self.assertEqual(self.session.streams, [])
        for stream in self.input_streams + self.output_streams:
            self.assertEqual(stream.closes, 1)

    def test_model_error_stops_capture_and_leaves_silence(self):
        self.engine.fail = True
        self.session.start(self.payload)
        thread = self.session.thread
        self.capture()
        self.assertTrue(self.error.wait(2))
        thread.join(timeout=2)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.session.running)
        self.assertEqual(self.session.mode, '')
        self.assertEqual(self.session.streams, [])
        for stream in self.input_streams + self.output_streams:
            self.assertEqual(stream.closes, 1)
        self.assertFalse(self.output_streams[0].converted_written.is_set())
        self.assert_playback_stopped()

    def test_playback_failure_releases_mic_when_writer_has_already_set_stop(self):
        self.session.start(self.payload)
        progress = self.session.thread
        writers = list(self.session.playbacks)
        self.output_streams[0].write_error = RuntimeError('headphones disconnected')
        self.capture()
        self.assertTrue(self.error.wait(2))
        progress.join(timeout=2)
        for writer in writers:
            writer.thread.join(timeout=2)
            self.assertFalse(writer.thread.is_alive())
        self.assertFalse(progress.is_alive())
        self.assertFalse(self.session.running)
        self.assertEqual(self.session.streams, [])
        self.assertEqual(self.session.mode, '')
        self.assertTrue(any('播放失败' in event.get('message', '') for event in self.events))
        for stream in self.input_streams + self.output_streams:
            self.assertEqual(stream.closes, 1)
        self.assert_playback_stopped()

    def test_backlog_absorbs_short_delays_and_remains_bounded(self):
        class DeferredThread:
            def __init__(self, **kwargs):
                pass
            def start(self):
                pass
            def join(self, timeout=None):
                pass
            def is_alive(self):
                return False
        # A short delay must retain words; only exceeding the full 12-second
        # capacity invokes the bounded overflow policy. No audio device runs.
        with mock.patch('backend.engine.threading.Thread', DeferredThread):
            self.session.start(self.payload)
            for value in (.1, .2, .3):
                self.capture(value)
            self.assertEqual(self.session.incoming.qsize(), 3)
            self.assertEqual(self.session.dropped_input_blocks, 0)
            capacity = self.session.incoming.maxsize
            self.assertGreaterEqual(capacity * self.session.converter.config['block_time'], 12)
            for _ in range(capacity - 2):
                self.capture(.4)
            self.assertEqual(self.session.incoming.qsize(), capacity)
            self.assertEqual(self.session.dropped_input_blocks, 1)
            for value in (.2, .3):
                queued = self.session.incoming.get_nowait()
                self.assertIsInstance(queued, tuple)
                audio, captured_at = queued
                self.assertGreater(captured_at, 0)
                self.np.testing.assert_allclose(audio, value)


if __name__ == '__main__':
    unittest.main()
