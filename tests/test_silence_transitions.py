"""Quiet speech boundaries retain the audio clock without hard output steps."""
import importlib.util
import unittest


HAS_AUDIO = all(importlib.util.find_spec(name) is not None for name in ('numpy', 'scipy'))


@unittest.skipUnless(HAS_AUDIO, 'Run with the project audio runtime')
class SilenceTransitionTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from backend.engine import ChunkConverter
        self.np = np

        class Model:
            model_sr = 48000
            calls = 0
            fail = False

            def infer(self, context, head_frames, tail_frames, return_frames, config):
                self.calls += 1
                if self.fail:
                    raise RuntimeError('conversion failed')
                # Continuous nonzero neural output makes a hard-mute step
                # obvious and is deliberately different from the mic input.
                return np.full(return_frames * self.model_sr // 50, .6, dtype=np.float32)

        self.model = Model()
        self.converter = ChunkConverter(self.model, dict(block_ms=160, gate_db=-50), 48000)
        self.voice = np.full(self.converter.frames, .2, dtype=np.float32)
        self.quiet = np.zeros(self.converter.frames, dtype=np.float32)

    def enter_gate(self):
        self.converter.process(self.voice)
        closing_tail = self.converter.process(self.quiet)
        muted = self.converter.process(self.quiet)
        return closing_tail, muted

    def test_gate_closes_smoothly_without_repeating_a_spoken_block(self):
        tail, muted = self.enter_gate()
        n = self.converter.gate_ramp_frames
        self.assertEqual(len(muted), self.converter.frames)
        self.assertAlmostEqual(float(muted[0]), float(tail[-1]), places=6)
        self.assertEqual(float(muted[n - 1]), 0)
        self.np.testing.assert_equal(muted[n:], 0)
        self.assertLess(float(self.np.max(self.np.abs(self.np.diff(muted)))), .01)
        self.assertTrue(self.np.all(self.np.diff(muted[:n]) <= 0))
        self.assertEqual(self.model.calls, 2)

    def test_sustained_silence_stays_silent_and_preserves_elapsed_samples(self):
        self.enter_gate()
        old_context = self.converter.context.copy()
        silent = [self.converter.process(self.quiet) for _ in range(3)]
        for block in silent:
            self.assertEqual(len(block), self.converter.frames)
            self.np.testing.assert_equal(block, 0)
        # Silence moves through the same semantic time window as live speech.
        shifted = 3 * (self.converter.frames // 3)
        self.np.testing.assert_allclose(self.converter.context[:-shifted], old_context[shifted:])
        self.np.testing.assert_equal(self.converter.context[-shifted:], 0)
        self.assertEqual(self.model.calls, 2)

    def test_resuming_speech_fades_in_without_shortening_the_stream(self):
        self.enter_gate()
        resumed = self.converter.process(self.voice)
        self.assertEqual(len(resumed), self.converter.frames)
        self.assertEqual(float(resumed[0]), 0)
        self.assertLess(float(self.np.max(self.np.abs(self.np.diff(resumed)))), .01)
        self.assertGreater(float(resumed[-1]), .5)
        self.assertFalse(self.converter.gate_muted)
        self.assertEqual(self.model.calls, 3)

    def test_resuming_model_error_propagates_without_original_voice(self):
        self.enter_gate()
        self.model.fail = True
        with self.assertRaisesRegex(RuntimeError, 'conversion failed'):
            self.converter.process(self.voice)
        self.assertTrue(self.converter.gate_muted)


if __name__ == '__main__':
    unittest.main()
