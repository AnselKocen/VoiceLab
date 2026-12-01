@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "VOICELAB_ROOT=%CD%"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\setup-windows.ps1" -CheckOnly
if "%ERRORLEVEL%"=="0" goto launch
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\setup-windows.ps1"
if "%ERRORLEVEL%"=="3010" goto reboot
if not "%ERRORLEVEL%"=="0" goto failed
goto launch
:reboot
echo 运行环境已准备好。虚拟麦克风需要按提示重启 Windows 后生效，可先使用耳机试听。
:launch
if not exist ".venv\Scripts\python.exe" (
  echo Python 环境缺失，请运行 scripts\setup-windows.ps1
  goto failed
)
set "PYTHONUTF8=1"
".venv\Scripts\python.exe" "desktop\windows_app.py"
if errorlevel 1 goto failed
exit /b 0
:failed
echo 启动失败。请查看上面的错误信息。
pause
exit /b 1
