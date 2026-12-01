#!/usr/bin/env python3
"""Check/repair isolated dependencies; --check is read-only (0=ready, 2=repair)."""
import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
REVISION = '51383efd921027683c89e5348211d93ff12ac2a8'
UV_VERSION = '0.9.13'
WINDOWS_RUNTIME_SCHEMA = 2
SOURCE_FILES = ('real-time-gui.py', 'hf_utils.py', 'modules/flow_matching.py', 'configs/hifigan.yml')
TORCH_PACKAGES = frozenset(('torch', 'torchaudio', 'torchvision'))


def log(message):
    print(message, flush=True)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def python_path(root=ROOT, target_platform=None):
    return Path(root) / '.venv' / ('Scripts/python.exe' if (target_platform or sys.platform) == 'win32' else 'bin/python')


def runtime_environment(root=ROOT):
    runtime = Path(root) / '.runtime'
    env = os.environ.copy()
    env.update(UV_CACHE_DIR=str(runtime / 'uv-cache'), UV_PYTHON_INSTALL_DIR=str(runtime / 'python'),
               PYTHONPYCACHEPREFIX=str(runtime / 'pycache'), PIP_DISABLE_PIP_VERSION_CHECK='1',
               PYTHONUNBUFFERED='1', PYTHONUTF8='1', PYTHONIOENCODING='utf-8',
               UV_NATIVE_TLS='true', HF_HOME=str(runtime / 'huggingface'),
               PYTORCH_ENABLE_MPS_FALLBACK='1')
    return env


def run(args, env, root=ROOT):
    subprocess.run([str(a) for a in args], cwd=str(root), env=env, check=True)


def filtered_windows_requirements(text):
    """Let the selected matched Torch trio override only its own versions."""
    kept = []
    for line in text.splitlines():
        match = re.match(r'([A-Za-z0-9_.-]+)', line.strip())
        if match and match.group(1).lower().replace('_', '-') in TORCH_PACKAGES:
            continue
        kept.append(line)
    return '\n'.join(kept).rstrip() + '\n'


def select_windows_torch(gpus):
    modern = any(float(gpu.get('compute_capability') or 0) >= 10 or
                 re.search(r'\bRTX\s*50[5-9]0\b|Blackwell|\b(?:GB\d+|B100|B200|B300)\b', gpu.get('name', ''), re.I)
                 for gpu in gpus)
    if modern:
        return dict(index='cu128', torch='2.7.1', torchaudio='2.7.1', torchvision='0.22.1', cuda='12.8')
    return dict(index='cu124' if gpus else 'cpu', torch='2.6.0', torchaudio='2.6.0', torchvision='0.21.0',
                cuda='12.4' if gpus else None)


def detect_nvidia(target_platform=None):
    """Return detected GPUs; do not disguise a broken NVIDIA driver as CPU mode."""
    target_platform = target_platform or sys.platform
    executable = shutil.which('nvidia-smi')
    if executable is None and target_platform == 'win32':
        candidate = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/nvidia-smi.exe'
        if candidate.is_file():
            executable = str(candidate)
    if executable is None:
        if target_platform == 'win32':
            query = subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                                    '[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false); '
                                    '(Get-CimInstance Win32_VideoController).Name | ConvertTo-Json -Compress'],
                                   capture_output=True, text=True, timeout=30)
            if query.returncode == 0 and 'NVIDIA' in query.stdout.upper():
                raise RuntimeError('检测到 NVIDIA 显卡但驱动尚未就绪，请先安装该显卡的官方驱动后重试。')
        return []
    result = subprocess.run([executable, '--query-gpu=name,compute_cap', '--format=csv,noheader,nounits'],
                            capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        result = subprocess.run([executable, '--query-gpu=name', '--format=csv,noheader,nounits'],
                                capture_output=True, text=True, timeout=30)
        if result.returncode != 0:
            raise RuntimeError('NVIDIA 驱动无法正常访问显卡，请更新或修复官方驱动后重试。')
    gpus = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.rsplit(',', 1)
        capability = None
        if len(parts) == 2:
            try:
                capability = float(parts[1].strip())
            except ValueError:
                pass
        gpus.append(dict(name=parts[0].strip(), compute_capability=capability))
    return gpus


def expected_marker(root, target_platform, plan=None):
    root = Path(root)
    result = dict(seed_vc_revision=REVISION, python='3.10',
                  requirements_sha256=digest(root / 'requirements-engine.txt'))
    if target_platform == 'win32':
        result.update(runtime_schema=WINDOWS_RUNTIME_SCHEMA, torch_plan=plan,
                      desktop_requirements_sha256=digest(root / 'desktop/requirements.txt'))
    return result


def structural_problems(root, target_platform, plan):
    """Keep older healthy Mac ready files compatible with the new checker."""
    root = Path(root)
    problems = []
    if not python_path(root, target_platform).is_file():
        problems.append('项目独立 Python 尚未安装')
    try:
        marker = json.loads((root / '.runtime/ready.json').read_text(encoding='utf-8'))
        for field, expected in expected_marker(root, target_platform, plan).items():
            if marker.get(field) != expected:
                problems.append('运行环境标记需要更新：' + field)
    except (OSError, ValueError, AttributeError):
        problems.append('运行环境尚未完成安装')
    upstream = root / '.runtime/seed-vc'
    revision = root / '.runtime/seed-vc-revision'
    if not revision.is_file() or revision.read_text(encoding='utf-8').strip() != REVISION:
        problems.append('Seed-VC 源码版本缺失或不匹配')
    if not all((upstream / name).is_file() for name in SOURCE_FILES):
        problems.append('Seed-VC 源码文件不完整')
    try:
        assets = root / 'backend/assets'
        manifest = json.loads((assets / 'silero-vad-source.json').read_text(encoding='utf-8'))
        filename = manifest['model_file']
        if Path(filename).name != filename or '/' in filename or '\\' in filename:
            raise ValueError('Invalid VAD model path')
        if digest(assets / filename) != manifest['sha256']:
            raise ValueError('VAD model checksum mismatch')
        if not (assets / 'LICENSE-silero-vad.txt').is_file():
            raise ValueError('VAD license missing')
    except (OSError, ValueError, KeyError, TypeError):
        problems.append('内置人声检测模型缺失或校验失败，请重新安装应用文件')
    return problems


PROBE = r'''
import importlib, json, sys
from importlib.metadata import version
required = ['torch', 'torchaudio', 'torchvision', 'numpy', 'scipy', 'librosa', 'huggingface_hub',
            'transformers', 'accelerate', 'munch', 'einops', 'dac', 'soundfile', 'sounddevice',
            'yaml', 'dotenv', 'hydra']
if sys.argv[1] == 'win32':
    required += ['PySide6.QtWidgets', 'PySide6.QtMultimedia']
for module in required:
    importlib.import_module(module)
import torch
plan = json.loads(sys.argv[2])
expected = json.loads(sys.argv[4])
for package, required_version in expected.items():
    actual = version(package).split('+', 1)[0]
    if actual != required_version:
        raise RuntimeError(package + ' version mismatch: ' + actual)
if sys.version_info[:2] != (3, 10):
    raise RuntimeError('Project runtime requires Python 3.10')
backend = 'CPU'
if plan and plan['index'] != 'cpu':
    if not torch.cuda.is_available():
        raise RuntimeError('CUDA runtime is unavailable. Update the NVIDIA driver; CPU fallback was not selected.')
    if not str(torch.version.cuda).startswith(plan['cuda']):
        raise RuntimeError('Installed Torch CUDA build does not match the selected GPU runtime.')
    x = torch.ones((8, 8), device='cuda')
    y = (x + 1) @ x
    torch.cuda.synchronize()
    if not bool(torch.isfinite(y).all().item()):
        raise RuntimeError('CUDA kernel validation produced invalid output')
    backend = 'CUDA: ' + torch.cuda.get_device_name(0)
elif sys.argv[1] == 'darwin' and torch.backends.mps.is_available():
    backend = 'Apple Metal'
model = torch.jit.load(sys.argv[3], map_location='cpu').eval()
model.reset_states()
with torch.inference_mode():
    probability = model(torch.zeros(512), 16000).item()
if not 0 <= probability <= 1:
    raise RuntimeError('Speech detector validation failed')
print(json.dumps({'python': '3.10', 'torch': version('torch'), 'backend': backend}))
'''


def probe_runtime(root, target_platform, plan):
    env = runtime_environment(root)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    requirements = (Path(root) / 'requirements-engine.txt').read_text(encoding='utf-8')
    if target_platform == 'win32':
        requirements += '\n' + (Path(root) / 'desktop/requirements.txt').read_text(encoding='utf-8')
    pins = dict(re.findall(r'^([A-Za-z0-9_.-]+)==([^\s#]+)', requirements, re.M))
    if plan:
        pins.update({package: plan[package] for package in TORCH_PACKAGES})
    result = subprocess.run([str(python_path(root, target_platform)), '-B', '-c', PROBE, target_platform,
                             json.dumps(plan), str(Path(root) / 'backend/assets/silero_vad.jit'), json.dumps(pins)],
                            cwd=str(root), env=env, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=180)
    if result.returncode:
        lines = (result.stderr or result.stdout).strip().splitlines()
        last = lines[-1] if lines else '未知导入错误'
        if plan and plan['index'] != 'cpu':
            raise RuntimeError('CUDA 或依赖验证未通过，请检查 NVIDIA 驱动和显卡兼容性：' + last)
        raise RuntimeError('依赖导入或模型校验未通过：' + last)
    return json.loads(result.stdout.strip().splitlines()[-1])


def inspect_runtime(root=ROOT, target_platform=None, probe=probe_runtime, gpu_detector=detect_nvidia):
    target_platform = target_platform or sys.platform
    plan = None
    try:
        if target_platform not in {'darwin', 'win32'}:
            raise RuntimeError('此运行环境支持 Apple Silicon macOS 和 Windows x64。')
        if target_platform == 'win32':
            plan = select_windows_torch(gpu_detector(target_platform))
        problems = structural_problems(root, target_platform, plan)
        if problems:
            return dict(ready=False, reasons=problems, torch_plan=plan)
        return dict(ready=True, reasons=[], torch_plan=plan, **probe(root, target_platform, plan))
    except Exception as exc:
        return dict(ready=False, reasons=[str(exc)], torch_plan=plan)


def extract_source(data, upstream):
    upstream = Path(upstream).resolve()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        entries = []
        for member in archive.getmembers():
            if not member.isfile():
                continue
            path = PurePosixPath(member.name)
            parts = path.parts
            if (path.is_absolute() or len(parts) < 2 or '\\' in member.name or
                    ':' in member.name or '..' in parts or parts[0] != 'seed-vc-' + REVISION):
                raise RuntimeError('模型源码归档路径无效。')
            entries.append((member, upstream.joinpath(*parts[1:])))
        present = {str(target.relative_to(upstream)).replace(os.sep, '/') for _, target in entries}
        if not set(SOURCE_FILES).issubset(present):
            raise RuntimeError('模型源码归档不完整。')
        for member, target in entries:
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(member) as source, target.open('wb') as output:
                shutil.copyfileobj(source, output)


def ensure_source(root, env):
    root = Path(root)
    runtime = root / '.runtime'
    upstream = runtime / 'seed-vc'
    revision_file = runtime / 'seed-vc-revision'
    if (revision_file.is_file() and revision_file.read_text().strip() == REVISION and
            all((upstream / name).is_file() for name in SOURCE_FILES)):
        return
    archive = root / 'bootstrap/seed-vc-source.tar.gz'
    if archive.is_file():
        checksum = root / 'bootstrap/seed-vc-source.sha256'
        values = checksum.read_text().split() if checksum.is_file() else []
        if not values or digest(archive) != values[0].lower():
            raise RuntimeError('内置 Seed-VC 源码校验失败，请重新下载安装包。')
        extract_source(archive.read_bytes(), upstream)
    else:
        cached = runtime / 'downloads' / ('seed-vc-' + REVISION + '.tar.gz')
        data = None
        if cached.is_file():
            try:
                data = cached.read_bytes()
                extract_source(data, upstream)
            except (OSError, tarfile.TarError, RuntimeError):
                cached.unlink(missing_ok=True)
                data = None
        if data is None:
            request = urllib.request.Request('https://codeload.github.com/Plachtaa/seed-vc/tar.gz/' + REVISION,
                                             headers={'User-Agent': 'VoiceLab-local-installer'})
            for attempt in range(3):
                try:
                    with urllib.request.urlopen(request, timeout=180) as response:
                        data = response.read(100 * 1024 * 1024 + 1)
                    if len(data) > 100 * 1024 * 1024:
                        raise RuntimeError('模型源码下载体积异常。')
                    extract_source(data, upstream)
                    cached.parent.mkdir(parents=True, exist_ok=True)
                    temp = cached.with_suffix('.download')
                    temp.write_bytes(data)
                    temp.replace(cached)
                    break
                except Exception:
                    if attempt == 2:
                        raise
                    log('源码下载中断，正在重试…')
                    time.sleep(attempt + 1)
    revision_file.write_text(REVISION, encoding='utf-8')


def copy_optional_model_caches(root):
    root = Path(root)
    for source, target in ((root / 'bootstrap/seed-vc-checkpoints', root / '.runtime/seed-vc/checkpoints'),
                           (root / 'bootstrap/huggingface', root / '.runtime/huggingface')):
        if not source.is_dir():
            continue
        for item in source.rglob('*'):
            if item.is_file():
                destination = target / item.relative_to(source)
                if not destination.is_file():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(item, destination)


def ensure_python(root, env):
    root = Path(root)
    runtime = root / '.runtime'
    default_uv = runtime / ('windows-bootstrap/uv.exe' if sys.platform == 'win32' else 'bootstrap/bin/uv')
    uv = Path(os.environ['VOICELAB_UV']) if os.environ.get('VOICELAB_UV') else default_uv
    if not uv.is_file():
        run([sys.executable, '-m', 'pip', 'install', '--target', runtime / 'bootstrap',
             '--no-user', '--no-deps', 'uv==' + UV_VERSION], env, root)
        alternatives = (runtime / 'bootstrap/bin/uv.exe', runtime / 'bootstrap/Scripts/uv.exe')
        uv = next((candidate for candidate in alternatives if candidate.is_file()), uv)
        if not uv.is_file():
            raise RuntimeError('项目独立环境管理器缺失，请重新运行安装器。')
    python = python_path(root)
    if python.is_file():
        check = subprocess.run([str(python), '-I', '-c', 'import sys; raise SystemExit(sys.version_info[:2] != (3,10))'],
                               capture_output=True, timeout=30)
        if check.returncode == 0:
            return uv, python
        raise RuntimeError('项目 Python 环境损坏或版本不匹配，请移走 .venv 后重新安装；用户声线位于 .data，不会丢失。')
    bundled = os.environ.get('VOICELAB_BUNDLED_PYTHON')
    if not bundled and (root / 'bootstrap/python/python.exe').is_file():
        bundled = str(root / 'bootstrap/python/python.exe')
    if bundled:
        interpreter = Path(bundled)
        if not interpreter.is_file():
            raise RuntimeError('内置 Python 路径不存在，请重新下载安装包。')
        run([uv, 'venv', '--python', interpreter, root / '.venv'], env, root)
    else:
        flags = ['--no-bin', '--no-registry'] if sys.platform == 'win32' else []
        run([uv, 'python', 'install', *flags, '3.10'], env, root)
        run([uv, 'venv', '--python', '3.10', root / '.venv'], env, root)
    return uv, python


def install(root=ROOT):
    root = Path(root)
    if sys.platform not in {'darwin', 'win32'}:
        raise RuntimeError('此安装器支持 Apple Silicon macOS 和 Windows 10/11 x64。')
    if sys.platform == 'darwin' and platform.machine() != 'arm64':
        raise RuntimeError('Mac 版本需要 Apple Silicon。')
    if sys.platform == 'win32' and platform.machine().upper() not in {'AMD64', 'X86_64'}:
        raise RuntimeError('Windows 版本需要 x64，不支持 ARM64 或 32 位系统。')
    report = inspect_runtime(root)
    if report['ready']:
        log('运行环境已经完整，无需重复下载。')
        return
    runtime = root / '.runtime'
    runtime.mkdir(exist_ok=True)
    ready = runtime / 'ready.json'
    ready.unlink(missing_ok=True)
    env = runtime_environment(root)
    log('1/5 · 检查项目独立 Python…')
    uv, python = ensure_python(root, env)
    log('2/5 · 准备固定版本 Seed-VC 源码…')
    ensure_source(root, env)
    copy_optional_model_caches(root)
    log('3/5 · 检查并补齐神经网络和音频依赖（首次下载较大）…')
    plan = None
    if sys.platform == 'win32':
        plan = select_windows_torch(detect_nvidia())
        log('Windows 推理环境：' + ('NVIDIA CUDA ' + plan['cuda'] if plan['cuda'] else 'CPU（实时速度取决于处理器）'))
        run([uv, 'pip', 'install', '--python', python] +
            # Explicit local build tags also repair a CPU-to-CUDA switch;
            # plain ==2.6.0 would regard +cpu as already satisfying +cu124.
            [package + '==' + plan[package] + '+' + plan['index'] for package in ('torch', 'torchaudio', 'torchvision')] +
            ['--index-url', 'https://download.pytorch.org/whl/' + plan['index']], env, root)
        requirements = runtime / 'requirements-windows-audio.txt'
        requirements.write_text(filtered_windows_requirements((root / 'requirements-engine.txt').read_text()), encoding='utf-8')
        constraints = runtime / 'requirements-windows-torch.txt'
        constraints.write_text('\n'.join(package + '==' + plan[package] for package in ('torch', 'torchaudio', 'torchvision')) + '\n')
        run([uv, 'pip', 'install', '--python', python, '-r', requirements, '-r', root / 'desktop/requirements.txt',
             '--constraint', constraints], env, root)
    else:
        run([uv, 'pip', 'install', '--python', python, '-r', root / 'requirements-engine.txt'], env, root)
    log('4/5 · 校验依赖、人声检测与实际推理设备…')
    details = probe_runtime(root, sys.platform, plan)
    log('校验通过：' + details['backend'])
    log('5/5 · 保存安装状态…')
    metadata = expected_marker(root, sys.platform, plan)
    metadata['verified_backend'] = details['backend']
    temp = ready.with_suffix('.tmp')
    temp.write_text(json.dumps(metadata, ensure_ascii=False), encoding='utf-8')
    temp.replace(ready)
    log('安装完成。大型声线模型首次加载时会自动下载，已缓存文件不会重复下载。')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='只读检查，0=就绪，2=需要安装或修复')
    args = parser.parse_args(argv)
    if args.check:
        report = inspect_runtime()
        print(json.dumps(report, ensure_ascii=False), flush=True)
        return 0 if report['ready'] else 2
    install()
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:
        log('安装失败：' + str(exc))
        sys.exit(1)
