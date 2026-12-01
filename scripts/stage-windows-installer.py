#!/usr/bin/env python3
"""Create a Windows installer payload from an explicit, secret-free file list."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ('name', 'steps', 'cfg', 'block_ms', 'crossfade_ms', 'context_ms', 'gate_db', 'gain_db')


def digest(path):
    result = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def export_personal_library(stage):
    library = json.loads((ROOT / '.data/library.json').read_text(encoding='utf-8'))
    directory = stage / '声线素材/个人声线'
    directory.mkdir(parents=True)
    entries = []
    for index, voice in enumerate(library['voices'], 1):
        source = Path(voice['reference_path']).resolve(strict=True)
        if not source.is_file() or source.stat().st_size > 100 * 1024 * 1024:
            raise RuntimeError('Invalid personal voice reference: ' + voice['name'])
        filename = 'voice-%03d.wav' % index
        target = directory / filename
        if source.suffix.lower() == '.wav':
            shutil.copyfile(source, target)
        else:
            import soundfile as sf
            audio, rate = sf.read(source, dtype='float32', always_2d=True)
            sf.write(target, audio.mean(axis=1), rate, subtype='PCM_16')
        presets = [{key: item[key] for key in FIELDS}
                   for item in library['presets'] if item['voice_id'] == voice['id']]
        entries.append(dict(name=voice['name'], file=filename, sha256=digest(target), presets=presets))
    fingerprint = hashlib.sha256(json.dumps(entries, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]
    manifest = dict(pack_id='voicelab-personal-' + fingerprint,
                    purpose='Personal transfer requested by the owner; not an open-licensed public voice pack.',
                    voices=entries)
    (directory / 'sources.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    (directory / '个人使用说明.txt').write_text(
        '本声线包按当前用户要求用于自己的 Windows 电脑，包含其本地参考声线及调试预设。\n'
        '没有复制麦克风试听录音、聊天数据、旧系统路径、运行日志或账号令牌。\n'
        '阿里云公开样音不属于 Apache 开放声线包；相关来源说明见个人样音来源.json。\n', encoding='utf-8')
    provenance = ROOT / '.data/参考音频/CosyVoice公开样音/sources.json'
    if provenance.exists():
        original = json.loads(provenance.read_text(encoding='utf-8'))
        safe = dict(source_page=original.get('source_page'), retrieved_date=original.get('retrieved_date'),
                    open_license_provided=False,
                    voices=[{key: value for key, value in item.items()
                             if key in {'name', 'voice', 'url', 'original_sha256', 'wav_sha256'}}
                            for item in original.get('voices', [])])
        (directory / '个人样音来源.json').write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding='utf-8')
    return len(entries), sum(len(entry['presets']) for entry in entries)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--include-personal-library', action='store_true')
    parser.add_argument('--stage', type=Path, default=ROOT / '.runtime/windows-installer-stage')
    parser.add_argument('--bootstrap-cache', type=Path, default=ROOT / '.runtime/installer-cache')
    parser.add_argument('--allow-online-bootstrap', action='store_true',
                        help='Omit unavailable verified bootstrap archives; installer downloads them on demand')
    parser.add_argument('--public', action='store_true',
                        help='Public release: three open references; download vendor installers directly from their official sources')
    args = parser.parse_args()
    if args.public and args.include_personal_library:
        parser.error('--public cannot include the personal library')
    stage = args.stage.resolve()
    allowed_stages = {(ROOT / '.runtime' / name).resolve()
                      for name in ('windows-installer-stage', 'windows-public-stage')}
    if stage not in allowed_stages:
        raise RuntimeError('Staging must use the dedicated generated payload directory')
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    files = [ROOT / name for name in (
        'LICENSE', 'README.md', 'THIRD_PARTY_NOTICES.md', 'Windows测试说明.md', 'requirements-engine.txt',
        '启动声线工坊-Windows.bat', '修复运行环境-Windows.bat', 'scripts/setup-windows.ps1', 'scripts/windows-prerequisites.ps1',
        'scripts/windows-bootstrap-manifest.json', 'scripts/install_runtime.py',
        'desktop/windows_app.py', 'desktop/requirements.txt')]
    files.extend(path for path in (ROOT / 'docs').rglob('*')
                 if path.is_file() and path.suffix in {'.md', '.txt'})
    for folder in ('backend',):
        files.extend(path for path in (ROOT / folder).rglob('*')
                     if path.is_file() and '__pycache__' not in path.parts and path.suffix in {'.py', '.jit', '.json', '.txt'})
    files.extend(path for path in (ROOT / '声线素材/基础三声线').iterdir()
                 if path.is_file() and not path.name.startswith('.'))
    for source in sorted(set(files)):
        relative = source.relative_to(ROOT)
        if any(part.startswith(('.deploy', '.data', '.runtime', '.venv', '.git')) for part in relative.parts):
            raise RuntimeError('Private application state cannot be bundled: ' + str(relative))
        if not source.is_file():
            raise RuntimeError('Installer input missing: ' + str(relative))
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    bootstrap = json.loads((stage / 'scripts/windows-bootstrap-manifest.json').read_text(encoding='utf-8'))
    (stage / 'bootstrap').mkdir()
    bundled, online = [], []
    for key, asset in bootstrap['assets'].items():
        filename = asset['file']
        if Path(filename).name != filename or '/' in filename or '\\' in filename:
            raise RuntimeError('Unsafe bootstrap filename')
        if args.public:
            online.append(key)
            continue
        source = args.bootstrap_cache / filename
        if not source.is_file() or digest(source) != asset['sha256']:
            if args.allow_online_bootstrap:
                online.append(key)
                continue
            raise RuntimeError('Bootstrap checksum mismatch: ' + filename)
        shutil.copyfile(source, stage / 'bootstrap' / filename)
        bundled.append(key)
    voice_count, preset_count = export_personal_library(stage) if args.include_personal_library else (3, 3)
    payload = [dict(path=str(path.relative_to(stage)), bytes=path.stat().st_size, sha256=digest(path))
               for path in sorted(stage.rglob('*')) if path.is_file()]
    manifest = dict(schema_version=1, platform='windows-x64', public_release=args.public, personal_library=args.include_personal_library,
                    reference_voices=voice_count, presets=preset_count, bundled_bootstrap=bundled,
                    online_bootstrap=online, files=payload)
    (stage / 'payload-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(dict(stage=str(stage), files=len(payload), bytes=sum(p['bytes'] for p in payload),
                          voices=voice_count, presets=preset_count, bundled_bootstrap=bundled,
                          online_bootstrap=online), ensure_ascii=False))


if __name__ == '__main__':
    main()
