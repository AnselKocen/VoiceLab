param([switch]$CheckOnly, [switch]$Repair, [switch]$SkipDriver)
# A 32-bit launcher must not inspect redirected registry/device views.
if ([Environment]::Is64BitOperatingSystem -and -not [Environment]::Is64BitProcess) {
    $NativePowerShell = Join-Path $env:WINDIR 'Sysnative\WindowsPowerShell\v1.0\powershell.exe'
    if (-not (Test-Path -LiteralPath $NativePowerShell)) { throw '无法启动 64 位 Windows PowerShell。' }
    $NativeArguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $PSCommandPath)
    if ($CheckOnly) { $NativeArguments += '-CheckOnly' }
    if ($Repair) { $NativeArguments += '-Repair' }
    if ($SkipDriver) { $NativeArguments += '-SkipDriver' }
    & $NativePowerShell @NativeArguments
    exit $LASTEXITCODE
}
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object Text.UTF8Encoding($false)
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root
. (Join-Path $PSScriptRoot 'windows-prerequisites.ps1')
$Runtime = Join-Path $Root '.runtime'
$Python = Join-Path $Root '.venv\Scripts\python.exe'
$InstallerScript = Join-Path $PSScriptRoot 'install_runtime.py'
$Mutex = $null
$Transcript = $false
try {
    if (-not [Environment]::Is64BitOperatingSystem) { throw '需要 Windows 10/11 64 位系统。' }
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64' -or $env:PROCESSOR_ARCHITEW6432 -eq 'ARM64') { throw '当前安装包适用于 x64 电脑，暂不支持 ARM Windows。' }
    if ($CheckOnly) {
        if (-not (Test-VoiceLabVCRuntime) -or -not (Test-Path -LiteralPath $Python)) { exit 2 }
        if (-not (Test-VoiceLabCable) -and -not (Test-Path -LiteralPath (Join-Path $Runtime 'virtual-microphone-pending.json'))) { exit 2 }
        & $Python $InstallerScript --check
        exit $LASTEXITCODE
    }
    $RootHash = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($Root.ToLowerInvariant()))).Replace('-', '').Substring(0, 16)
    $Mutex = New-Object Threading.Mutex($false, "Local\VoiceLabSetup-$RootHash")
    if (-not $Mutex.WaitOne(0)) { $Mutex.Dispose(); $Mutex = $null; throw '另一个安装或修复任务正在运行，请等待它完成。' }
    $Bootstrap = Join-Path $Runtime 'windows-bootstrap'
    $LogDirectory = Join-Path $Runtime 'logs'
    New-Item -ItemType Directory -Path $Bootstrap -Force | Out-Null
    New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
    try { Start-Transcript -LiteralPath (Join-Path $LogDirectory 'windows-setup.log') -Append | Out-Null; $Transcript = $true } catch { Write-Host '无法创建安装日志，继续在窗口中显示进度。' }
    Write-Host '声线工坊：正在检查和补齐运行环境。已有组件和下载缓存会被复用。'
    $Prerequisites = Install-VoiceLabPrerequisites -Root $Root -Repair:$Repair -SkipDriver:$SkipDriver
    $UvArchive = Get-VoiceLabAsset $Root 'uv_windows'
    $UvTemporary = Join-Path $Bootstrap 'uv-extract'
    Expand-VoiceLabZip $UvArchive $UvTemporary
    $UvSource = @(Get-ChildItem -LiteralPath $UvTemporary -Filter 'uv.exe' -Recurse)[0]
    if (-not $UvSource) { throw '环境管理器安装文件不完整。' }
    $Uv = Join-Path $Bootstrap 'uv.exe'
    Copy-Item -LiteralPath $UvSource.FullName -Destination $Uv -Force
    $env:UV_CACHE_DIR = Join-Path $Runtime 'uv-cache'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Runtime 'python'
    $env:UV_NATIVE_TLS = 'true'
    $env:PYTHONPYCACHEPREFIX = Join-Path $Runtime 'pycache'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $env:VOICELAB_UV = $Uv
    $BundledPython = Join-Path $Root 'bootstrap\python\python.exe'
    $CachedPython = Join-Path $Bootstrap 'python\python.exe'
    if (Test-Path -LiteralPath $BundledPython) { $env:VOICELAB_BUNDLED_PYTHON = $BundledPython }
    elseif (Test-Path -LiteralPath $CachedPython) { $env:VOICELAB_BUNDLED_PYTHON = $CachedPython }
    elseif (-not (Test-Path -LiteralPath $Python)) {
        try {
            Write-Host '准备安装包内置的 Python 运行时。'
            $PythonArchive = Get-VoiceLabAsset $Root 'python_windows'
            if (-not (Get-Command tar.exe -ErrorAction SilentlyContinue)) { throw '系统缺少 tar.exe。' }
            $PythonTemporary = Join-Path $Bootstrap 'python-extract'
            if (Test-Path -LiteralPath $PythonTemporary) { Remove-Item -LiteralPath $PythonTemporary -Recurse -Force }
            New-Item -ItemType Directory -Path $PythonTemporary | Out-Null
            $Entries = & tar.exe -tf $PythonArchive
            if ($LASTEXITCODE -ne 0) { throw '无法读取 Python 运行时压缩包。' }
            foreach ($Entry in $Entries) {
                $Normalized = ([string]$Entry).Replace('\', '/')
                if ($Normalized.StartsWith('/') -or $Normalized -match '(^|/)\.\.(/|$)' -or $Normalized -match '^[A-Za-z]:') { throw 'Python 压缩包包含不安全路径。' }
            }
            & tar.exe -xf $PythonArchive -C $PythonTemporary
            if ($LASTEXITCODE -ne 0) { throw 'Python 运行时解压失败。' }
            $ExtractedPython = Join-Path $PythonTemporary 'python'
            if (-not (Test-Path -LiteralPath (Join-Path $ExtractedPython 'python.exe'))) { throw 'Python 运行时文件不完整。' }
            $PythonDestination = Join-Path $Bootstrap 'python'
            if (Test-Path -LiteralPath $PythonDestination) { Remove-Item -LiteralPath $PythonDestination -Recurse -Force }
            Move-Item -LiteralPath $ExtractedPython -Destination $PythonDestination
            $env:VOICELAB_BUNDLED_PYTHON = $CachedPython
        } catch {
            Write-Host "内置 Python 准备未完成：$($_.Exception.Message)；改用官方环境管理器自动补齐。"
        }
    }
    if (-not (Test-Path -LiteralPath $Python)) {
        if ($env:VOICELAB_BUNDLED_PYTHON) { & $Uv venv --python $env:VOICELAB_BUNDLED_PYTHON (Join-Path $Root '.venv') }
        else {
            & $Uv python install --no-bin --no-registry 3.10
            if ($LASTEXITCODE -ne 0) { throw 'Python 自动下载失败，请联网后重新运行安装器。' }
            & $Uv venv --managed-python --python 3.10 (Join-Path $Root '.venv')
        }
        if ($LASTEXITCODE -ne 0) { throw '独立 Python 环境创建失败。' }
    }
    & $Python $InstallerScript --check
    $Healthy = $LASTEXITCODE -eq 0
    if (-not $Healthy -or $Repair) {
        Write-Host '正在安装缺少的模型与界面依赖，首次下载较大，请保持网络连接。'
        & $Python $InstallerScript
        if ($LASTEXITCODE -ne 0) { throw '模型运行环境安装未完成；请保留报错并重新运行安装器，可复用已下载缓存。' }
    } else { Write-Host '模型和界面依赖已通过校验，无需重新下载。' }
    & $Python $InstallerScript --check
    if ($LASTEXITCODE -ne 0) { throw '最终运行环境检查未通过，尚未完成安装。' }
    if ($Prerequisites.reboot_required -or $Prerequisites.driver_pending) {
        Write-Host '程序依赖已就绪。虚拟麦克风可能仍需完成管理员确认或重启；耳机试听可先使用。'
    } else { Write-Host '安装完成，运行环境和虚拟麦克风均已就绪。' }
    if ($Prerequisites.reboot_required) { exit 3010 }
    exit 0
} catch {
    Write-Host "安装未完成：$($_.Exception.Message)"
    Write-Host '日志位置：.runtime\logs\windows-setup.log'
    exit 1
} finally {
    if ($Transcript) { try { Stop-Transcript | Out-Null } catch {} }
    if ($Mutex) { $Mutex.ReleaseMutex(); $Mutex.Dispose() }
}
