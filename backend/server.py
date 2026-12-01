#!/usr/bin/env python3
"""Loopback-only desktop API, usable before installing the ML runtime.

The heavyweight engine runs in a separate virtual environment. This service
remains responsive during dependency installation, model download and inference.
"""
import argparse
import hmac
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import Future, TimeoutError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from storage import Store
from process_lifetime import parent_alive

ROOT = Path(__file__).resolve().parents[1]


class Service:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.data_dir = self.root / '.data'
        self.store = Store(self.data_dir)
        self.lock = threading.RLock()
        self.operation = threading.Lock()
        self.worker = None
        self.pending = {}
        self.installing = False
        self.progress = ''
        self.last_error = ''
        self.devices = []
        self.engine = dict(phase='idle', message='导入参考声线并安装本地模型环境。', latency_ms=0,
                           input_level=0, output_level=0, device='未加载', voice_id=None, previewing=False)
        self.voice_id = None
        self.closed = False
        self.log_path = self.data_dir / 'runtime.log'
        try:
            self.store.install_bundled_pack(self.root / '声线素材' / '基础三声线')
            self.store.install_bundled_pack(self.root / '声线素材' / '个人声线')
            if self.store.snapshot()['voices']:
                self.engine['message'] = '选择男声、童声或女声预设，再加载对应声线。'
        except Exception as exc:
            self.last_error = '内置声线初始化失败：%s。请重新解压完整测试包。' % exc

    @property
    def python(self):
        return self.root / '.venv' / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')

    def runtime_ready(self):
        marker = self.root / '.runtime' / 'ready.json'
        return self.python.exists() and marker.exists() and (self.root / '.runtime/seed-vc/real-time-gui.py').exists()

    def state(self):
        with self.lock:
            return dict(runtime=dict(ready=self.runtime_ready(), installing=self.installing, progress=self.progress),
                        engine=dict(self.engine), devices=list(self.devices), last_error=self.last_error,
                        **self.store.snapshot())

    def failure(self, error):
        with self.lock:
            self.last_error = str(error)
            self.engine.update(phase='error', message=str(error), input_level=0, output_level=0)

    def install(self):
        with self.lock:
            if self.installing:
                return
            if self.engine['phase'] in {'loading', 'running'} or self.operation.locked() or self.engine.get('recording'):
                raise ValueError('请先停止变声，再安装环境。')
            self.installing = True
            self.progress = '正在准备 Python 与模型依赖，首次安装需要下载文件。'
            self.last_error = ''

        def run():
            try:
                if self.worker:
                    self.stop_worker()
                with self.log_path.open('a') as log:
                    process = subprocess.Popen([sys.executable, str(self.root / 'scripts/install_runtime.py')],
                                               cwd=str(self.root), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                               text=True, bufsize=1)
                    for line in process.stdout:
                        log.write(line)
                        log.flush()
                        with self.lock:
                            self.progress = line.strip()[-600:]
                    if process.wait() != 0:
                        raise RuntimeError('环境安装失败：%s。详情见 .data/runtime.log。' % self.progress)
                with self.lock:
                    self.progress = '环境已安装，首次加载声线时会下载神经网络权重。'
                self.rpc('devices', timeout=90)
            except Exception as exc:
                self.failure(exc)
            finally:
                with self.lock:
                    self.installing = False
        threading.Thread(target=run, daemon=True).start()

    def ensure_worker(self):
        with self.lock:
            if self.worker and self.worker.poll() is None:
                return
            if not self.runtime_ready():
                raise ValueError('请先点击「安装模型环境」。')
            env = os.environ.copy()
            env.update(VOICELAB_ROOT=str(self.root), PYTHONUNBUFFERED='1', PYTORCH_ENABLE_MPS_FALLBACK='1',
                       PYTHONUTF8='1', HF_HOME=str(self.root / '.runtime/huggingface'), OMP_NUM_THREADS='4')
            log = self.log_path.open('a')
            self.worker = subprocess.Popen([str(self.python), str(self.root / 'backend/worker.py')],
                                           cwd=str(self.root), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=log, text=True, bufsize=1)
            log.close()
            worker = self.worker

            def read():
                try:
                    for line in worker.stdout:
                        try:
                            reply = json.loads(line)
                        except ValueError:
                            continue
                        with self.lock:
                            if reply.get('event') == 'state':
                                self.engine.update(reply.get('state', {}))
                            elif reply.get('event') == 'devices':
                                self.devices = reply.get('devices', [])
                            elif 'id' in reply:
                                future = self.pending.pop(reply['id'], None)
                                if future and not future.done():
                                    if reply.get('ok'):
                                        future.set_result(reply.get('result') or {})
                                    else:
                                        future.set_exception(RuntimeError(reply.get('error', '模型运行失败')))
                finally:
                    with self.lock:
                        if worker is self.worker:
                            for future in self.pending.values():
                                if not future.done():
                                    future.set_exception(RuntimeError('模型进程已退出，详情见 .data/runtime.log。'))
                            self.pending.clear()
                            if not self.closed:
                                self.engine.update(phase='error', message='模型进程已退出，请重新加载声线。', input_level=0, output_level=0)
            threading.Thread(target=read, daemon=True).start()

    def rpc(self, command, payload=None, timeout=60):
        self.ensure_worker()
        request_id = uuid.uuid4().hex
        future = Future()
        try:
            with self.lock:
                self.pending[request_id] = future
                self.worker.stdin.write(json.dumps(dict(id=request_id, command=command, payload=payload or {})) + '\n')
                self.worker.stdin.flush()
            result = future.result(timeout=timeout)
            if command == 'devices' and 'devices' in result:
                with self.lock:
                    self.devices = result['devices']
            return result
        except TimeoutError:
            self.stop_worker()
            self.failure('模型操作超时，进程已停止，麦克风已释放。')
            raise RuntimeError('模型操作超时，请查看本地运行日志。')
        finally:
            with self.lock:
                self.pending.pop(request_id, None)

    def start_job(self, task, message):
        if not self.operation.acquire(blocking=False):
            raise ValueError('上一项模型操作还在进行，请稍候。')
        with self.lock:
            self.engine.update(phase='loading', message=message)
            self.last_error = ''

        def run():
            try:
                task()
            except Exception as exc:
                self.failure(exc)
            finally:
                self.operation.release()
        threading.Thread(target=run, daemon=True).start()

    def load(self, voice_id):
        if self.installing:
            raise ValueError('模型环境还在安装，请稍候。')
        if self.engine.get('recording'):
            raise ValueError('请先结束录音。')
        voice = self.store.voice(voice_id)
        if not self.runtime_ready():
            raise ValueError('请先安装模型环境。')
        def task():
            with self.lock:
                self.voice_id = None
                self.engine['voice_id'] = None
            self.rpc('stop')
            self.rpc('load', dict(reference_path=voice['reference_path']), timeout=1800)
            with self.lock:
                self.voice_id = voice_id
                self.engine['voice_id'] = voice_id
        self.start_job(task, '正在加载 Seed-VC，首次加载需要下载模型权重…')

    def start(self, payload):
        if not self.operation.acquire(blocking=False):
            raise ValueError('模型正在处理上一项操作，请稍候。')
        try:
            return self._start(payload)
        finally:
            self.operation.release()

    def _start(self, payload):
        if self.engine.get('recording') or self.installing:
            raise ValueError('请先结束录音或环境安装。')
        preset = self.store.preset(payload.get('preset_id'))
        if self.engine['phase'] != 'ready' or self.voice_id != preset['voice_id']:
            raise ValueError('请先加载这个预设对应的参考声线。')
        ids = {d['id']: d for d in self.devices}
        mode = payload.get('mode', 'chat')
        if mode not in {'chat', 'monitor'}:
            raise ValueError('请选择实时聊天或实时耳机试听模式。')
        input_id, output_id = payload.get('input_device'), payload.get('output_device')
        if input_id not in ids or ids[input_id]['input_channels'] < 1:
            raise ValueError('请选择有效的输入麦克风。')
        if output_id not in ids or ids[output_id]['output_channels'] < 1:
            raise ValueError('请选择有效的声音输出设备。')
        if mode == 'chat' and not ids[output_id]['is_virtual']:
            raise ValueError('实时聊天输出需要虚拟音频设备；本机试听请选择「实时耳机试听」。')
        if mode == 'monitor' and ids[output_id]['is_virtual']:
            raise ValueError('实时耳机试听请选择耳机等实体播放设备。')
        if ids[input_id]['is_virtual']:
            raise ValueError('输入请选择实体麦克风，避免虚拟音频回环。')
        monitor = payload.get('monitor_device')
        if monitor in ('', -1, '-1'):
            monitor = None
        if mode == 'monitor' and monitor is not None:
            raise ValueError('实时耳机试听只需选择一个播放设备。')
        if monitor is not None and (monitor not in ids or ids[monitor]['output_channels'] < 1 or ids[monitor]['is_virtual']):
            raise ValueError('监听请选择耳机或扬声器，不能选择虚拟设备。')
        command = dict(preset=preset, input_device=input_id, output_device=output_id, monitor_device=monitor)
        # Preserve device identity across Bluetooth reconnects and PortAudio
        # re-enumeration: an old AirPods index must never become the speaker.
        command['input_device_name'] = payload.get('input_device_name') or ids[input_id]['name']
        command['output_device_name'] = payload.get('output_device_name') or ids[output_id]['name']
        if monitor is not None:
            command['monitor_device_name'] = payload.get('monitor_device_name') or ids[monitor]['name']
        if mode == 'monitor':
            command['mode'] = mode
        return self.rpc('start', command, timeout=120)

    def preview(self, payload):
        if self.engine.get('recording'):
            raise ValueError('请先结束录音，再生成试听。')
        if self.engine['phase'] != 'ready':
            raise ValueError('请先加载声线，并停止实时变声后试听。')
        preset = self.store.preset(payload.get('preset_id'))
        if self.voice_id != preset['voice_id']:
            raise ValueError('请先加载预设对应的参考声线。')
        source = Path(payload.get('source_path', '')).expanduser().resolve(strict=True)
        if not source.is_file() or source.stat().st_size > 100 * 1024 * 1024:
            raise ValueError('请选择小于 100 MB 的试听音频。')
        if not self.operation.acquire(blocking=False):
            raise ValueError('模型正忙，请稍候。')
        output = self.data_dir / 'previews' / (uuid.uuid4().hex + '.wav')
        output.parent.mkdir(exist_ok=True, mode=0o700)
        try:
            with self.lock:
                self.engine['previewing'] = True
            return self.rpc('preview', dict(preset=preset, source_path=str(source), output_path=str(output)), timeout=600)
        finally:
            with self.lock:
                self.engine['previewing'] = False
            self.operation.release()

    def record_start(self, payload):
        if not self.operation.acquire(blocking=False):
            raise ValueError('模型正忙，请稍后录音。')
        try:
            if self.engine['phase'] in {'running', 'loading', 'previewing'} or self.installing:
                raise ValueError('请先停止变声和模型操作，再录音。')
            if self.engine.get('recording'):
                raise ValueError('录音已开启，请先停止。')
            input_id = payload.get('input_device')
            device = next((d for d in self.devices if d['id'] == input_id), None)
            if not device or device['input_channels'] < 1 or device['is_virtual']:
                raise ValueError('请选择实体麦克风。')
            folder = self.data_dir / 'recordings'
            folder.mkdir(exist_ok=True, mode=0o700)
            return self.rpc('record_start', dict(input_device=input_id, output_path=str(folder / (uuid.uuid4().hex + '.wav'))))
        finally:
            self.operation.release()

    def record_stop(self):
        return self.rpc('record_stop', timeout=60)

    def stop_worker(self):
        with self.lock:
            worker = self.worker
            self.worker = None
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError('模型进程已停止。'))
            self.pending.clear()
        if worker and worker.poll() is None:
            try:
                worker.stdin.write(json.dumps(dict(id='shutdown', command='shutdown', payload={})) + '\n')
                worker.stdin.flush()
                worker.wait(timeout=4)
            except Exception:
                worker.terminate()
                try:
                    worker.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    worker.kill()

    def close(self):
        self.closed = True
        self.stop_worker()


class Handler(BaseHTTPRequestHandler):
    server_version = 'VoiceLab/0.1'

    def log_message(self, *args):
        pass

    def reply(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        if not hmac.compare_digest(self.headers.get('X-VoiceLab-Token', ''), self.server.token):
            self.reply(401, dict(ok=False, error='未授权的本地请求。'))
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path == '/api/state':
            self.reply(200, self.server.service.state())
        else:
            self.reply(404, dict(ok=False, error='接口不存在。'))

    def do_POST(self):
        if not self.authorized():
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 <= length <= 1024 * 1024:
                raise ValueError('请求体过大。')
            payload = json.loads(self.rfile.read(length) or b'{}')
            if not isinstance(payload, dict):
                raise ValueError('请求数据格式无效。')
            service = self.server.service
            result = {}
            if self.path == '/api/shutdown':
                self.reply(200, dict(ok=True))
                def shutdown():
                    service.close()
                    self.server.shutdown()
                threading.Thread(target=shutdown, daemon=True).start()
                return
            elif self.path == '/api/runtime/install':
                service.install()
            elif self.path == '/api/voices/import':
                result = dict(voice=service.store.import_voice(payload.get('path', ''), payload.get('name')))
            elif self.path == '/api/presets/save':
                if service.engine['phase'] == 'running':
                    raise ValueError('请先停止变声，再修改预设。')
                result = dict(preset=service.store.save_preset(payload))
            elif self.path == '/api/devices/refresh':
                if service.engine['phase'] in {'running', 'loading', 'previewing'} or service.engine.get('recording') or service.operation.locked():
                    raise ValueError('请先停止试听、变声或录音，再刷新设备。')
                result = service.rpc('devices', dict(refresh=True), timeout=90)
            elif self.path == '/api/engine/load':
                service.load(payload.get('voice_id'))
            elif self.path == '/api/audio/start':
                result = service.start(payload)
            elif self.path == '/api/audio/stop':
                if service.worker:
                    result = service.rpc('stop', timeout=30)
            elif self.path == '/api/preview':
                result = service.preview(payload)
            elif self.path == '/api/recording/start':
                result = service.record_start(payload)
            elif self.path == '/api/recording/stop':
                result = service.record_stop()
            else:
                self.reply(404, dict(ok=False, error='接口不存在。'))
                return
            self.reply(200, dict(ok=True, **result))
        except (ValueError, TypeError, KeyError, FileNotFoundError, RuntimeError) as exc:
            self.reply(400, dict(ok=False, error=str(exc)))
        except Exception as exc:
            self.server.service.failure(exc)
            self.reply(500, dict(ok=False, error=str(exc)))

    def do_DELETE(self):
        if not self.authorized():
            return
        try:
            service = self.server.service
            if service.engine['phase'] in {'running', 'loading'} or service.operation.locked() or service.engine.get('recording'):
                raise ValueError('请先停止音频与模型操作，再删除。')
            if self.path.startswith('/api/presets/'):
                service.store.delete_preset(self.path.rsplit('/', 1)[-1])
            elif self.path.startswith('/api/voices/'):
                voice_id = self.path.rsplit('/', 1)[-1]
                service.store.delete_voice(voice_id)
                if voice_id == service.voice_id:
                    service.voice_id = None
                    service.engine.update(phase='idle', message='请选择新的参考声线。', voice_id=None)
            else:
                raise ValueError('接口不存在。')
            self.reply(200, dict(ok=True))
        except (ValueError, RuntimeError) as exc:
            self.reply(400, dict(ok=False, error=str(exc)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--token', default=os.environ.get('VOICELAB_TOKEN'))
    args = parser.parse_args()
    token = args.token or secrets.token_urlsafe(32)
    service = Service()
    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    server.daemon_threads = True
    server.service = service
    server.token = token
    # Parent loss closes the microphone and model, even if the desktop app crashes.
    parent = os.getppid()
    def watch_parent():
        while not service.closed:
            time.sleep(2)
            if not parent_alive(parent):
                service.close()
                server.shutdown()
                break
    threading.Thread(target=watch_parent, daemon=True).start()
    def shutdown_on_signal(signum, frame):
        service.closed = True
        threading.Thread(target=server.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, shutdown_on_signal)
    signal.signal(signal.SIGINT, shutdown_on_signal)
    if service.runtime_ready():
        def refresh():
            try:
                service.rpc('devices', timeout=90)
            except Exception as exc:
                service.failure(exc)
        threading.Thread(target=refresh, daemon=True).start()
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        service.close()
        server.server_close()


if __name__ == '__main__':
    main()
