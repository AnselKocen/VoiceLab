"""Local speech detection with a sample clock shared by the voice converter.

Only a small CPU model sees microphone frames. The intervals below include
onset padding and a short release, and can be queried after the converter's
lookahead/SOLA alignment without delaying or shortening the audio stream.
"""
from collections import deque
import math
from pathlib import Path


MODEL_PATH = Path(__file__).resolve().parent / 'assets' / 'silero_vad.jit'


class SpeechGate:
    sample_rate = 16000
    frame_samples = 512

    def __init__(self, model=None, floor_db=-80, threshold=.6, release_threshold=.35,
                 start_ms=64, prepad_ms=96, release_ms=256, fade_ms=8):
        import numpy as np
        self.np = np
        if model is None:
            import torch
            if not MODEL_PATH.is_file():
                raise RuntimeError('缺少本地人声检测模型，请重新安装声线工坊运行文件')
            self.torch = torch
            self.model = torch.jit.load(str(MODEL_PATH), map_location='cpu').eval()
            self.model.reset_states()
        else:
            # An injected probability function permits deterministic boundary
            # tests without replacing voice inference or opening a microphone.
            self.torch = None
            self.model = model
        self.floor = 10 ** (floor_db / 20)
        self.threshold = threshold
        self.release_threshold = release_threshold
        self.start_frames = max(1, math.ceil(start_ms / 32))
        self.prepad = round(prepad_ms * 16)
        self.release = round(release_ms * 16)
        self.fade = max(1, round(fade_ms * 16))
        self.samples_seen = 0
        self.processed = 0
        self.pending = np.empty(0, dtype=np.float32)
        self.intervals = deque()
        self.active = False
        self.start_run = 0
        self.probability = 0.0

    def _probability(self, frame):
        if self.torch is None:
            value = float(self.model(frame))
        else:
            with self.torch.inference_mode():
                value = float(self.model(self.torch.from_numpy(frame), self.sample_rate).item())
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise RuntimeError('人声检测返回无效结果，已停止输出')
        if float(self.np.sqrt(self.np.mean(frame ** 2))) < self.floor:
            return 0.0
        return value

    def accept(self, samples):
        """Consume consecutive mono 16 kHz samples, keeping incomplete frames."""
        np = self.np
        audio = np.asarray(samples, dtype=np.float32)
        if audio.ndim != 1 or not np.isfinite(audio).all():
            raise ValueError('人声检测输入必须是有效的单声道音频')
        self.samples_seen += len(audio)
        data = np.concatenate((self.pending, audio))
        count = len(data) // self.frame_samples
        for i in range(count):
            frame = data[i * self.frame_samples:(i + 1) * self.frame_samples]
            probability = self._probability(frame)
            self.probability = probability
            self.processed += self.frame_samples
            if probability >= self.threshold:
                self.start_run += 1
            else:
                self.start_run = 0
            if not self.active and self.start_run >= self.start_frames:
                start = max(0, self.processed - self.start_run * self.frame_samples - self.prepad)
                self.intervals.append([start, self.processed + self.release])
                self.active = True
            if self.active:
                if probability >= self.release_threshold:
                    self.intervals[-1][1] = self.processed + self.release
                elif self.processed >= self.intervals[-1][1]:
                    self.active = False
            # Only recent output can still be queued/aligned. Never retain a
            # growing list of timestamps through a long conversation.
            while self.intervals and self.intervals[0][1] < self.processed - 4 * self.sample_rate:
                self.intervals.popleft()
        self.pending = data[count * self.frame_samples:].copy()

    def envelope(self, start_sample, frames, sample_rate):
        """Return a smooth mask for an absolute range of the capture clock."""
        np = self.np
        times = (float(start_sample) + np.arange(frames, dtype=np.float64)) * self.sample_rate / sample_rate
        result = np.zeros(frames, dtype=np.float32)
        if not frames:
            return result
        for start, end in self.intervals:
            if end <= times[0] or start > times[-1]:
                continue
            enter = np.clip((times - start) / self.fade, 0, 1)
            leave = np.clip((end - times) / self.fade, 0, 1)
            ramp = np.sin(np.minimum(enter, leave) * (np.pi / 2)) ** 2
            np.maximum(result, ramp, out=result)
        return result
