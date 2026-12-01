#!/usr/bin/env python3
"""Verify authenticated HTTP -> worker -> real model -> WAV, without mic capture."""
import http.client
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['HF_HUB_OFFLINE'] = '1'
from backend.server import Handler, Service


def main():
    with tempfile.TemporaryDirectory(prefix='voicelab-service-') as folder:
        root = Path(folder)
        for name in ('backend', '.venv', '.runtime'):
            (root / name).symlink_to(ROOT / name, target_is_directory=True)
        service = Service(root)
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.service, server.token = service, secrets.token_hex(32)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def request(path, body=None, method=None):
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=120)
            conn.request(method or ('POST' if body is not None else 'GET'), path,
                         body=json.dumps(body) if body is not None else None,
                         headers={'X-VoiceLab-Token': server.token, 'Content-Type': 'application/json'})
            response = conn.getresponse()
            result = json.loads(response.read())
            conn.close()
            if response.status >= 400:
                raise RuntimeError(result)
            return result
        try:
            request('/api/devices/refresh', {})
            reference = ROOT / '.runtime/seed-vc/examples/reference/s2p1.wav'
            source = ROOT / '.runtime/smoke/source.wav'
            voice = request('/api/voices/import', dict(path=str(reference), name='服务验收声线'))['voice']
            assert isinstance(voice['created_at'], (int, float))
            preset = request('/api/presets/save', dict(name='服务验收预设', voice_id=voice['id'], steps=4))['preset']
            request('/api/engine/load', dict(voice_id=voice['id']))
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                state = request('/api/state')
                if state['engine']['phase'] == 'error':
                    raise RuntimeError(state['engine']['message'])
                if state['engine'].get('voice_id') == voice['id']:
                    break
                time.sleep(.2)
            else:
                raise RuntimeError('Model load deadline exceeded')
            result = request('/api/preview', dict(preset_id=preset['id'], source_path=str(source)))
            output = Path(result['output_path'])
            assert output.exists() and output.stat().st_size > 48000
            report = dict(engine=state['engine']['device'], devices=len(state['devices']),
                          preview_bytes=output.stat().st_size, duration_seconds=result['duration_seconds'],
                          model_voice_matches=state['engine']['voice_id'] == voice['id'])
            print(json.dumps(report, ensure_ascii=False, indent=2))
            (ROOT / '.runtime/smoke/service-report.json').write_text(json.dumps(report, indent=2))
        finally:
            service.close()
            server.shutdown()
            server.server_close()


if __name__ == '__main__':
    main()
