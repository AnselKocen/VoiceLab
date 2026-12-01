"""Blocking-output writer checks; never opens or records an audio device."""
import importlib.util
import threading
import time
import unittest


HAS_NUMPY = importlib.util.find_spec('numpy') is not None


class FakeBlockingStream:
    def __init__(self):
        self.active = False
        self.start_calls = 0
        self.abort_calls = 0
        self.chunks = []
        self.written = threading.Event()
        self.unblock = threading.Event()
        self.block_writes = False
        self.error = None
        self.underflows = []

    def start(self):
        self.start_calls += 1
        self.active = True

    def write(self, audio):
        if self.error is not None:
            raise self.error
        if self.block_writes:
            self.unblock.wait(2)
            if not self.active:
                raise RuntimeError('stream aborted')
        self.chunks.append(audio.copy())
        self.written.set()
        # Bound fake clock speed and captured memory without any actual I/O.
        self.unblock.wait(.003)
        return self.underflows.pop(0) if self.underflows else False

    def abort(self):
        self.abort_calls += 1
        self.active = False
        self.unblock.set()


@unittest.skipUnless(HAS_NUMPY, 'Run using the project audio runtime')
class BlockingPlaybackTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from backend.engine import RenderBuffer
        from backend.playback import BlockingPlayback
        self.np = np
        self.stream = FakeBlockingStream()
        self.buffer = RenderBuffer(48000)
        self.stop_event = threading.Event()
        self.errors = []
        self.writer = BlockingPlayback(self.stream, self.buffer, channels=2, samplerate=48000,
                                       stop_event=self.stop_event, error_callback=self.errors.append,
                                       quantum_ms=10)

    def tearDown(self):
        self.writer.stop()

    def feed(self, value=.25, frames=480):
        self.buffer.put(self.np.full(frames, value, dtype=self.np.float32))

    def wait_writes(self, count):
        deadline = time.monotonic() + 2
        while self.writer.snapshot()['playback_writes'] < count and time.monotonic() < deadline:
            self.stream.written.wait(.01)
            self.stream.written.clear()
        self.assertGreaterEqual(self.writer.snapshot()['playback_writes'], count)

    def test_waits_for_model_preroll_then_writes_converted_frames(self):
        self.writer.start()
        self.assertFalse(self.stream.written.wait(.025))
        self.feed()
        self.buffer.ready_at = time.perf_counter() + .035
        self.assertFalse(self.stream.written.wait(.015))
        self.wait_writes(1)
        first = self.stream.chunks[0]
        self.assertEqual(first.shape, (480, 2))
        self.assertEqual(first.dtype, self.np.float32)
        self.np.testing.assert_allclose(first, .25)
        self.assertEqual(self.stream.start_calls, 1)
        self.assertEqual(self.errors, [])

    def test_underflow_writes_silence_without_replaying_a_previous_word(self):
        self.feed(.4)
        self.writer.start()
        self.wait_writes(3)
        self.np.testing.assert_allclose(self.stream.chunks[0], .4)
        self.np.testing.assert_equal(self.stream.chunks[1], 0)
        self.np.testing.assert_equal(self.stream.chunks[2], 0)
        state = self.writer.snapshot()
        self.assertGreaterEqual(state['output_buffer_underruns'], 1)
        self.assertGreaterEqual(state['playback_frames_written'], 3 * 480)

    def test_stop_aborts_blocked_write_and_joins_without_false_error(self):
        self.feed()
        self.stream.block_writes = True
        self.writer.start()
        deadline = time.monotonic() + 1
        while not self.writer.snapshot()['playback_active'] and time.monotonic() < deadline:
            time.sleep(.002)
        self.writer.stop()
        self.assertFalse(self.writer.thread.is_alive())
        self.assertGreaterEqual(self.stream.abort_calls, 1)
        self.assertEqual(self.errors, [])
        self.assertFalse(self.writer.snapshot()['playback_active'])

    def test_write_failure_sets_stop_and_reports_once(self):
        self.feed()
        self.stream.error = RuntimeError('headphones disconnected')
        self.writer.start()
        self.writer.thread.join(timeout=2)
        self.assertFalse(self.writer.thread.is_alive())
        self.assertTrue(self.stop_event.is_set())
        self.assertEqual(len(self.errors), 1)
        self.assertIn('disconnected', self.writer.snapshot()['playback_error'])
        self.assertEqual(self.writer.snapshot()['playback_frames_written'], 0)

    def test_driver_startup_underflow_is_distinct_from_later_interruptions(self):
        self.feed(frames=480 * 4)
        self.stream.underflows = [True, True, False]
        self.writer.start()
        self.wait_writes(3)
        state = self.writer.snapshot()
        self.assertEqual(state['startup_underflows'], 1)
        self.assertEqual(state['output_underflows'], 1)
        self.assertEqual(state['output_underflows_total'], 2)

    def test_parent_can_start_stream_before_writer(self):
        self.feed()
        self.stream.start()
        self.writer.start(start_stream=False)
        self.wait_writes(1)
        self.assertEqual(self.stream.start_calls, 1)


if __name__ == '__main__':
    unittest.main()
