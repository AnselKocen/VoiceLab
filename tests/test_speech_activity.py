"""Speech/noise decisions retain the capture clock without opening a mic."""
import importlib.util
import unittest


HAS_NUMPY = importlib.util.find_spec('numpy') is not None


@unittest.skipUnless(HAS_NUMPY, 'Run with the project audio runtime')
class SpeechActivityTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from backend.speech_activity import SpeechGate
        self.np = np
        self.Gate = SpeechGate

    def by_level(self):
        # A predictable speech classifier isolates buffering and boundary
        # policy from the learned detector's particular probabilities.
        return self.Gate(model=lambda frame: .95 if float(self.np.mean(frame)) > .1 else .02)

    def audio(self, *parts):
        return self.np.concatenate([self.np.full(frames * 512, amplitude, dtype=self.np.float32)
                                    for frames, amplitude in parts])

    def test_loud_stationary_fan_is_silent_when_not_classified_as_speech(self):
        gate = self.Gate(model=lambda frame: .02, floor_db=-65)
        t = self.np.arange(16000, dtype=self.np.float32) / 16000
        fan = (.02 * self.np.sin(2 * self.np.pi * 180 * t)).astype(self.np.float32)
        # This fan is much louder than the old -65 dB amplitude gate.
        self.assertGreater(float(self.np.sqrt(self.np.mean(fan ** 2))), 10 ** (-65 / 20))
        for _ in range(4):
            gate.accept(fan)
        self.np.testing.assert_array_equal(gate.envelope(0, 64000, 16000), 0)
        self.assertFalse(gate.active)
        self.assertEqual(gate.samples_seen, 64000)

    def test_a_single_noise_burst_cannot_open_but_speech_retains_its_onset(self):
        single = self.by_level()
        single.accept(self.audio((5, .02), (1, .2), (3, .02)))
        self.np.testing.assert_array_equal(single.envelope(0, 9 * 512, 16000), 0)

        speech = self.by_level()
        speech.accept(self.audio((5, .02), (2, .2)))
        mask = speech.envelope(0, 7 * 512, 16000)
        self.assertTrue(speech.active)
        # Speech starts at 160 ms. A little earlier audio is retained so a
        # 64 ms confirmation does not discard a word's first consonant.
        self.assertEqual(float(mask[50 * 16]), 0)
        self.assertEqual(float(mask[100 * 16]), 1)
        self.assertEqual(float(mask[160 * 16]), 1)

    def test_arbitrary_capture_chunks_match_a_contiguous_sample_clock(self):
        audio = self.np.concatenate((self.audio((5, .02), (7, .2), (12, .02)),
                                     self.np.full(123, .02, dtype=self.np.float32)))
        whole, streamed = self.by_level(), self.by_level()
        whole.accept(audio)
        offset = 0
        for length in (113, 320, 1024, 777, 1600, 53, 4096):
            streamed.accept(audio[offset:offset + length])
            offset += length
        streamed.accept(audio[offset:])
        self.assertEqual(streamed.samples_seen, len(audio))
        self.assertEqual(len(streamed.pending), 123)
        self.np.testing.assert_array_equal(streamed.pending, whole.pending)
        self.np.testing.assert_array_equal(streamed.envelope(0, len(audio), 16000),
                                           whole.envelope(0, len(audio), 16000))

    def test_short_pause_preserves_speech_and_release_returns_to_smooth_silence(self):
        gate = self.by_level()
        # 128 ms pause between words should not split the voice stream.
        gate.accept(self.audio((4, .02), (4, .2), (4, .02), (4, .2), (20, .02)))
        mask = gate.envelope(0, 36 * 512, 16000)
        self.np.testing.assert_array_equal(mask[260 * 16:380 * 16], 1)
        # The last word ends at 512 ms, with a 256 ms protected release.
        self.assertEqual(float(mask[700 * 16]), 1)
        fade = mask[760 * 16:768 * 16 + 1]
        self.assertGreater(float(fade[0]), .99)
        self.assertEqual(float(fade[-1]), 0)
        self.assertTrue(self.np.all(self.np.diff(fade) <= 0))
        self.np.testing.assert_array_equal(mask[768 * 16:], 0)
        self.assertLess(float(self.np.max(self.np.abs(self.np.diff(mask)))), .02)
        self.assertFalse(gate.active)

    def test_output_rate_and_query_offset_do_not_shift_speech_timing(self):
        gate = self.by_level()
        gate.accept(self.audio((4, .02), (4, .2), (20, .02)))
        # Query a nonzero absolute start, as the converter does after SOLA.
        rates = (48000, 44100)
        probes = self.np.arange(.02, .65, .001)
        masks = []
        for rate in rates:
            start = round(.0137 * rate)
            frames = round(.7 * rate)
            mask = gate.envelope(start, frames, rate)
            times = (start + self.np.arange(frames)) / rate
            masks.append(self.np.interp(probes, times, mask))
            self.assertEqual(len(mask), frames)
            self.assertEqual(mask.dtype, self.np.float32)
            # The beginning is padded to 32 ms, and silence resumes at 512 ms.
            self.assertEqual(float(self.np.interp(.02, times, mask)), 0)
            self.assertEqual(float(self.np.interp(.2, times, mask)), 1)
            self.assertGreater(float(self.np.interp(.507, times, mask)), 0)
            self.assertLess(float(self.np.interp(.507, times, mask)), 1)
            self.assertEqual(float(self.np.interp(.52, times, mask)), 0)
        self.np.testing.assert_allclose(masks[0], masks[1], atol=.0002, rtol=0)

    def test_bad_detector_results_or_errors_propagate_without_opening_gate(self):
        frame = self.np.full(512, .2, dtype=self.np.float32)
        for value in (float('nan'), float('inf'), -.01, 1.01):
            with self.subTest(probability=value):
                gate = self.Gate(model=lambda samples, value=value: value)
                with self.assertRaisesRegex(RuntimeError, '人声检测'):
                    gate.accept(frame)
                self.np.testing.assert_array_equal(gate.envelope(0, 512, 16000), 0)

        def failed_model(samples):
            raise RuntimeError('detector unavailable')

        gate = self.Gate(model=failed_model)
        with self.assertRaisesRegex(RuntimeError, 'detector unavailable'):
            gate.accept(frame)
        self.np.testing.assert_array_equal(gate.envelope(0, 512, 16000), 0)


if __name__ == '__main__':
    unittest.main()
