"""Audio buffer and fail-closed contracts. Never opens a physical microphone."""
import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HAS_NUMPY = importlib.util.find_spec('numpy') is not None


@unittest.skipUnless(HAS_NUMPY, 'Run with .venv/bin/python after installing the audio runtime')
class AudioBufferTests(unittest.TestCase):
    def test_output_underflow_is_silence(self):
        import numpy as np
        from backend.engine import RenderBuffer
        buffer = RenderBuffer(8)
        out = np.ones((6, 2), dtype=np.float32)
        buffer.put(np.array([.2, .4], dtype=np.float32))
        buffer.render(out)
        np.testing.assert_allclose(out[:2], [[.2, .2], [.4, .4]])
        np.testing.assert_equal(out[2:], 0)
        buffer.render(out)
        np.testing.assert_equal(out, 0)

    def test_slow_output_discards_old_audio_instead_of_growing_latency(self):
        import numpy as np
        from backend.engine import RenderBuffer
        buffer = RenderBuffer(4)
        self.assertFalse(buffer.put(np.array([.1, .2, .3], dtype=np.float32)))
        self.assertTrue(buffer.put(np.array([.7, .8, .9], dtype=np.float32)))
        out = np.ones((4, 1), dtype=np.float32)
        buffer.render(out)
        np.testing.assert_allclose(out[:, 0], [.3, .7, .8, .9])
        self.assertLessEqual(buffer.count, 4)

    def test_model_failure_propagates_without_original_voice_fallback(self):
        import numpy as np
        from backend.engine import ChunkConverter
        class FailedModel:
            model_sr = 22050
            def infer(self, *args):
                raise RuntimeError('neural inference failed')
        converter = ChunkConverter(FailedModel(), {}, 48000)
        with self.assertRaisesRegex(RuntimeError, 'neural inference failed'):
            converter.process(np.ones(converter.frames, dtype=np.float32) * .2)

    def test_sustained_silence_does_not_generate_vocoder_noise(self):
        import numpy as np
        from backend.engine import ChunkConverter
        class QuietModel:
            model_sr = 22050
            calls = 0
            def infer(self, *args):
                self.calls += 1
                return np.ones(22050, dtype=np.float32) * .01
        model = QuietModel()
        converter = ChunkConverter(model, {}, 48000)
        quiet = np.zeros(converter.frames, dtype=np.float32)
        converter.process(quiet)
        output = converter.process(quiet)
        self.assertEqual(model.calls, 1)
        np.testing.assert_equal(output[converter.gate_ramp_frames:], 0)
        np.testing.assert_equal(converter.process(quiet), 0)


@unittest.skipUnless(HAS_NUMPY, 'Run with .venv/bin/python after installing the audio runtime')
class RecorderTests(unittest.TestCase):
    def setUp(self):
        from backend.engine import AudioRecorder
        self.folder = tempfile.TemporaryDirectory()
        self.recorder = AudioRecorder(mock.Mock())
        self.device_patch = mock.patch('backend.engine.devices', return_value=[dict(id=7, input_channels=1, sample_rate=48000)])
        self.device_patch.start()
        self.check_patch = mock.patch('sounddevice.check_input_settings')
        self.check_patch.start()
        self.stream_patch = mock.patch('sounddevice.InputStream')
        self.stream_class = self.stream_patch.start()
        self.stream = self.stream_class.return_value

    def tearDown(self):
        self.recorder.close()
        self.stream_patch.stop()
        self.check_patch.stop()
        self.device_patch.stop()
        self.folder.cleanup()

    def start(self, filename='recording.wav'):
        self.recorder.start(dict(input_device=7, output_path=str(Path(self.folder.name) / filename)))
        return self.stream_class.call_args.kwargs['callback']

    def test_stopping_saves_actual_captured_samples_and_joins_progress_thread(self):
        import numpy as np
        import soundfile as sf
        callback = self.start()
        progress = self.recorder.thread
        callback(np.ones((12000, 1), dtype=np.float32) * .25, 12000, None, None)
        result = self.recorder.stop()
        samples, rate = sf.read(result['output_path'])
        self.assertEqual(rate, 48000)
        self.assertEqual(len(samples), 12000)
        np.testing.assert_allclose(samples, .25, atol=1 / 32768)
        self.assertFalse(progress.is_alive())
        self.stream.abort.assert_called_once()
        self.stream.close.assert_called_once()
        self.assertEqual(self.recorder.stop(), result)
        # Immediate restart must not retain the preceding progress thread.
        self.start('second.wav')
        self.assertIsNot(self.recorder.thread, progress)

    def test_capture_is_capped_and_automatically_saved_at_30_seconds(self):
        import numpy as np
        import soundfile as sf
        callback = self.start()
        progress = self.recorder.thread
        callback(np.ones((48000 * 31, 1), dtype=np.float32) * .1, 48000 * 31, None, None)
        progress.join(timeout=3)
        self.assertFalse(progress.is_alive())
        self.assertFalse(self.recorder.running)
        result = self.recorder.stop()
        self.assertEqual(result['duration_seconds'], 30)
        self.assertEqual(sf.info(result['output_path']).frames, 48000 * 30)
        self.assertEqual(self.recorder.chunks, [])

    def test_short_recording_releases_microphone_without_writing_a_file(self):
        self.start()
        with self.assertRaisesRegex(ValueError, '太短'):
            self.recorder.stop()
        self.stream.close.assert_called_once()
        self.assertFalse(self.recorder.running)
        self.assertFalse(self.recorder.saving)
        self.assertFalse((Path(self.folder.name) / 'recording.wav').exists())
        self.assertFalse(self.recorder.notify.call_args.kwargs['recording'])


if __name__ == '__main__':
    unittest.main()
