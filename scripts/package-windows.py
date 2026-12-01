#!/usr/bin/env python3
"""Bundle code and the public reference pack, excluding user audio and secrets."""
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    output = ROOT / 'dist/VoiceLab-Windows-3Voices.zip'
    output.parent.mkdir(exist_ok=True)
    files = [ROOT / f for f in ('README.md', 'Windows测试说明.md', 'LICENSE', '.gitignore', 'requirements-engine.txt',
                                '启动声线工坊-Windows.bat', '修复运行环境-Windows.bat', 'scripts/setup-windows.ps1',
                                'scripts/windows-prerequisites.ps1', 'scripts/windows-bootstrap-manifest.json',
                                'scripts/install_runtime.py')]
    for folder in ('backend', 'desktop', 'tests'):
        files.extend(p for p in (ROOT / folder).rglob('*') if p.is_file() and p.suffix in {'.py', '.txt'})
    if not (ROOT / 'desktop/windows_app.py').exists():
        raise RuntimeError('Windows desktop source is missing')
    # The local speech detector must work offline on a clean installation.
    # Keep its original model bytes, provenance and MIT notice together.
    vad_assets = ROOT / 'backend/assets'
    vad_manifest = json.loads((vad_assets / 'silero-vad-source.json').read_text(encoding='utf-8'))
    vad_model = vad_assets / 'silero_vad.jit'
    if hashlib.sha256(vad_model.read_bytes()).hexdigest() != vad_manifest['sha256']:
        raise RuntimeError('Bundled speech detector checksum failed')
    files.extend(vad_assets / name for name in ('silero_vad.jit', 'silero-vad-source.json', 'LICENSE-silero-vad.txt'))
    pack = ROOT / '声线素材/基础三声线'
    manifest = json.loads((pack / 'sources.json').read_text(encoding='utf-8'))
    if len(manifest.get('voices', [])) != 3:
        raise RuntimeError('The built-in reference pack must include all three voices')
    files.extend(pack / name for name in ('sources.json', '来源与使用说明.md', 'LICENSE-Apache-2.0.txt'))
    audio_files = []
    for voice in manifest['voices']:
        filename = voice['file']
        if Path(filename).name != filename or '/' in filename or '\\' in filename:
            raise RuntimeError('Invalid bundled voice filename')
        file = pack / filename
        if hashlib.sha256(file.read_bytes()).hexdigest() != voice['sha256']:
            raise RuntimeError('Bundled voice checksum failed: ' + filename)
        files.append(file)
        audio_files.append(file)
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(set(files)):
            relative = file.relative_to(ROOT)
            if '__pycache__' in relative.parts:
                continue
            if any(part.startswith(('.deploy', '.data', '.runtime', '.venv')) for part in relative.parts):
                raise RuntimeError('Private file in packaging manifest: ' + str(relative))
            archive.write(file, str(Path('VoiceLab') / relative))
    with zipfile.ZipFile(output) as archive:
        assert all('/.data/' not in name and '/.runtime/' not in name and '/.deploy_' not in name for name in archive.namelist())
        for file in audio_files:
            name = str(Path('VoiceLab') / file.relative_to(ROOT))
            if archive.read(name) != file.read_bytes():
                raise RuntimeError('Voice asset mismatch in archive')
    shutil.copyfile(output, output.with_name('VoiceLab-Windows.zip'))
    print(str(output))
    print('Clean launch bundle: %d files, %d bytes' % (len(files), output.stat().st_size))


if __name__ == '__main__':
    main()
