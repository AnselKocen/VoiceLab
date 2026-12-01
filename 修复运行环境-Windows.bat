@echo off
chcp 65001 >nul
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "scripts\setup-windows.ps1" -Repair
if "%ERRORLEVEL%"=="3010" goto reboot
if not "%ERRORLEVEL%"=="0" goto failed
echo 修复完成。如安装了虚拟麦克风，请按提示重启 Windows。
pause
exit /b 0
:reboot
echo 修复已完成，需要重启 Windows 使系统组件生效。
pause
exit /b 0
:failed
echo 修复未完成，请查看上方错误和 .runtime\logs\windows-setup.log。
pause
exit /b 1
