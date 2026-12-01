"""Headless Seed-VC inference and bounded, fail-closed CoreAudio streaming.

The model loader comes from Plachtaa/seed-vc (GPL-3.0); prompt conditioning,
context cropping and SOLA follow its real-time-gui.py. No pitch-only or dry
signal fallback is provided. Audio callbacks only copy bounded buffers; neural
inference runs on a dedicated worker thread.
"""
from __future__ import annotations

import importlib.util
import math
import os
from pathlib import Path
import queue
import sys
import threading
import time
from types import SimpleNamespace

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")

ROOT = Path(__file__).resolve().parents[1]
SEED_ROOT = Path(os.environ.get("VOICE_SEED_ROOT", ROOT / ".runtime" / "seed-vc"))


def bounded_number(values, key, default, minimum, maximum):
    value = float(values.get(key, default))
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ValueError(f"{key} 必须在 {minimum} 到 {maximum} 之间")
    return value


def settings(values):
    """Accept only controls that have a real implementation in this model."""
    values = dict(values)
    values.setdefault("diffusion_steps", values.get("steps", 6))
    values.setdefault("inference_cfg_rate", values.get("cfg", .7))
    values.setdefault("block_time", values.get("block_ms", 320) / 1000)
    values.setdefault("output_gain_db", values.get("gain_db", 0))
    return {
        "diffusion_steps": int(bounded_number(values, "diffusion_steps", 6, 1, 30)),
        "inference_cfg_rate": bounded_number(values, "inference_cfg_rate", .7, 0, 1),
        "block_time": round(bounded_number(values, "block_time", .32, .16, 1.2) / .02) * .02,
        "max_prompt_length": bounded_number(values, "max_prompt_length", 3, 1, 10),
        "input_gain_db": bounded_number(values, "input_gain_db", 0, -24, 24),
        "output_gain_db": bounded_number(values, "output_gain_db", 0, -24, 12),
        "gate_db": bounded_number(values, "gate_db", -50, -80, -10),
        "crossfade_ms": round(bounded_number(values, "crossfade_ms", 40, 20, 100) / 20) * 20,
        "context_ms": round(bounded_number(values, "context_ms", 500, 500, 4000) / 20) * 20,
    }


def devices(refresh=False):
    import sounddevice as sd
    if refresh:
        # PortAudio caches CoreAudio/WASAPI devices until reinitialized.
        # Only the idle worker may request this; active streams stay untouched.
        sd._terminate()
        sd._initialize()
    virtual_words = ("blackhole", "loopback", "vb-cable", "vb audio", "vb-audio", "soundflower", "virtual", "existential", "虚拟")
    return [{
        "id": i,
        "name": d["name"],
        "input_channels": int(d["max_input_channels"]),
        "output_channels": int(d["max_output_channels"]),
        "sample_rate": float(d["default_samplerate"]),
        "is_virtual": any(word in d["name"].lower() for word in virtual_words),
    } for i, d in enumerate(sd.query_devices())]


def make_speech_gate(config):
    try:
        from .speech_activity import SpeechGate
    except ImportError:
        from speech_activity import SpeechGate
    return SpeechGate(floor_db=config['gate_db'])


class SeedEngine:
    def __init__(self, notify):
        self.notify = notify
        self.model_set = None
        self.reference_path = None
        self.reference = None
        self.prompt_key = None
        self.device_name = "未加载"
        self.lock = threading.RLock()
        self._stream_warm_key = None

    def load(self, reference_path):
        path = Path(reference_path).expanduser().resolve()
        if not path.is_file():
            raise ValueError("请先导入存在的目标音色参考音频")
        import librosa
        import numpy as np
        import torch
        import torchaudio
        self.np, self.torch, self.torchaudio = np, torch, torchaudio
        with self.lock:
            if self.model_set is None:
                source = SEED_ROOT / "real-time-gui.py"
                if not source.is_file() or not (SEED_ROOT / "modules").is_dir():
                    raise RuntimeError("Seed-VC 运行库尚未安装，请先运行安装脚本")
                self.notify(phase="loading", message="正在加载 Seed-VC 与声学编码器；首次使用会下载模型")
                sys.path.insert(0, str(SEED_ROOT))
                # Upstream configurations include relative paths. This is an
                # isolated model process, so keeping its cwd here is intentional.
                os.chdir(SEED_ROOT)
                spec = importlib.util.spec_from_file_location("voicelab_seed_upstream", source)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                module.device = torch.device("mps" if torch.backends.mps.is_available() else "cuda" if torch.cuda.is_available() else "cpu")
                self.device = module.device
                self.device_name = {"mps": "Apple Metal", "cuda": "CUDA", "cpu": "CPU"}[self.device.type]
                torch.set_num_threads(4)
                self.model_set = module.load_models(SimpleNamespace(fp16=False, checkpoint_path=None, config_path=None))
                self.model_sr = self.model_set[-1]["sampling_rate"]
            wav, _ = librosa.load(str(path), sr=self.model_sr, mono=True, duration=30)
            if len(wav) < self.model_sr:
                raise ValueError("音色参考至少需要 1 秒，建议使用 3–10 秒清晰人声")
            if not np.isfinite(wav).all() or float(np.max(np.abs(wav))) < .001:
                raise ValueError("参考音频没有可用的人声信号")
            self.reference_path, self.reference = str(path), wav
            self.prompt_key = None
            self._stream_warm_key = None
            return {"loaded": True, "reference_path": self.reference_path, "device": self.device_name, "sample_rate": self.model_sr,
                    "inference_precision": 'fp32'}

    def _prompt(self, maximum):
        torch, ta = self.torch, self.torchaudio
        key = (self.reference_path, maximum)
        if self.prompt_key == key:
            return
        model, semantic, _, speaker, to_mel, _ = self.model_set
        reference = torch.from_numpy(self.reference[:int(self.model_sr * maximum)]).to(self.device)
        reference_16k = ta.functional.resample(reference, self.model_sr, 16000)
        semantic_ref = semantic(reference_16k.unsqueeze(0))
        bank = ta.compliance.kaldi.fbank(reference_16k.unsqueeze(0), num_mel_bins=80, dither=0, sample_frequency=16000)
        bank = bank - bank.mean(dim=0, keepdim=True)
        self.style = speaker(bank.unsqueeze(0))
        self.mel = to_mel(reference.unsqueeze(0))
        self.prompt = model.length_regulator(semantic_ref, ylens=torch.tensor([self.mel.size(2)], device=self.device), n_quantizers=3, f0=None)[0]
        self.prompt_key = key

    def prepare(self, config):
        if self.model_set is None or self.reference is None:
            raise ValueError("请先加载目标音色")
        with self.lock, self.torch.inference_mode():
            self._prompt(config["max_prompt_length"])

    def warm_stream(self, config, sample_rate):
        # VAD correctly skips quiet input. Warm the exact conversion shape
        # before opening the mic, rather than compiling Metal graphs during
        # the user's first words and overflowing the capture queue.
        key = (self.reference_path, sample_rate, config['block_time'], config['crossfade_ms'],
               config['context_ms'], config['max_prompt_length'], config['diffusion_steps'],
               config['inference_cfg_rate'])
        if key == self._stream_warm_key:
            return
        self.notify(phase='loading', message='正在预热实时变声，准备完成后开始采音', input_level=0, output_level=0)
        warmup = ChunkConverter(self, config, sample_rate)
        warmup.process(self.np.zeros(warmup.frames, dtype=self.np.float32))
        self._stream_warm_key = key

    def infer(self, context_16k, head_frames, tail_frames, return_frames, config):
        torch = self.torch
        with self.lock, torch.inference_mode():
            self._prompt(config["max_prompt_length"])
            model, semantic, vocoder, _, _, mel_args = self.model_set
            # As in the official realtime implementation: 2.5 seconds of
            # encoder context, of which only 0.5 seconds enter diffusion.
            difference = 100  # 2 seconds at the semantic encoder's 50 Hz
            source = torch.from_numpy(context_16k).to(self.device)
            content = semantic(source.unsqueeze(0))[:, difference:]
            length = int((head_frames + return_frames + tail_frames - difference) / 50 * self.model_sr // mel_args["hop_size"])
            cond = model.length_regulator(content, ylens=torch.tensor([length], device=self.device), n_quantizers=3, f0=None)[0]
            condition = torch.cat([self.prompt, cond], dim=1)
            generated = model.cfm.inference(condition, torch.tensor([condition.size(1)], device=self.device), self.mel, self.style, None, n_timesteps=config["diffusion_steps"], inference_cfg_rate=config["inference_cfg_rate"])
            generated = generated[:, :, self.mel.size(-1):]
            wave = vocoder(generated).squeeze()
            count = return_frames * self.model_sr // 50
            tail = tail_frames * self.model_sr // 50
            wave = wave[-count - tail:-tail] if tail else wave[-count:]
            if wave.numel() < count:
                raise RuntimeError("模型返回的音频长度不足，已停止输出")
            return wave.float().cpu().numpy()


class ChunkConverter:
    """Shared streaming conversion path for live microphone and file preview."""
    def __init__(self, engine, config, sample_rate, speech_gate=None):
        import numpy as np
        from scipy.signal import resample_poly
        self.np, self.resample_poly = np, resample_poly
        self.engine, self.config, self.sr = engine, settings(config), int(sample_rate)
        self.unit = self.sr // 50
        self.block_frames = round(self.config["block_time"] * 50)
        self.frames = self.block_frames * self.unit
        self.overlap_frames = round(self.config["crossfade_ms"] / 20)
        self.overlap = self.overlap_frames * self.unit
        self.search = self.unit     # 20 ms synchronization search
        self.head_frames = 100 + round(self.config["context_ms"] / 20)
        self.tail_frames = 2  # 40 ms right context
        self.return_frames = self.block_frames + self.overlap_frames + 1
        self.context = np.zeros((self.head_frames + self.tail_frames + self.return_frames) * 320, dtype=np.float32)
        self.previous = np.zeros(self.overlap, dtype=np.float32)
        self.fade = np.sin(np.linspace(0, np.pi / 2, self.overlap, dtype=np.float32)) ** 2
        self.quiet_blocks = 0
        self.gate_muted = False
        self.last_output_sample = 0.0
        # The noise gate must not introduce a step to/from digital silence.
        # Only an 8 ms amplitude envelope is carried across that boundary;
        # a previous spoken block is never replayed to fill a quiet period.
        self.gate_ramp_frames = min(self.frames, max(2, round(self.sr * .008)))
        self.gate_fade_in = np.sin(np.linspace(0, np.pi / 2, self.gate_ramp_frames, dtype=np.float32)) ** 2
        self.gate_fade_out = 1 - self.gate_fade_in
        self.input_level, self.output_level = 0.0, 0.0
        self.algorithm_delay = (self.block_frames + self.tail_frames + self.overlap_frames + 1) * 20
        self.speech_gate = speech_gate
        self.input_samples_seen = 0
        self.speech_detected = False
        self.speech_probability = 0.0
        self.noise_suppressed = False

    def resample(self, audio, old, new):
        if old == new:
            return audio.astype(self.np.float32, copy=False)
        divisor = math.gcd(int(old), int(new))
        return self.resample_poly(audio, int(new) // divisor, int(old) // divisor).astype(self.np.float32)

    def process(self, audio):
        np = self.np
        if len(audio) != self.frames:
            raise ValueError("音频分块长度与转换器不一致")
        source = np.asarray(audio, dtype=np.float32) * 10 ** (self.config["input_gain_db"] / 20)
        if not np.isfinite(source).all():
            raise RuntimeError("输入音频出现无效采样，已静音")
        self.input_level = float(np.clip(np.sqrt(np.mean(source ** 2)), 0, 1))
        source = np.clip(source, -1, 1)
        chunk = self.resample(source, self.sr, 16000)
        self.context[:-len(chunk)] = self.context[len(chunk):]
        self.context[-len(chunk):] = chunk
        self.input_samples_seen += len(source)
        self.quiet_blocks = self.quiet_blocks + 1 if self.input_level < 10 ** (self.config["gate_db"] / 20) else 0
        needed = self.frames + self.overlap + self.search
        output_start = self.input_samples_seen - self.frames - (self.tail_frames + self.overlap_frames + 1) * self.unit
        if self.speech_gate is not None:
            self.speech_gate.accept(chunk)
            self.speech_detected = self.speech_gate.active
            self.speech_probability = self.speech_gate.probability
            # Neural output lags capture by tail+overlap+search. Query that
            # history, including the SOLA search region, rather than muting
            # it with the current input block's unrelated speech boundaries.
            mask = self.speech_gate.envelope(output_start, needed, self.sr)
            muted = not np.any(mask)
        else:
            muted = self.quiet_blocks > 1
        self.noise_suppressed = muted
        # Keep the tail on the first silent block; sustained silence must not
        # cause neural vocoder noise or accidental dry-microphone output.
        # With VAD, padded speech intervals protect the tail at finer timing.
        if muted:
            self.previous.fill(0)
            result = np.zeros(self.frames, dtype=np.float32)
            if not self.gate_muted:
                result[:self.gate_ramp_frames] = self.last_output_sample * self.gate_fade_out
            self.gate_muted = True
            self.last_output_sample = 0.0
            self.output_level = float(np.clip(np.sqrt(np.mean(result ** 2)), 0, 1))
            return result
        output = self.engine.infer(self.context, self.head_frames, self.tail_frames, self.return_frames, self.config)
        output = self.resample(output, self.engine.model_sr, self.sr)
        if len(output) < needed:
            output = np.pad(output, (0, needed - len(output)))
        # Normalized SOLA alignment avoids clicks between independently
        # generated model chunks. This is postprocessing of converted voice.
        region = output[:self.overlap + self.search]
        numerator = np.correlate(region, self.previous, mode="valid")
        denominator = np.sqrt(np.convolve(region ** 2, np.ones(self.overlap, dtype=np.float32), mode="valid") + 1e-8)
        offset = int(np.argmax(numerator / denominator))
        output = output[offset:]
        if self.speech_gate is not None:
            # Apply the same offset to the speech envelope before storing the
            # overlap for next time. This prevents noise generated in quiet
            # regions from leaking through the next block's crossfade.
            output *= self.speech_gate.envelope(output_start + offset, len(output), self.sr)
        output[:self.overlap] = output[:self.overlap] * self.fade + self.previous * (1 - self.fade)
        self.previous[:] = output[self.frames:self.frames + self.overlap]
        result = output[:self.frames] * 10 ** (self.config["output_gain_db"] / 20)
        if not np.isfinite(result).all():
            raise RuntimeError("模型产生无效音频，已停止输出")
        result = np.clip(result, -.98, .98).astype(np.float32)
        if self.gate_muted:
            result[:self.gate_ramp_frames] *= self.gate_fade_in
        self.gate_muted = False
        self.last_output_sample = float(result[-1])
        self.output_level = float(np.clip(np.sqrt(np.mean(result ** 2)), 0, 1))
        return result


class RenderBuffer:
    def __init__(self, limit, sample_rate=None, preroll_ms=0):
        from collections import deque
        import numpy as np
        self.np = np
        self.chunks = deque()
        self.offset = 0
        self.count = 0
        self.limit = limit
        self.lock = threading.Lock()
        self.sample_rate = sample_rate
        self.preroll_seconds = preroll_ms / 1000
        self.ready_at = None
        self.last_sample = 0.0
        self.dropped_frames = 0
        self.skipped_silence_frames = 0
        self.ramp_frames = min(limit, max(2, round(sample_rate * .008))) if sample_rate else 0
        self.ramp = np.sin(np.linspace(0, np.pi / 2, self.ramp_frames, dtype=np.float32)) ** 2 if self.ramp_frames else None
        self.fade_remaining = 0
        self.fade_from = 0.0

    def put(self, samples, discardable=False):
        with self.lock:
            dropped = 0
            if discardable:
                # A VAD-muted result contains at most its short closing fade
                # followed by zeros. Catching up on several such results must
                # never evict words that the listener has not heard yet.
                nonzero = self.np.flatnonzero(samples)
                protected = int(nonzero[-1]) + 1 if len(nonzero) else 0
                # Device-rate conversion can extend an 8ms fade by a small
                # resampling-filter tail. Preserve that tail as well.
                tail_limit = max(self.ramp_frames, round(self.sample_rate * .016)) if self.sample_rate else self.ramp_frames
                if protected > tail_limit:
                    raise ValueError('可丢弃的静音只能包含短淡出尾音')
                if protected:
                    # Retain the terminal zero of the complete fade too, so
                    # an eventual buffer underrun need not fade it a second
                    # time or alter the preceding speech's final samples.
                    protected = min(len(samples), max(self.ramp_frames, protected + 1))
                target = min(self.limit, round(self.sample_rate * .250)) if self.sample_rate else 0
                keep = min(len(samples), max(protected, target - self.count, 0))
                # Preserve one complete closing fade even when voiced audio
                # fills the normal limit. The exception is bounded by 8ms;
                # another ordinary put still uses the original queue limit.
                if self.count + keep > self.limit + tail_limit:
                    raise ValueError('静音淡出尾音超出播放缓冲上限')
                self.skipped_silence_frames += len(samples) - keep
                if not keep:
                    return 0
                samples = samples[:keep]
                excess = 0
            else:
                excess = max(0, self.count + len(samples) - self.limit)
            # Discard only the excess, preserving the remaining spoken audio.
            # Never clear several seconds of pending voice in one jump.
            while excess and self.chunks:
                n = min(excess, len(self.chunks[0]) - self.offset)
                self.offset += n
                self.count -= n
                self.dropped_frames += n
                excess -= n
                dropped += 1
                if self.offset == len(self.chunks[0]):
                    self.chunks.popleft()
                    self.offset = 0
            if excess:
                samples = samples[excess:]
                self.dropped_frames += excess
                dropped += 1
            if dropped:
                self.fade_from = self.last_sample
                self.fade_remaining = self.ramp_frames
            self.chunks.append(samples)
            self.count += len(samples)
            if self.ready_at is None:
                self.ready_at = time.perf_counter() + self.preroll_seconds
                self.fade_from = 0.0
                self.fade_remaining = self.ramp_frames
            return dropped

    def render(self, outdata):
        outdata.fill(0)
        with self.lock:
            # A small initial reserve absorbs inference-time jitter. It does
            # not replay prior words, and is excluded from underrun counts.
            if self.ready_at is None or time.perf_counter() < self.ready_at:
                return 0
            cursor = 0
            while self.chunks and cursor < len(outdata):
                chunk = self.chunks[0]
                n = min(len(chunk) - self.offset, len(outdata) - cursor)
                outdata[cursor:cursor + n] = chunk[self.offset:self.offset + n, None]
                cursor += n
                self.offset += n
                self.count -= n
                if self.offset == len(chunk):
                    self.chunks.popleft()
                    self.offset = 0
            if self.fade_remaining and cursor:
                n = min(cursor, self.fade_remaining)
                start = self.ramp_frames - self.fade_remaining
                weight = self.ramp[start:start + n, None]
                outdata[:n] = outdata[:n] * weight + self.fade_from * (1 - weight)
                self.fade_remaining -= n
            if cursor < len(outdata):
                n = min(cursor, self.ramp_frames)
                if n and float(outdata[cursor - 1, 0]) != 0:
                    outdata[cursor - n:cursor] *= self.np.linspace(1, 0, n, dtype=self.np.float32)[:, None]
                elif not cursor and self.ramp_frames and self.last_sample:
                    n = min(len(outdata), self.ramp_frames)
                    outdata[:n] = self.last_sample * self.np.linspace(1, 0, n, dtype=self.np.float32)[:, None]
                self.ready_at = None
            self.last_sample = float(outdata[-1, 0])
            return len(outdata) - cursor


class AudioSession:
    def __init__(self, engine, notify):
        self.engine, self.notify = engine, notify
        self.streams = []
        self.thread = None
        self.stopping = threading.Event()
        self.running = False
        self.overloads = 0
        self.mode = ''
        self.dropped_input_blocks = 0
        self.dropped_output_blocks = 0
        self.underruns = 0
        self.playbacks = []
        self.lifecycle_lock = threading.Lock()

    def start(self, payload):
        import numpy as np
        import sounddevice as sd
        try:
            from .playback import BlockingPlayback
            from .audio_formats import resolve_device_id, choose_input_rate, choose_output_format
        except ImportError:
            from playback import BlockingPlayback
            from audio_formats import resolve_device_id, choose_input_rate, choose_output_format
        self.stop()
        mode = payload.get('mode', 'chat')
        if mode not in {'chat', 'monitor'}:
            raise ValueError('未知的实时输出模式')
        available = {d["id"]: d for d in devices()}
        input_id = resolve_device_id(available, int(payload['input_device']), payload.get('input_device_name'), 'input')
        output_id = resolve_device_id(available, int(payload['output_device']), payload.get('output_device_name'), 'output')
        if available[input_id]['is_virtual']:
            raise ValueError('输入必须选择实体麦克风')
        if mode == 'chat' and not available[output_id]["is_virtual"]:
            raise ValueError("实时聊天输出必须选择 BlackHole、Loopback 等虚拟音频设备")
        if mode == 'monitor' and available[output_id]['is_virtual']:
            raise ValueError('实时耳机试听必须选择实体播放设备')
        monitor_id = payload.get("monitor_device")
        monitor_id = None if monitor_id in (None, "", -1, "-1") else int(monitor_id)
        if mode == 'monitor' and monitor_id is not None:
            raise ValueError('实时耳机试听只需一个播放设备')
        if monitor_id is not None:
            monitor_id = resolve_device_id(available, monitor_id, payload.get('monitor_device_name', payload.get('monitor_name')), 'output')
            if available[monitor_id]["is_virtual"]:
                raise ValueError("监听设备必须是可用的耳机或物理输出")
        # A Bluetooth sink need not share the microphone's native rate or
        # channel count. Preserve capture timing, then resample converted PCM
        # only when handing it to each output device.
        sr = choose_input_rate(sd, available[input_id])
        output_sr, channels = choose_output_format(sd, available[output_id])
        monitor_sr, monitor_channels = (choose_output_format(sd, available[monitor_id])
                                        if monitor_id is not None else (None, None))
        self.input_sample_rate = sr
        self.output_sample_rate = output_sr
        self.output_channels = channels
        self.monitor_sample_rate = monitor_sr
        self.monitor_channels = monitor_channels
        config = settings(payload.get("preset", {}))
        self.engine.prepare(config)
        self.converter = ChunkConverter(self.engine, config, sr, speech_gate=make_speech_gate(config))
        warm_stream = getattr(self.engine, 'warm_stream', None)
        if warm_stream is not None:
            warm_stream(config, sr)
        # Capacity absorbs temporary slow blocks without adding a fixed wait.
        # Capture callbacks remain nonblocking and the bound stays finite.
        self.incoming = queue.Queue(maxsize=max(2, math.ceil(12 / config['block_time'])))
        output_frames = self.converter.block_frames * (output_sr // 50)
        monitor_frames = self.converter.block_frames * (monitor_sr // 50) if monitor_sr else None
        self.output = RenderBuffer(max(output_frames * 3, output_sr * 6), sample_rate=output_sr, preroll_ms=120)
        self.monitor = RenderBuffer(max(monitor_frames * 3, monitor_sr * 6), sample_rate=monitor_sr, preroll_ms=120) if monitor_id is not None else None
        self.stopping.clear()
        self.overloads = 0
        self.mode = mode
        self.dropped_input_blocks = 0
        self.dropped_output_blocks = 0
        self.underruns = 0
        self.slow_blocks = 0
        self.speech_inference_ms = 0
        self.silence_processing_ms = 0
        self.has_output = False
        self.first_output_queued_at = None

        def capture(indata, frames, times, status):
            if self.stopping.is_set():
                return
            if status:
                self.overloads += 1
            block = indata[:, 0].copy()
            queued_block = (block, time.perf_counter())
            try:
                self.incoming.put_nowait(queued_block)
            except queue.Full:
                try:
                    self.incoming.get_nowait()
                    self.dropped_input_blocks += 1
                except queue.Empty:
                    pass
                self.overloads += 1
                try:
                    self.incoming.put_nowait(queued_block)
                except queue.Full:
                    self.dropped_input_blocks += 1

        try:
            # Blocking writes release the GIL while PortAudio's native code
            # feeds the hardware. No Python audio callback competes with the
            # model hundreds of times per second.
            self.streams.append(sd.OutputStream(device=output_id, samplerate=output_sr, channels=channels, dtype="float32", blocksize=0, latency="high"))
            self.playbacks.append(BlockingPlayback(self.streams[-1], self.output, channels, output_sr, self.stopping, self._playback_error))
            if self.monitor is not None:
                self.streams.append(sd.OutputStream(device=monitor_id, samplerate=monitor_sr, channels=monitor_channels, dtype="float32", blocksize=0, latency="high"))
                self.playbacks.append(BlockingPlayback(self.streams[-1], self.monitor, monitor_channels, monitor_sr, self.stopping, self._playback_error))
            self.streams.append(sd.InputStream(device=input_id, samplerate=sr, channels=1, dtype="float32", blocksize=self.converter.frames, callback=capture, latency="low"))
            self.running = True
            self.thread = threading.Thread(target=self._convert_loop, name="SeedVC-Audio", daemon=True)
            self.thread.start()
            for playback in self.playbacks:
                playback.start()
            self.streams[-1].start()
        except Exception:
            self.stop()
            raise
        formats = dict(input_sample_rate=sr, output_sample_rate=output_sr, output_channels=channels,
                       monitor_sample_rate=monitor_sr, monitor_channels=monitor_channels)
        self.notify(phase="running", mode=mode, block_ms=round(config['block_time'] * 1000), message="正在持续转换并播放到耳机" if mode == 'monitor' else "正在向虚拟麦克风输出转换后的声音", device=self.engine.device_name, model_loaded=True, reference_path=self.engine.reference_path, latency_ms=self.converter.algorithm_delay, inference_ms=0, speech_inference_ms=0, silence_processing_ms=0, slow_blocks=0, queue_age_ms=0, input_buffer_ms=0, output_buffer_ms=0, overloads=0, dropped_input_blocks=0, dropped_output_blocks=0, underruns=0, **formats)
        return {"running": True, "mode": mode, "sample_rate": sr, "block_time": config["block_time"], "device": self.engine.device_name, **formats}

    def _resample_output(self, converted, sample_rate):
        if sample_rate == self.input_sample_rate:
            return converted
        return self.converter.resample(converted, self.input_sample_rate, sample_rate)

    def _playback_error(self, error):
        if not self.running and not self.streams:
            return
        self.notify(phase='error', message='耳机播放失败，已停止采音：' + str(error), input_level=0, output_level=0)
        self.stop()

    def _convert_loop(self):
        while not self.stopping.is_set():
            try:
                queued = self.incoming.get(timeout=.1)
            except queue.Empty:
                continue
            start = time.perf_counter()
            if isinstance(queued, tuple):
                block, captured_at = queued
                queue_ms = max(0, (start - captured_at) * 1000)
            else:
                block, queue_ms = queued, 0
            try:
                converted = self.converter.process(block)
                if self.stopping.is_set():
                    break
                if not getattr(self.streams[0], 'active', True):
                    raise RuntimeError('播放设备已停止接收声音，请重新连接耳机后再开启试听')
                playback_state = self.playbacks[0].snapshot()
                if self.first_output_queued_at is None:
                    self.first_output_queued_at = time.perf_counter()
                write_age = playback_state.get('output_last_write_age_ms')
                if write_age is None or not playback_state.get('playback_frames_written'):
                    write_age = (time.perf_counter() - self.first_output_queued_at) * 1000
                if write_age > max(3000, self.converter.config['block_time'] * 3000) and self.output.count > self.output_sample_rate * 1.5:
                    raise RuntimeError('耳机播放长时间没有响应，已停止采音，避免继续积压')
                discarded = self.output.put(self._resample_output(converted, self.output_sample_rate),
                                            discardable=self.converter.noise_suppressed)
                if discarded:
                    self.overloads += 1
                    self.dropped_output_blocks += discarded
                self.has_output = True
                if self.monitor is not None:
                    self.monitor.put(self._resample_output(converted, self.monitor_sample_rate),
                                     discardable=self.converter.noise_suppressed)
                elapsed = (time.perf_counter() - start) * 1000
                if self.converter.noise_suppressed:
                    self.silence_processing_ms = round(elapsed)
                else:
                    self.speech_inference_ms = round(elapsed)
                device_underflows = playback_state.get('output_underflows', 0)
                self.overloads += max(0, device_underflows - self.underruns)
                self.underruns = device_underflows
                # This is the measured inference time plus configured audio
                # buffering, not a claimed end-to-end meeting measurement.
                if elapsed > self.converter.config["block_time"] * 1000:
                    self.overloads += 1
                    self.slow_blocks += 1
                output_queue_ms = self.output.count / self.output_sample_rate * 1000
                if elapsed > self.converter.config['block_time'] * 1000:
                    message = '处理暂时跟不上实时，可能出现断续'
                elif self.converter.noise_suppressed:
                    message = '环境声已忽略，等待说话'
                else:
                    message = '正在持续变声试听' if self.mode == 'monitor' else '正在转换声线'
                self.notify(phase="running", mode=self.mode, block_ms=round(self.converter.config['block_time'] * 1000), message=message, latency_ms=round(elapsed + self.converter.algorithm_delay + queue_ms + max(0, output_queue_ms - self.converter.frames / self.converter.sr * 1000) + 120), inference_ms=round(elapsed), speech_inference_ms=self.speech_inference_ms, silence_processing_ms=self.silence_processing_ms, slow_blocks=self.slow_blocks, queue_age_ms=round(queue_ms), input_buffer_ms=round(self.incoming.qsize() * self.converter.config['block_time'] * 1000), output_buffer_ms=round(output_queue_ms), output_status_events=self.underruns, output_frames=playback_state.get('playback_frames_written', 0), output_last_write_age_ms=write_age, input_level=self.converter.input_level, output_level=self.converter.output_level, speech_detection=True, speech_detected=self.converter.speech_detected, speech_probability=self.converter.speech_probability, noise_suppressed=self.converter.noise_suppressed, overloads=self.overloads, dropped_input_blocks=self.dropped_input_blocks, dropped_output_blocks=self.dropped_output_blocks, underruns=self.underruns, device=self.engine.device_name)
            except Exception as error:
                self.stopping.set()
                self.running = False
                self.notify(phase="error", message=f"转换失败，输出已静音：{error}", input_level=0, output_level=0)
                # Release the physical microphone immediately, including its
                # system privacy indicator, when inference fails.
                self.stop()
                break

    def stop(self):
        self.stopping.set()
        with self.lifecycle_lock:
            streams, self.streams = self.streams, []
            playbacks, self.playbacks = self.playbacks, []
            thread, self.thread = self.thread, None
            self.running = False
            self.mode = ''
        for stream in streams:
            try:
                stream.abort()
                stream.close()
            except Exception:
                pass
        for playback in playbacks:
            playback.stop()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=30)
            if thread.is_alive():
                raise RuntimeError("上一段模型推理仍在结束，请稍后重试")
        return {"running": False}

    def preview(self, payload):
        if self.running:
            raise ValueError("请先停止实时变声，再生成试听")
        import librosa
        import numpy as np
        import soundfile as sf
        source = Path(payload["source_path"]).expanduser().resolve()
        destination = Path(payload["output_path"]).expanduser().resolve()
        if not source.is_file():
            raise ValueError("请先导入或录制要试听的原始语音")
        config = settings(payload.get("preset", {}))
        self.engine.prepare(config)
        converter = ChunkConverter(self.engine, config, 48000, speech_gate=make_speech_gate(config))
        audio, _ = librosa.load(str(source), sr=48000, mono=True, duration=90)
        if len(audio) < 4800:
            raise ValueError("试听语音太短，请至少录制 0.1 秒")
        count = math.ceil(len(audio) / converter.frames)
        padded = np.pad(audio, (0, count * converter.frames - len(audio)))
        chunks = []
        for i in range(count + 1):
            block = padded[i * converter.frames:(i + 1) * converter.frames] if i < count else np.zeros(converter.frames, dtype=np.float32)
            chunks.append(converter.process(block))
            self.notify(phase="previewing", message=f"正在生成试听 {min(i + 1, count)}/{count}", device=self.engine.device_name)
        # Account for the lookahead and crossfade/search window used above.
        offset = (converter.tail_frames + converter.overlap_frames + 1) * converter.unit
        converted = np.concatenate(chunks)[offset:offset + len(audio)]
        destination.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(destination), converted, 48000, subtype="PCM_16")
        return {"output_path": str(destination), "sample_rate": 48000, "duration_seconds": len(converted) / 48000}


class AudioRecorder:
    """A bounded 30-second microphone recorder, independent of the model."""
    def __init__(self, notify):
        self.notify = notify
        self.lock = threading.RLock()
        self.stream = None
        self.thread = None
        self.running = False
        self.saving = False
        self.finished = threading.Event()
        self.completed = threading.Event()
        self.result = None
        self.chunks = []
        self.frames = 0

    def start(self, payload):
        import numpy as np
        import sounddevice as sd
        with self.lock:
            if self.running or self.saving:
                raise ValueError("已在录音或保存，请先结束当前录音")
            selected = int(payload["input_device"])
            info = {d["id"]: d for d in devices()}.get(selected)
            if not info or info["input_channels"] < 1:
                raise ValueError("所选麦克风不可用，请刷新设备")
            self.sr = 48000
            try:
                sd.check_input_settings(device=selected, samplerate=self.sr, channels=1, dtype="float32")
            except Exception:
                self.sr = int(info["sample_rate"])
                sd.check_input_settings(device=selected, samplerate=self.sr, channels=1, dtype="float32")
            self.destination = Path(payload["output_path"]).expanduser().resolve()
            self.chunks, self.frames, self.result = [], 0, None
            self.finished.clear()
            self.completed.clear()

            def capture(indata, frame_count, times, status):
                with self.lock:
                    remaining = self.sr * 30 - self.frames
                    if not self.running or remaining <= 0:
                        return
                    captured = indata[:remaining, 0].copy()
                    if not np.isfinite(captured).all():
                        captured = np.nan_to_num(captured)
                    self.chunks.append(captured)
                    self.frames += len(captured)
                    if self.frames >= self.sr * 30:
                        self.finished.set()

            self.stream = sd.InputStream(device=selected, samplerate=self.sr, channels=1, dtype="float32", blocksize=0, callback=capture)
            self.running = True
            try:
                self.stream.start()
            except Exception:
                self.running = False
                self.stream.close()
                self.stream = None
                raise
            self.thread = threading.Thread(target=self._progress, name="Microphone-Recorder", daemon=True)
            self.thread.start()
        self.notify(recording=True, recording_seconds=0, message="正在录音；最长 30 秒")
        return {"recording": True, "sample_rate": self.sr, "max_seconds": 30}

    def _progress(self):
        while not self.finished.wait(.5):
            if not self.running:
                return
            self.notify(recording=True, recording_seconds=round(self.frames / self.sr, 1))
        if self.running and self.frames >= self.sr * 30:
            try:
                self.stop()
            except Exception as error:
                self.notify(recording=False, message=f"保存录音失败：{error}")

    def stop(self):
        import numpy as np
        import soundfile as sf
        # Stop CoreAudio outside the lock: its callback may be waiting for
        # this lock and closing under it would deadlock.
        with self.lock:
            if not self.running:
                if self.result is not None:
                    return self.result
                if not self.saving:
                    raise ValueError("当前没有录音")
                waiting = True
            else:
                waiting = False
                self.running = False
                self.saving = True
                self.finished.set()
                stream, self.stream = self.stream, None
                progress, self.thread = self.thread, None
        if waiting:
            self.completed.wait(timeout=10)
            if self.result is not None:
                return self.result
            raise ValueError("录音尚未保存完成或保存失败")
        try:
            if stream is not None:
                try:
                    stream.abort()
                finally:
                    stream.close()
            if progress and progress is not threading.current_thread():
                progress.join(timeout=2)
            with self.lock:
                if not self.chunks or self.frames < self.sr // 10:
                    raise ValueError("录音太短，请至少录制 0.1 秒")
                audio = np.concatenate(self.chunks)
                self.chunks = []
                self.destination.parent.mkdir(parents=True, exist_ok=True)
                sf.write(str(self.destination), audio, self.sr, subtype="PCM_16")
                self.result = {"output_path": str(self.destination), "duration_seconds": len(audio) / self.sr, "sample_rate": self.sr, "recording": False}
            self.notify(recording=False, recording_seconds=round(self.result["duration_seconds"], 1), message="录音已保存")
            return self.result
        except Exception as error:
            self.chunks = []
            self.notify(recording=False, message=f"录音未保存：{error}")
            raise
        finally:
            with self.lock:
                self.saving = False
                self.completed.set()

    def close(self):
        if self.running or self.saving:
            try:
                self.stop()
            except Exception:
                pass
