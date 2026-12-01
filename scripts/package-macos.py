#!/usr/bin/env python3
"""Build a clean, relocatable public Apple Silicon release, never the local app."""
import argparse
import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UV_VERSION = '0.9.13'
UV_BINARY_SHA256 = '11609c939296348c7cc1e1231b3fbf7ca90a603a4c494ec72b59d7ceafa695e1'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def bootstrap_files(cache, source):
    """Use a fixed official wheel; no Python/pip installation on the target Mac."""
    licenses = ROOT / '.runtime/bootstrap' / ('uv-' + UV_VERSION + '.dist-info/licenses')
    if source and source.is_file() and digest(source) == UV_BINARY_SHA256 and licenses.is_dir():
        return source, licenses
    manifest = json.loads((ROOT / 'scripts/macos-bootstrap-manifest.json').read_text())
    wheel = cache / manifest['filename']
    if not wheel.is_file() or digest(wheel) != manifest['sha256']:
        cache.mkdir(parents=True, exist_ok=True)
        temporary = wheel.with_suffix('.download')
        with urllib.request.urlopen(manifest['url'], timeout=60) as response, temporary.open('wb') as output:
            shutil.copyfileobj(response, output)
        if digest(temporary) != manifest['sha256']:
            temporary.unlink()
            raise RuntimeError('Official uv wheel checksum mismatch')
        temporary.replace(wheel)
    extracted = cache / 'uv-extracted'
    extracted.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(wheel) as archive:
        binary_name = next(n for n in archive.namelist() if n.endswith('.data/scripts/uv'))
        binary = extracted / 'uv'
        binary.write_bytes(archive.read(binary_name))
        for name in ('LICENSE-MIT', 'LICENSE-APACHE'):
            member = next(n for n in archive.namelist() if n.endswith('/licenses/' + name))
            (extracted / name).write_bytes(archive.read(member))
    if digest(binary) != UV_BINARY_SHA256:
        raise RuntimeError('Official uv executable checksum mismatch')
    binary.chmod(0o755)
    return binary, extracted


def build():
    env = os.environ.copy()
    env['CLANG_MODULE_CACHE_PATH'] = str(ROOT / '.runtime/clang-cache')
    env['SWIFTPM_MODULECACHE_OVERRIDE'] = str(ROOT / '.runtime/swift-cache')
    run(['swift', 'build', '-c', 'release', '--disable-sandbox',
         '--cache-path', ROOT / '.runtime/swiftpm-cache',
         '--config-path', ROOT / '.runtime/swiftpm-config',
         '--security-path', ROOT / '.runtime/swiftpm-security',
         '-Xswiftc', '-file-prefix-map', '-Xswiftc', str(ROOT) + '=.',
         '-Xswiftc', '-debug-prefix-map', '-Xswiftc', str(ROOT) + '=.'], cwd=ROOT, env=env)


def copy_file(source, destination):
    if not source.is_file() or source.is_symlink():
        raise RuntimeError('Required public file missing or symlink: ' + str(source.relative_to(ROOT)))
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def public_payload(payload):
    files = list((ROOT / 'backend').glob('*.py'))
    files += [ROOT / 'backend/assets' / name for name in
              ('silero_vad.jit', 'silero-vad-source.json', 'LICENSE-silero-vad.txt')]
    files += [ROOT / 'scripts' / name for name in ('install_runtime.py', 'setup-runtime.sh')]
    files += [ROOT / name for name in ('requirements-engine.txt', 'LICENSE', 'THIRD_PARTY_NOTICES.md')]
    pack = ROOT / '声线素材/基础三声线'
    metadata = json.loads((pack / 'sources.json').read_text())
    if len(metadata['voices']) != 3:
        raise RuntimeError('Public pack must contain exactly three AISHELL voices')
    for voice in metadata['voices']:
        if digest(pack / voice['file']) != voice['sha256']:
            raise RuntimeError('Public voice checksum mismatch: ' + voice['file'])
    files += [pack / name for name in ('sources.json', '来源与使用说明.md', 'LICENSE-Apache-2.0.txt')]
    files += [pack / voice['file'] for voice in metadata['voices']]
    for source in files:
        copy_file(source, payload / source.relative_to(ROOT))


def package(version, skip_build=False, uv_source=None):
    if sys.platform != 'darwin' or os.uname().machine != 'arm64':
        raise RuntimeError('Build this release on Apple Silicon macOS with Swift 6')
    if not version or any(c not in '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.-' for c in version):
        raise RuntimeError('Invalid release version')
    # Explicit public stage keeps the app currently used by the author untouched.
    output = ROOT / 'dist/public'
    stage = output / ('VoiceLab-' + version + '-macOS-arm64')
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    if not skip_build:
        build()
    app = stage / '声线工坊.app'
    contents = app / 'Contents'
    binary = contents / 'MacOS/VoiceLab'
    copy_file(ROOT / '.build/release/VoiceLab', binary)
    binary.chmod(0o755)
    run(['/usr/bin/strip', '-S', binary])
    resources = contents / 'Resources'
    payload = resources / 'Payload'
    public_payload(payload)
    uv, licenses = bootstrap_files(output / 'build-cache', uv_source or ROOT / '.runtime/bootstrap/bin/uv')
    uv_target = payload / 'bootstrap/uv'
    copy_file(uv, uv_target)
    uv_target.chmod(0o755)
    for license_name in ('LICENSE-MIT', 'LICENSE-APACHE'):
        copy_file(licenses / license_name, payload / 'bootstrap' / (license_name + '-uv.txt'))
    manifest = dict(version=version, files=sorted(p.relative_to(payload).as_posix() for p in payload.rglob('*') if p.is_file()))
    (payload / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n')
    (resources / 'PublicBundle.json').write_text(json.dumps(dict(version=version, schema=1)) + '\n')
    info = plistlib.loads((ROOT / 'config/Info.plist').read_bytes())
    info['CFBundleShortVersionString'] = version
    info['CFBundleVersion'] = '1'
    (contents / 'Info.plist').write_bytes(plistlib.dumps(info))
    # Sign each copied Mach-O before signing the outer bundle. No notarization claim.
    run(['/usr/bin/codesign', '--force', '--sign', '-', uv_target])
    run(['/usr/bin/codesign', '--force', '--sign', '-', '--identifier', 'local.voicelab.desktop', app])
    run(['/usr/bin/codesign', '--verify', '--deep', '--strict', app])
    for name in ('README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md'):
        copy_file(ROOT / name, stage / name)
    docs = ROOT / 'docs'
    if not docs.is_dir():
        raise RuntimeError('docs/ is required before publishing')
    for source in docs.rglob('*'):
        if source.is_file():
            copy_file(source, stage / source.relative_to(ROOT))
    # Refuse accidental private/developer content in text or compiled Swift paths.
    private_prefix = str(Path.home()).encode()
    for path in stage.rglob('*'):
        if path.is_file() and private_prefix in path.read_bytes():
            raise RuntimeError('Private home directory leaked into public artifact: ' + str(path.relative_to(stage)))
    archive = output / (stage.name + '.zip')
    if archive.exists():
        archive.unlink()
    # Set ZIP's UTF-8 flag for Chinese filenames; preserve Unix executable modes.
    # ditto can omit that flag, which confuses non-Apple unzip implementations.
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as bundle:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                bundle.write(path, path.relative_to(stage.parent).as_posix())
    checksum = digest(archive)
    archive.with_suffix('.zip.sha256').write_text(checksum + '  ' + archive.name + '\n')
    print(json.dumps(dict(archive=str(archive), sha256=checksum, size_bytes=archive.stat().st_size), indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', default='0.1.0')
    parser.add_argument('--skip-build', action='store_true', help='Reuse .build/release/VoiceLab after compiling')
    parser.add_argument('--uv-source', type=Path, help='Use a cached official uv 0.9.13 arm64 executable')
    args = parser.parse_args()
    package(args.version, args.skip_build, args.uv_source)
