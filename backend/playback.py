"""Clocked output writer with no Python callback on the PortAudio audio thread.

The blocking write is performed by a dedicated ordinary Python thread. PortAudio
owns its native audio callback and ``write`` releases the GIL while it waits for
device space. Neural inference therefore does not have to yield to a Python
output callback every 1--2 ms on Bluetooth devices.
"""
from __future__ import annotations

import contextlib
import threading
import time


class BlockingPlayback:
    """Feed a pre-created blocking ``sounddevice.OutputStream`` from a buffer.

    ``buffer.render(outdata)`` fills a float32, two-dimensional array and may
    return the number of missing frames. ``ready_at`` and ``count`` determine
    initial pre-roll readiness. The caller owns stream closing; ``stop`` aborts
    it to release any pending write, then joins this writer. ``error_callback``
    executes on the writer thread and must not join that same thread.
    """

    def __init__(self, stream, buffer, channels, samplerate, stop_event,
                 error_callback=None, quantum_ms=100):
        if channels < 1 or samplerate <= 0 or quantum_ms <= 0:
            raise ValueError('Invalid playback channels, sample rate or quantum')
        self.stream = stream
        self.buffer = buffer
        self.channels = int(channels)
        self.samplerate = int(samplerate)
        self.stop_event = stop_event
        self.error_callback = error_callback
        self.quantum_frames = max(1, round(self.samplerate * quantum_ms / 1000))
        self.thread = None
        self.lock = threading.Lock()
        self.frames_written = 0
        self.writes = 0
        self.output_underflows = 0
        self.output_underflows_total = 0
        self.startup_underflows = 0
        self.buffer_underruns = 0
        self.last_write_at = None
        self.last_write_ms = 0.0
        self.started_at = None
        self.audio_started_at = None
        self.playback_error = ''
        self._running = False

    def start(self, start_stream=True):
        if self.thread is not None and self.thread.is_alive():
            raise RuntimeError('Playback writer is already running')
        if self.stop_event.is_set():
            raise RuntimeError('Playback was stopped before it could start')
        if start_stream:
            # Any device failure here propagates synchronously to the session's
            # stream-start cleanup, before a writer thread is left running.
            self.stream.start()
        self.started_at = time.perf_counter()
        self.thread = threading.Thread(target=self._run, name='VoiceLab-Playback', daemon=True)
        self.thread.start()
        return self

    def _initial_buffer_ready(self):
        guard = getattr(self.buffer, 'lock', None)
        with guard if guard is not None else contextlib.nullcontext():
            if getattr(self.buffer, 'count', 0) <= 0:
                return False
            ready_at = getattr(self.buffer, 'ready_at', None)
            if ready_at is None:
                return False
            return time.perf_counter() >= ready_at

    def _run(self):
        import numpy as np
        samples = np.zeros((self.quantum_frames, self.channels), dtype=np.float32)
        played = False
        with self.lock:
            self._running = True
        try:
            while not self.stop_event.is_set():
                # Waiting for the first model result must not consume its
                # pre-roll or enqueue old speech. There is no microphone I/O
                # in this thread.
                if not played and not self._initial_buffer_ready():
                    self.stop_event.wait(.005)
                    continue
                if not self.stream.active:
                    raise RuntimeError('播放设备已停止，请重新连接耳机后开启试听')
                missing = self.buffer.render(samples) or 0
                if self.stop_event.is_set():
                    break
                before = time.perf_counter()
                underflowed = self.stream.write(samples)
                after = time.perf_counter()
                with self.lock:
                    self.frames_written += len(samples)
                    self.writes += 1
                    self.last_write_at = after
                    self.last_write_ms = (after - before) * 1000
                    if self.audio_started_at is None:
                        self.audio_started_at = before
                    if underflowed:
                        self.output_underflows_total += 1
                        if played:
                            self.output_underflows += 1
                        else:
                            # A stream started before model pre-roll may have
                            # clocked initial silence. Keep this separate from
                            # interruptions after audible playback has begun.
                            self.startup_underflows += 1
                    if missing:
                        self.buffer_underruns += 1
                played = True
        except Exception as error:
            # abort()/close() during normal stop causes write to raise on
            # several host APIs; that is expected cleanup rather than failure.
            if not self.stop_event.is_set():
                with self.lock:
                    self.playback_error = str(error)
                self.stop_event.set()
                if self.error_callback is not None:
                    try:
                        self.error_callback(error)
                    except Exception:
                        # Cleanup must still finish if the session's error
                        # observer itself is unavailable during shutdown.
                        pass
        finally:
            with self.lock:
                self._running = False

    def snapshot(self):
        now = time.perf_counter()
        with self.lock:
            return dict(
                playback_frames_written=self.frames_written,
                playback_writes=self.writes,
                output_underflows=self.output_underflows,
                output_underflows_total=self.output_underflows_total,
                startup_underflows=self.startup_underflows,
                output_buffer_underruns=self.buffer_underruns,
                output_last_write_age_ms=round((now - self.last_write_at) * 1000, 1) if self.last_write_at is not None else 0,
                output_last_write_ms=round(self.last_write_ms, 1),
                playback_active=self._running and not self.stop_event.is_set(),
                playback_error=self.playback_error,
                playback_quantum_ms=round(self.quantum_frames / self.samplerate * 1000, 1),
            )

    def stop(self, timeout=3):
        self.stop_event.set()
        try:
            self.stream.abort()
        except Exception:
            pass
        thread = self.thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
            if thread.is_alive():
                raise RuntimeError('耳机播放线程尚未停止')

