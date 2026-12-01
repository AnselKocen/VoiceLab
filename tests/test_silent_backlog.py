"""Fast VAD-silence catch-up cannot evict queued words or retain long delays."""
import importlib.util
import unittest


HAS_NUMPY = importlib.util.find_spec('numpy') is not None


@unittest.skipUnless(HAS_NUMPY, 'Run using the project audio runtime')
class SilentBacklogTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from backend.engine import RenderBuffer
        self.np = np
        self.buffer = RenderBuffer(3000, sample_rate=1000)

    def test_catching_up_on_silence_does_not_evict_waiting_words(self):
        voice = self.np.full(2800, .4, dtype=self.np.float32)
        self.buffer.put(voice)
        for _ in range(8):
            self.assertEqual(self.buffer.put(self.np.zeros(1000, dtype=self.np.float32), discardable=True), 0)
        self.assertEqual(self.buffer.count, len(voice))
        self.assertEqual(self.buffer.dropped_frames, 0)
        self.assertEqual(self.buffer.skipped_silence_frames, 8000)

        out = self.np.empty((2800, 1), dtype=self.np.float32)
        self.assertEqual(self.buffer.render(out), 0)
        self.np.testing.assert_allclose(out[8:, 0], voice[8:])
        self.assertEqual(self.buffer.count, 0)

    def test_repeated_silence_cannot_lock_queue_at_three_seconds(self):
        quiet = self.np.zeros(1000, dtype=self.np.float32)
        self.buffer.put(self.np.full(3000, .4, dtype=self.np.float32))
        self.assertEqual(self.buffer.put(quiet, discardable=True), 0)
        self.assertEqual(self.buffer.count, 3000)

        # Each pass represents one captured second and one played second;
        # short silence processing must allow the old audio to drain fully.
        for expected in (2000, 1000, 0):
            played = self.np.empty((1000, 1), dtype=self.np.float32)
            self.buffer.render(played)
            self.assertEqual(self.buffer.count, expected)
            self.buffer.put(quiet, discardable=True)
            self.assertEqual(self.buffer.count, max(expected, 250))
        for _ in range(6):
            self.buffer.put(quiet, discardable=True)
            self.assertLessEqual(self.buffer.count, 250)
        self.assertEqual(self.buffer.dropped_frames, 0)

    def test_full_voice_queue_preserves_complete_closing_fade(self):
        voice = self.np.full(3000, .4, dtype=self.np.float32)
        self.buffer.put(voice)
        closing = self.np.zeros(1000, dtype=self.np.float32)
        closing[:8] = .4 * self.np.linspace(1, 0, 8, dtype=self.np.float32)
        self.assertEqual(self.buffer.put(closing, discardable=True), 0)
        self.assertLessEqual(self.buffer.count, 3000 + 8)
        self.assertEqual(self.buffer.dropped_frames, 0)
        for _ in range(5):
            self.buffer.put(self.np.zeros_like(closing), discardable=True)
        self.assertLessEqual(self.buffer.count, 3000 + 8)

        # Read through the closing fade and into hardware-clocked silence.
        out = self.np.empty((3100, 1), dtype=self.np.float32)
        self.buffer.render(out)
        self.np.testing.assert_allclose(out[8:3000, 0], voice[8:])
        self.np.testing.assert_allclose(out[3000:3008, 0], closing[:8], atol=1e-7)
        self.np.testing.assert_array_equal(out[3008:, 0], 0)
        self.assertLess(float(self.np.max(self.np.abs(self.np.diff(out[:, 0])))), .1)

    @unittest.skipUnless(importlib.util.find_spec('scipy'), 'Requires the audio runtime')
    def test_device_resampling_preserves_the_short_filter_tail_without_evicting_voice(self):
        from scipy.signal import resample_poly
        from backend.engine import RenderBuffer
        source = self.np.zeros(48000, dtype=self.np.float32)
        source[:384] = .4 * self.np.linspace(1, 0, 384, dtype=self.np.float32)
        for rate, numerator, denominator in ((44100, 147, 160), (24000, 1, 2)):
            with self.subTest(rate=rate):
                buffer = RenderBuffer(rate * 3, sample_rate=rate)
                buffer.put(self.np.full(rate * 3, .4, dtype=self.np.float32))
                closing = resample_poly(source, numerator, denominator)
                self.assertEqual(buffer.put(closing, discardable=True), 0)
                self.assertEqual(buffer.dropped_frames, 0)
                self.assertLessEqual(buffer.count, rate * 3 + round(rate * .016))


if __name__ == '__main__':
    unittest.main()
