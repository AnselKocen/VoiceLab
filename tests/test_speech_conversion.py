"""Speech gating follows converted audio time, never the current input mask."""
import importlib.util
import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:
    np = None

from backend.engine import ChunkConverter
from backend.speech_activity import SpeechGate


@unittest.skipUnless(np is not None and importlib.util.find_spec('scipy'), 'Run with the project audio runtime')
class SpeechConversionTests(unittest.TestCase):
    class Model:
        model_sr = 48000
        calls = 0

        def infer(self, context, head_frames, tail_frames, return_frames, config):
            self.calls += 1
            # Exaggerated, nonzero synthesis in silent regions exposes leaks.
            return np.full(return_frames * self.model_sr // 50, .6, dtype=np.float32)

    def converter(self, rate=48000, probability=None):
        model = self.Model()
        gate = SpeechGate(model=probability or (lambda frame: float(np.sqrt(np.mean(frame ** 2)) > .06)), floor_db=-65)
        converter = ChunkConverter(model, dict(steps=30, cfg=1, block_ms=1000, crossfade_ms=100,
                                               context_ms=1000, gate_db=-65), rate, speech_gate=gate)
        return converter, model, gate

    def test_loud_fan_skips_inference_from_first_block_without_stopping_the_clock(self):
        converter, model, gate = self.converter(probability=lambda frame: .02)
        t = np.arange(converter.frames) / converter.sr
        fan = (.03 * np.sin(2 * np.pi * 150 * t)).astype(np.float32)
        self.assertGreater(float(np.sqrt(np.mean(fan ** 2))), 10 ** (-65 / 20))
        for _ in range(5):
            np.testing.assert_array_equal(converter.process(fan), 0)
        self.assertEqual(model.calls, 0)
        self.assertEqual(gate.samples_seen, 80000)
        self.assertEqual(converter.input_samples_seen, 240000)
        self.assertTrue(converter.noise_suppressed)
        self.assertEqual(converter.config['diffusion_steps'], 30)
        self.assertEqual(converter.config['inference_cfg_rate'], 1)

    def test_cross_block_word_uses_delayed_speech_mask_and_preserves_tail_at_both_rates(self):
        for rate in (48000, 44100):
            with self.subTest(rate=rate):
                converter, model, gate = self.converter(rate)
                audio = np.full(rate * 3, .01, dtype=np.float32)
                audio[round(rate * .9):round(rate * 1.14)] = .2
                # Fix alignment at offset 0 here; the next test exercises
                # a nonzero search result independently of resampler edges.
                with mock.patch('numpy.argmax', return_value=0):
                    blocks = [converter.process(audio[i * rate:(i + 1) * rate]) for i in range(3)]
                played = np.concatenate(blocks)
                nonzero = np.flatnonzero(played > 1e-5)
                # The first VAD voice frame starts at 896ms; onset padding
                # reaches back to 800ms. Conversion adds 160ms at offset 0.
                self.assertAlmostEqual(nonzero[0] / rate, .960, delta=.001)
                # Last voice frame ends at 1152ms, plus 256ms release and
                # the same converter delay. Tail closes at 1568ms.
                self.assertAlmostEqual(nonzero[-1] / rate, 1.568, delta=.001)
                self.assertGreater(float(np.max(blocks[0])), .5)
                self.assertGreater(float(np.max(blocks[1])), .5)
                np.testing.assert_array_equal(blocks[2], 0)
                self.assertEqual(model.calls, 2)
                self.assertEqual(len(played), 3 * rate)

    def test_sola_offset_moves_the_speech_envelope_by_the_same_amount(self):
        converter, model, _ = self.converter()
        audio = np.full(converter.frames, .01, dtype=np.float32)
        audio[round(converter.sr * .9):] = .2
        with mock.patch('numpy.argmax', return_value=480):
            output = converter.process(audio)
        nonzero = np.flatnonzero(output > 1e-5)
        self.assertAlmostEqual(nonzero[0] / converter.sr, .950, delta=.001)
        self.assertEqual(model.calls, 1)

    def test_detector_failure_does_not_run_voice_model_or_return_original_audio(self):
        def fail(frame):
            raise RuntimeError('speech detection failed')
        converter, model, _ = self.converter(probability=fail)
        with self.assertRaisesRegex(RuntimeError, 'speech detection failed'):
            converter.process(np.full(converter.frames, .2, dtype=np.float32))
        self.assertEqual(model.calls, 0)


if __name__ == '__main__':
    unittest.main()
