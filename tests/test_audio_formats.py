"""Device-format negotiation uses simulated devices and never opens a mic."""
import importlib.util
import unittest
from unittest import mock

from backend.audio_formats import resolve_device_id


HAS_AUDIO = all(importlib.util.find_spec(name) is not None for name in ('numpy', 'scipy', 'sounddevice'))


@unittest.skipUnless(HAS_AUDIO, 'Run using the project audio runtime')
class AudioFormatTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from backend.engine import AudioSession
        self.np = np
        self.available = [
            dict(id=2, name='MacBook Pro麦克风', input_channels=1, output_channels=0, sample_rate=48000, is_virtual=False),
            dict(id=7, name='测试 AirPods', input_channels=0, output_channels=2, sample_rate=44100, is_virtual=False),
        ]
        self.output_rate = 44100
        self.output_channels = 2
        self.opened_inputs = []
        self.opened_outputs = []

        class Engine:
            reference_path = 'reference.wav'
            device_name = 'simulated model'
            def prepare(self, config):
                pass

        class Stream:
            active = False
            def __init__(self, **options):
                self.options = options
            def start(self):
                self.active = True
            def abort(self):
                self.active = False
            def close(self):
                self.active = False

        class Playback:
            def __init__(self, stream, buffer, channels, rate, stopping, error):
                self.stream = stream
                self.samplerate = rate
                self.channels = channels
            def start(self):
                self.stream.start()
            def stop(self):
                self.stream.abort()

        self.session = AudioSession(Engine(), mock.Mock())
        # Startup format tests need no neural or I/O worker loop.
        self.session._convert_loop = lambda: None
        def input_stream(**options):
            stream = Stream(**options)
            self.opened_inputs.append(stream)
            return stream
        def output_stream(**options):
            stream = Stream(**options)
            self.opened_outputs.append(stream)
            return stream
        def check_input(**options):
            if options['samplerate'] != 48000 or options['channels'] != 1:
                raise RuntimeError('input only supports native 48 kHz mono')
        def check_output(**options):
            if options['samplerate'] != self.output_rate or options['channels'] != self.output_channels:
                raise RuntimeError('output format is not supported')
        self.patches = [
            mock.patch('backend.engine.make_speech_gate', return_value=None),
            mock.patch('backend.engine.devices', side_effect=lambda: [dict(d) for d in self.available]),
            mock.patch('sounddevice.check_input_settings', side_effect=check_input),
            mock.patch('sounddevice.check_output_settings', side_effect=check_output),
            mock.patch('sounddevice.InputStream', side_effect=input_stream),
            mock.patch('sounddevice.OutputStream', side_effect=output_stream),
            mock.patch('backend.playback.BlockingPlayback', Playback),
        ]
        for patch in self.patches:
            patch.start()
        self.payload = dict(mode='monitor', input_device=2, output_device=7,
                            input_device_name='MacBook Pro麦克风', output_device_name='测试 AirPods',
                            preset=dict(steps=30, cfg=1, block_ms=1000, context_ms=1000, crossfade_ms=100))

    def tearDown(self):
        self.session.stop()
        for patch in reversed(self.patches):
            patch.stop()

    def test_input_48k_and_output_44k1_use_independent_streams_and_exact_output_length(self):
        result = self.session.start(self.payload)
        self.assertEqual(result['input_sample_rate'], 48000)
        self.assertEqual(result['output_sample_rate'], 44100)
        self.assertEqual(result['output_channels'], 2)
        self.assertEqual(self.opened_inputs[0].options['samplerate'], 48000)
        self.assertEqual(self.opened_outputs[0].options['samplerate'], 44100)
        self.assertEqual(self.session.converter.frames, 48000)
        self.assertEqual(self.session.output.limit, 44100 * 6)
        self.assertEqual(self.session.playbacks[0].samplerate, 44100)
        wave = (.1 * self.np.sin(2 * self.np.pi * 200 * self.np.arange(48000) / 48000)).astype(self.np.float32)
        converted = self.session._resample_output(wave, 44100)
        self.assertEqual(len(converted), 44100)
        self.assertEqual(converted.dtype, self.np.float32)
        self.assertAlmostEqual(float(self.np.sqrt(self.np.mean(converted ** 2))), .1 / (2 ** .5), places=3)

    def test_bluetooth_native_24k_can_fall_back_from_stereo_to_mono(self):
        self.available[1]['sample_rate'] = 24000
        self.output_rate = 24000
        self.output_channels = 1
        result = self.session.start(self.payload)
        self.assertEqual(result['output_sample_rate'], 24000)
        self.assertEqual(result['output_channels'], 1)
        self.assertEqual(self.opened_outputs[0].options['channels'], 1)
        self.assertEqual(self.session.output.sample_rate, 24000)
        self.assertEqual(self.session.output.limit, 24000 * 6)
        converted = self.session._resample_output(self.np.ones(48000, dtype=self.np.float32) * .1, 24000)
        self.assertEqual(len(converted), 24000)

    def test_expected_headphones_name_does_not_fall_back_to_reused_speaker_id(self):
        self.available[1]['name'] = 'MacBook Pro扬声器'
        with self.assertRaisesRegex(ValueError, '已断开'):
            self.session.start(self.payload)
        self.assertEqual(self.opened_inputs, [])
        self.assertEqual(self.opened_outputs, [])
        # A fresh index is selected only when the expected named output exists.
        fresh = {4: dict(self.available[1], id=4, name='测试 AirPods')}
        self.assertEqual(resolve_device_id(fresh, 7, '测试 AirPods', 'output'), 4)

    def test_equal_rates_preserve_the_exact_converted_pcm(self):
        self.available[1]['sample_rate'] = self.output_rate = 48000
        self.session.start(self.payload)
        audio = self.np.array([-.5, 0, .1, .8], dtype=self.np.float32)
        result = self.session._resample_output(audio, 48000)
        self.assertIs(result, audio)
        self.np.testing.assert_array_equal(result, audio)
        self.assertEqual(self.session.converter.config['diffusion_steps'], 30)
        self.assertEqual(self.session.converter.config['inference_cfg_rate'], 1)

    def test_model_warmup_finishes_before_any_audio_stream_opens(self):
        def warm(config, sample_rate):
            self.assertEqual(self.opened_inputs, [])
            self.assertEqual(self.opened_outputs, [])
            self.assertEqual(config['diffusion_steps'], 30)
            self.assertEqual(sample_rate, 48000)
        self.session.engine.warm_stream = mock.Mock(side_effect=warm)
        self.session.start(self.payload)
        self.session.engine.warm_stream.assert_called_once()
        self.assertEqual(len(self.opened_inputs), 1)

    def test_warmup_error_does_not_open_the_microphone(self):
        self.session.engine.warm_stream = mock.Mock(side_effect=RuntimeError('warmup failed'))
        with self.assertRaisesRegex(RuntimeError, 'warmup failed'):
            self.session.start(self.payload)
        self.assertEqual(self.opened_inputs, [])
        self.assertEqual(self.opened_outputs, [])


if __name__ == '__main__':
    unittest.main()
