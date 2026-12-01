"""Playback continuity contracts with generated samples, no audio device."""
import importlib.util
import unittest
from unittest import mock

HAS_NUMPY = importlib.util.find_spec('numpy') is not None


@unittest.skipUnless(HAS_NUMPY, 'Run with the project audio runtime installed')
class PlaybackContinuityTests(unittest.TestCase):
    def test_overflow_trims_only_excess_and_preserves_fifo_remainder(self):
        import numpy as np
        from backend.engine import RenderBuffer
        buffer = RenderBuffer(12)
        buffer.put(np.arange(8, dtype=np.float32))
        consumed = np.empty((3, 1), dtype=np.float32)
        buffer.render(consumed)
        np.testing.assert_equal(consumed[:, 0], [0, 1, 2])

        self.assertTrue(buffer.put(np.arange(10, 20, dtype=np.float32)))
        self.assertEqual(buffer.dropped_frames, 3)
        self.assertEqual(buffer.count, 12)
        out = np.empty((12, 2), dtype=np.float32)
        self.assertEqual(buffer.render(out), 0)
        expected = [6, 7] + list(range(10, 20))
        np.testing.assert_equal(out[:, 0], expected)
        np.testing.assert_equal(out[:, 1], expected)
        self.assertEqual(buffer.count, 0)

    def test_oversized_put_keeps_latest_tail_and_future_partial_reads_stay_ordered(self):
        import numpy as np
        from backend.engine import RenderBuffer
        buffer = RenderBuffer(10)
        buffer.put(np.arange(5, dtype=np.float32))
        self.assertTrue(buffer.put(np.arange(100, 120, dtype=np.float32)))
        self.assertEqual(buffer.dropped_frames, 15)
        self.assertEqual(buffer.count, 10)

        first = np.empty((4, 1), dtype=np.float32)
        buffer.render(first)
        np.testing.assert_equal(first[:, 0], [110, 111, 112, 113])
        buffer.put(np.arange(200, 207, dtype=np.float32))
        self.assertEqual(buffer.count, 10)
        self.assertEqual(buffer.dropped_frames, 18)
        remainder = np.empty((10, 1), dtype=np.float32)
        buffer.render(remainder)
        np.testing.assert_equal(remainder[:, 0], [117, 118, 119] + list(range(200, 207)))
        self.assertEqual(buffer.count, 0)

    def test_preroll_uses_clock_without_consuming_or_repeating_audio(self):
        import numpy as np
        from backend.engine import RenderBuffer
        clock = [100.0]
        with mock.patch('backend.engine.time.perf_counter', side_effect=lambda: clock[0]):
            buffer = RenderBuffer(1000, sample_rate=1000, preroll_ms=120)
            buffer.put(np.full(100, .5, dtype=np.float32))
            out = np.ones((100, 1), dtype=np.float32)
            clock[0] = 100.119
            self.assertEqual(buffer.render(out), 0)
            np.testing.assert_equal(out, 0)
            self.assertEqual(buffer.count, 100)

            clock[0] = 100.121
            self.assertEqual(buffer.render(out), 0)
            np.testing.assert_allclose(out[8:, 0], .5)
            self.assertEqual(buffer.count, 0)
            # Exhausted audio cannot be replayed on the next callback.
            buffer.render(out)
            np.testing.assert_equal(out[8:], 0)

    def test_overflow_and_short_underrun_callbacks_have_smooth_finite_transitions(self):
        import numpy as np
        from backend.engine import RenderBuffer
        buffer = RenderBuffer(1024, sample_rate=48000)
        played = []

        def render(frames):
            out = np.empty((frames, 1), dtype=np.float32)
            buffer.render(out)
            played.append(out[:, 0].copy())

        buffer.put(np.full(1024, .5, dtype=np.float32))
        render(512)  # Startup ramp ends at the steady source level.
        buffer.put(np.full(1024, -.5, dtype=np.float32))
        self.assertEqual(buffer.dropped_frames, 512)
        render(512)  # Overflow changes source polarity through a short fade.
        render(512)  # Consume the remaining audio exactly.
        render(128)  # A host callback can be shorter than the 384-frame ramp.
        render(128)
        render(128)
        output = np.concatenate(played)
        self.assertTrue(np.isfinite(output).all())
        self.assertLessEqual(float(np.max(np.abs(output))), .50001)
        self.assertLess(float(np.max(np.abs(np.diff(output)))), .02)
        self.assertEqual(buffer.count, 0)

    def test_equal_input_output_clock_does_not_accumulate_delay_across_30_blocks(self):
        import numpy as np
        from backend.engine import RenderBuffer
        sample_rate, frames = 48000, 480
        buffer = RenderBuffer(frames * 3, sample_rate=sample_rate)
        expected, played = [], []
        for block_index in range(30):
            positions = np.arange(block_index * frames, (block_index + 1) * frames)
            chunk = (.2 * np.sin(2 * np.pi * 173 * positions / sample_rate)).astype(np.float32)
            self.assertFalse(buffer.put(chunk))
            out = np.empty((frames, 1), dtype=np.float32)
            self.assertEqual(buffer.render(out), 0)
            self.assertEqual(buffer.count, 0)
            expected.append(chunk)
            played.append(out[:, 0].copy())
        self.assertEqual(buffer.dropped_frames, 0)
        # Only the initial startup ramp changes the samples, never the later
        # words or their order. Output length exactly follows the input clock.
        np.testing.assert_allclose(np.concatenate(played)[frames:], np.concatenate(expected)[frames:], atol=1e-7)


if __name__ == '__main__':
    unittest.main()
