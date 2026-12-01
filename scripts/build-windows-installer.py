#!/usr/bin/env python3
"""Build a native Windows installer from the explicit staged application.

On macOS, use the project-local NSIS compiler with its matching official
Windows stubs. This does not freeze macOS Python binaries for Windows.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]


def validate_stage(stage):
    required = ('启动声线工坊-Windows.bat', 'scripts/setup-windows.ps1',
                'scripts/install_runtime.py', 'desktop/windows_app.py',
                'backend/server.py', 'backend/engine.py', 'backend/assets/silero_vad.jit',
                'scripts/windows-bootstrap-manifest.json')
    for name in required:
        if not (stage / name).is_file():
            raise ValueError('Windows 安装文件缺失：' + name)
    forbidden = {'.data', '.runtime', '.venv', '.git', '.aws', '.codex', '.agents', '.env', '__pycache__'}
    files = []
    for path in stage.rglob('*'):
        relative = path.relative_to(stage)
        if path.is_symlink():
            raise ValueError('安装文件不允许符号链接：' + str(relative))
        if (any(part in forbidden or part.startswith(('.deploy', '.env.')) for part in relative.parts)
                or path.suffix.lower() in {'.pem', '.key'}):
            raise ValueError('安装文件中存在本机数据或凭据目录：' + str(relative))
        if path.is_file():
            if relative.as_posix() == 'installer-files.json':
                # Do not hash a previous build's self-referential manifest.
                continue
            files.append(dict(path=relative.as_posix(), bytes=path.stat().st_size,
                              sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    return files


def pe_machine(path):
    with path.open('rb') as source:
        if source.read(2) != b'MZ':
            raise ValueError('构建结果不是 Windows EXE')
        source.seek(0x3c)
        offset, = struct.unpack('<I', source.read(4))
        source.seek(offset)
        if source.read(4) != b'PE\0\0':
            raise ValueError('Windows EXE 头部无效')
        return struct.unpack('<H', source.read(2))[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', type=Path, default=ROOT / '.runtime/windows-installer-stage')
    parser.add_argument('--output', type=Path, default=ROOT / 'dist/声线工坊-Windows安装.exe')
    parser.add_argument('--makensis', type=Path)
    parser.add_argument('--version', default='0.1.0')
    args = parser.parse_args()
    if not re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}', args.version):
        raise ValueError('安装版本号需要为 major.minor.patch')
    stage, output = args.stage.resolve(), args.output.resolve()
    if not stage.is_dir():
        raise ValueError('请先运行 scripts/stage-windows-installer.py')
    files = validate_stage(stage)
    tool = args.makensis or (Path(os.environ['MAKENSIS']) if os.environ.get('MAKENSIS') else None)
    if tool is None:
        local = ROOT / '.runtime/installer-toolchain/nsis-3.12/makensis'
        detected = shutil.which('makensis')
        tool = local if local.is_file() else Path(detected) if detected else None
    if tool is None or not tool.is_file():
        raise ValueError('未找到 NSIS makensis；请安装 NSIS 3.12，或用 --makensis 指定项目内编译器')
    env = os.environ.copy()
    if (tool.parent / 'Stubs').is_dir():
        env['NSISDIR'] = str(tool.parent)
    output.parent.mkdir(parents=True, exist_ok=True)
    manifest = stage / 'installer-files.json'
    manifest.write_text(json.dumps(dict(version=args.version, files=files), ensure_ascii=False, indent=2), encoding='utf-8')
    command = [str(tool), '-V2', '-DAPP_VERSION=' + args.version,
               '-DSTAGE_DIR=' + str(stage), '-DOUTPUT_FILE=' + str(output),
               str(ROOT / 'scripts/windows-installer.nsi')]
    subprocess.run(command, cwd=str(ROOT), env=env, check=True)
    machine = pe_machine(output)
    report = dict(file=output.name, bytes=output.stat().st_size,
                  sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                  pe_machine=hex(machine), staged_files=len(files) + 1,
                  version=args.version,
                  validation='NSIS compiled and PE header verified; Windows execution still requires a Windows PC')
    output.with_suffix('.sha256').write_text(report['sha256'] + '  ' + output.name + '\n', encoding='utf-8')
    output.with_suffix('.build.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print('Windows 安装包构建失败：' + str(error), file=sys.stderr)
        sys.exit(1)
