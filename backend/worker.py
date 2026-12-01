#!/usr/bin/env python3
"""One model-owning subprocess; stdin/stdout carry JSON lines only."""
from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
import traceback

os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")

from engine import AudioRecorder, AudioSession, SeedEngine, devices
from process_lifetime import parent_alive

protocol_output = sys.stdout
output_lock = threading.Lock()
state = {"phase": "idle", "message": "尚未加载模型", "model_loaded": False, "input_level": 0, "output_level": 0}


def send(value):
    with output_lock:
        protocol_output.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        protocol_output.flush()


def notify(**changes):
    state.update(changes)
    send({"event": "state", "state": dict(state)})


def main():
    engine = SeedEngine(notify)
    session = AudioSession(engine, notify)
    recorder = AudioRecorder(notify)
    parent_pid = os.getppid()

    def watch_parent():
        while True:
            time.sleep(.5)
            if not parent_alive(parent_pid):
                # os._exit also interrupts a hung model download/inference;
                # closing streams first releases the real microphone.
                session.stopping.set()
                recorder.close()
                try:
                    session.stop()
                finally:
                    os._exit(0)

    threading.Thread(target=watch_parent, name="Parent-Watchdog", daemon=True).start()
    # Upstream loader and model functions print diagnostics. The entire
    # process's normal stdout is redirected, including inference threads.
    with contextlib.redirect_stdout(sys.stderr):
        for line in sys.stdin:
            request = {}
            try:
                request = json.loads(line)
                command, payload = request.get("command"), request.get("payload") or {}
                if recorder.running and command in {"load", "start", "preview"}:
                    raise ValueError("请先停止录音，再加载音色或进行变声")
                if command == "devices":
                    refresh = bool(payload.get('refresh'))
                    if refresh and (session.running or session.streams or recorder.running or recorder.saving):
                        raise ValueError('请先停止试听或录音，再刷新耳机设备')
                    found = devices(refresh=refresh)
                    send({"event": "devices", "devices": found})
                    result = {"devices": found}
                elif command == "load":
                    session.stop()
                    notify(phase="loading", message="正在读取音色和模型")
                    result = engine.load(payload["reference_path"])
                    notify(phase="ready", message="音色已加载，可以试听或开始实时变声", model_loaded=True, reference_path=engine.reference_path, device=engine.device_name, inference_precision=result.get('inference_precision', 'fp32'))
                elif command == "start":
                    preset = payload.get("preset", {})
                    reference = preset.get("reference_path") or payload.get("reference_path")
                    if reference and str(os.path.realpath(reference)) != engine.reference_path:
                        session.stop()
                        engine.load(reference)
                    session.stop()
                    found = devices(refresh=True)
                    send({"event": "devices", "devices": found})
                    result = session.start(payload)
                elif command == "stop":
                    result = session.stop()
                    notify(phase="ready" if engine.reference is not None else "idle", mode='', message="实时变声已停止", input_level=0, output_level=0, queue_age_ms=0, input_buffer_ms=0, output_buffer_ms=0)
                elif command == "preview":
                    preset = payload.get("preset", {})
                    reference = preset.get("reference_path") or payload.get("reference_path")
                    if reference and str(os.path.realpath(reference)) != engine.reference_path:
                        if session.running:
                            raise ValueError("请先停止实时变声，再更换试听音色")
                        engine.load(reference)
                    result = session.preview(payload)
                    notify(phase="ready", message="试听已生成", model_loaded=True, reference_path=engine.reference_path, device=engine.device_name)
                elif command == "status":
                    result = dict(state)
                elif command == "record_start":
                    if session.running:
                        raise ValueError("请先停止实时变声，再录制语音")
                    result = recorder.start(payload)
                elif command == "record_stop":
                    result = recorder.stop()
                elif command == "shutdown":
                    recorder.close()
                    result = session.stop()
                    send({"id": request.get("id"), "ok": True, "result": result})
                    break
                else:
                    raise ValueError("未知工作进程命令")
                send({"id": request.get("id"), "ok": True, "result": result})
            except Exception as error:
                traceback.print_exc(file=sys.stderr)
                if isinstance(request, dict):
                    request_id = request.get("id")
                else:
                    request_id = None
                retryable_device_error = isinstance(request, dict) and request.get('command') == 'start' and engine.reference is not None and not session.running and (isinstance(error, ValueError) or type(error).__name__ == 'PortAudioError')
                notify(phase="ready" if retryable_device_error else "error", mode='', message=str(error), input_level=0, output_level=0)
                send({"id": request_id, "ok": False, "error": str(error)})
        recorder.close()
        session.stop()


if __name__ == "__main__":
    main()
