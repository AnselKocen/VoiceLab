"""Validated, atomic local storage. Voice recordings never leave this folder."""
import json
import hashlib
import math
import os
import shutil
import threading
import time
import uuid
from pathlib import Path


DEFAULT_PRESET = dict(steps=6, cfg=0.7, block_ms=400, crossfade_ms=40,
                      context_ms=500, gate_db=-50.0, gain_db=0.0)


def preset_values(payload):
    ranges = {'steps': (4, 30), 'cfg': (0.0, 1.0), 'block_ms': (160, 1200),
              'crossfade_ms': (20, 100), 'context_ms': (500, 4000),
              'gate_db': (-80, -10), 'gain_db': (-24, 12)}
    values = {}
    for field, (low, high) in ranges.items():
        value = payload.get(field, DEFAULT_PRESET[field])
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError('%s 必须在 %s 至 %s 之间。' % (field, low, high))
        values[field] = int(value) if field in {'steps', 'block_ms', 'crossfade_ms', 'context_ms'} else float(value)
    for field in ('block_ms', 'crossfade_ms', 'context_ms'):
        values[field] = round(values[field] / 20) * 20
    return values


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.voices_dir = self.root / 'voices'
        self.voices_dir.mkdir(exist_ok=True, mode=0o700)
        self.path = self.root / 'library.json'
        self.lock = threading.RLock()
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding='utf-8'))
        else:
            self.data = {'voices': [], 'presets': []}

    def _write(self):
        temp = self.path.with_suffix('.tmp')
        temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding='utf-8')
        os.chmod(temp, 0o600)
        os.replace(str(temp), str(self.path))

    def snapshot(self):
        with self.lock:
            return json.loads(json.dumps(self.data))

    def install_bundled_pack(self, directory):
        """Install a reference pack once, preserving user edits/deletions."""
        directory = Path(directory).resolve()
        manifest_path = directory / 'sources.json'
        if not manifest_path.exists():
            return []
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        pack_id = manifest.get('pack_id')
        if not isinstance(pack_id, str) or not pack_id:
            raise ValueError('内置声线包缺少标识。')
        with self.lock:
            if pack_id in self.data.get('installed_voice_packs', []):
                return []
            entries = manifest.get('voices', [])
            if not isinstance(entries, list) or not entries:
                raise ValueError('内置声线包为空。')
            validated = []
            for entry in entries:
                name = self.name(entry.get('name'))
                filename = entry.get('file')
                if not isinstance(filename, str) or Path(filename).name != filename or '/' in filename or '\\' in filename:
                    raise ValueError('内置声线文件路径无效。')
                source = (directory / filename).resolve(strict=True)
                if source.parent != directory or source.suffix.lower() != '.wav':
                    raise ValueError('内置声线文件路径无效。')
                digest = hashlib.sha256(source.read_bytes()).hexdigest()
                if digest != entry.get('sha256'):
                    raise ValueError('内置声线校验失败：' + name)
                presets = entry.get('presets', [])
                if not isinstance(presets, list) or any(not isinstance(p, dict) for p in presets):
                    raise ValueError('内置声线预设格式无效。')
                # Bundle paths and old voice UUIDs are intentionally never
                # imported. New local IDs connect the portable presets.
                normalized = [dict(name=self.name(p.get('name')), **preset_values(p)) for p in presets]
                validated.append((entry, name, source, digest, normalized))
            original = json.loads(json.dumps(self.data))
            created = []
            installed = []
            try:
                for entry, name, source, digest, presets in validated:
                    voice = None
                    # Reuse the same audio if the user already imported it.
                    for existing in self.data['voices']:
                        path = Path(existing['reference_path'])
                        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
                            voice = existing
                            break
                    if voice is None:
                        voice_id = uuid.uuid4().hex
                        target = self.voices_dir / (voice_id + '.wav')
                        created.append(target)
                        shutil.copyfile(source, target)
                        os.chmod(target, 0o600)
                        voice = dict(id=voice_id, name=name, reference_path=str(target), created_at=time.time(),
                                     bundled_source=dict(pack_id=pack_id, speaker_id=entry.get('speaker_id'), sha256=digest))
                        self.data['voices'].append(voice)
                    if presets:
                        for preset in presets:
                            if not any(p['voice_id'] == voice['id'] and all(p.get(k) == v for k, v in preset.items())
                                       for p in self.data['presets']):
                                self.data['presets'].append(dict(id=uuid.uuid4().hex, voice_id=voice['id'], **preset))
                    elif not any(p['voice_id'] == voice['id'] for p in self.data['presets']):
                        self.data['presets'].append(dict(id=uuid.uuid4().hex, name=name, voice_id=voice['id'], **DEFAULT_PRESET))
                    installed.append(voice['id'])
                self.data.setdefault('installed_voice_packs', []).append(pack_id)
                self._write()
            except Exception:
                self.data = original
                for path in created:
                    path.unlink(missing_ok=True)
                raise
            return installed

    def voice(self, voice_id):
        with self.lock:
            for item in self.data['voices']:
                if item['id'] == voice_id:
                    return dict(item)
        raise ValueError('请先选择或导入一个参考声线。')

    def preset(self, preset_id):
        with self.lock:
            for item in self.data['presets']:
                if item['id'] == preset_id:
                    return dict(item)
        raise ValueError('请先保存并选择一个预设。')

    @staticmethod
    def name(value):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
            raise ValueError('名称需要为 1–80 个字符。')
        return value.strip()

    def import_voice(self, path, name):
        source = Path(path).expanduser().resolve(strict=True)
        if not source.is_file() or source.suffix.lower() not in {'.wav', '.flac', '.mp3', '.aiff', '.aif', '.m4a', '.ogg'}:
            raise ValueError('请选择 WAV、FLAC、MP3、AIFF、M4A 或 OGG 音频文件。')
        if not 0 < source.stat().st_size <= 100 * 1024 * 1024:
            raise ValueError('参考音频为空或超过 100 MB，请使用 3–30 秒的干净人声。')
        name = self.name(name or source.stem)
        voice_id = uuid.uuid4().hex
        target = self.voices_dir / (voice_id + source.suffix.lower())
        shutil.copyfile(str(source), str(target))
        os.chmod(target, 0o600)
        voice = dict(id=voice_id, name=name, reference_path=str(target), created_at=time.time())
        with self.lock:
            self.data['voices'].append(voice)
            try:
                self._write()
            except Exception:
                self.data['voices'].remove(voice)
                target.unlink(missing_ok=True)
                raise
        return voice

    def save_preset(self, payload):
        name = self.name(payload.get('name'))
        voice_id = self.voice(payload.get('voice_id'))['id']
        values = preset_values(payload)
        preset_id = payload.get('id') or uuid.uuid4().hex
        with self.lock:
            if payload.get('id') and not any(p['id'] == preset_id for p in self.data['presets']):
                raise ValueError('这个预设已不存在，请另存为新预设。')
            preset = dict(id=preset_id, name=name, voice_id=voice_id, **values)
            self.data['presets'] = [p for p in self.data['presets'] if p['id'] != preset_id] + [preset]
            self._write()
        return preset

    def delete_preset(self, preset_id):
        with self.lock:
            self.preset(preset_id)
            self.data['presets'] = [p for p in self.data['presets'] if p['id'] != preset_id]
            self._write()

    def delete_voice(self, voice_id):
        with self.lock:
            voice = self.voice(voice_id)
            self.data['voices'] = [v for v in self.data['voices'] if v['id'] != voice_id]
            self.data['presets'] = [p for p in self.data['presets'] if p['voice_id'] != voice_id]
            self._write()
            Path(voice['reference_path']).unlink(missing_ok=True)
