; Native Windows installer, generated on Windows or macOS using NSIS 3.12.
; Dependency setup is deliberately user-level; Windows separately confirms
; any vendor driver/runtime installers that need administrator privileges.
Unicode true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "WinVer.nsh"

!ifndef STAGE_DIR
  !error "STAGE_DIR must point to the prepared Windows application files"
!endif
!ifndef OUTPUT_FILE
  !error "OUTPUT_FILE must name the Windows installer EXE"
!endif
!ifndef APP_VERSION
  !define APP_VERSION "0.1.0"
!endif

Name "声线工坊"
OutFile "${OUTPUT_FILE}"
InstallDir "$LOCALAPPDATA\VoiceLab"
InstallDirRegKey HKCU "Software\VoiceLab" "InstallLocation"
RequestExecutionLevel user
SetCompressor /SOLID lzma
SetCompressorDictSize 32
SetDatablockOptimize on
ShowInstDetails show
ShowUninstDetails show
XPStyle on
BrandingText "声线工坊 · 本地 AI 变声"
VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "声线工坊"
VIAddVersionKey /LANG=2052 "FileDescription" "声线工坊 Windows 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${APP_VERSION}"
VIAddVersionKey /LANG=2052 "LegalCopyright" "VoiceLab contributors"

Var PowerShell

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "安装声线工坊"
!define MUI_WELCOMEPAGE_TEXT "安装程序将复制应用和声线素材，检查所需组件，并从官方来源补齐缺少的运行环境。首次配置需要联网，模型与显卡运行库下载可能较大。$\r$\n$\r$\n虚拟麦克风驱动的安装会由 Windows 另行请求管理员确认。"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_NOTCHECKED
!define MUI_FINISHPAGE_RUN_TEXT "现在打开声线工坊"
!define MUI_FINISHPAGE_RUN_FUNCTION LaunchVoiceLab
!define MUI_FINISHPAGE_TEXT "程序和运行环境已准备完成。$\r$\n$\r$\n通话时在声线工坊选择 CABLE Input，在 QQ 等通话软件中选择 CABLE Output。播放输出保持为耳机。"
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "卸载将移除程序、Python 环境及可重新下载的模型缓存。$\r$\n$\r$\n你的参考录音、声线和预设会保留在安装目录中的 .data 文件夹。已安装的系统虚拟声卡驱动不由本程序卸载。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Function .onInit
  SetShellVarContext current
  ${IfNot} ${AtLeastWin10}
    MessageBox MB_OK|MB_ICONSTOP "声线工坊需要 Windows 10 或 Windows 11。"
    Abort
  ${EndIf}
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "本安装包需要 64 位 Windows。"
    Abort
  ${EndIf}
  SetRegView 64
  StrCpy $PowerShell "$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe"
  IfFileExists "$PowerShell" found_powershell
    StrCpy $PowerShell "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe"
  found_powershell:
  IfFileExists "$PowerShell" +3
    MessageBox MB_OK|MB_ICONSTOP "未找到 Windows PowerShell，无法配置运行环境。"
    Abort
FunctionEnd

Section "声线工坊" SEC_MAIN
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "${STAGE_DIR}/*"
  WriteRegStr HKCU "Software\VoiceLab" "InstallLocation" "$INSTDIR"
  WriteUninstaller "$INSTDIR\卸载声线工坊.exe"

  CreateDirectory "$SMPROGRAMS\声线工坊"
  CreateShortCut "$DESKTOP\声线工坊.lnk" "$INSTDIR\启动声线工坊-Windows.bat" "" "" 0 SW_SHOWMINIMIZED
  CreateShortCut "$SMPROGRAMS\声线工坊\声线工坊.lnk" "$INSTDIR\启动声线工坊-Windows.bat" "" "" 0 SW_SHOWMINIMIZED
  CreateShortCut "$SMPROGRAMS\声线工坊\卸载声线工坊.lnk" "$INSTDIR\卸载声线工坊.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "DisplayName" "声线工坊"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "Publisher" "VoiceLab contributors"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "UninstallString" '$\"$INSTDIR\卸载声线工坊.exe$\"'
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab" "NoRepair" 1

  DetailPrint "正在检查并配置运行环境，请保持联网。"
  DetailPrint "如出现虚拟声卡或系统运行库安装窗口，请按 Windows 提示完成。"
  nsExec::ExecToLog /TIMEOUT=1800000 '$\"$PowerShell$\" -NoLogo -NoProfile -ExecutionPolicy Bypass -File $\"$INSTDIR\scripts\setup-windows.ps1$\"'
  Pop $0
  ${If} $0 == 3010
    SetRebootFlag true
  ${ElseIf} $0 != 0
    DetailPrint "运行环境配置未完成，返回码：$0"
    SetErrorLevel 1
    MessageBox MB_OK|MB_ICONEXCLAMATION "程序文件已保存，但运行环境尚未配置成功。$\r$\n$\r$\n请保留上方日志，检查网络后重新运行安装包，或双击桌面的声线工坊继续配置。不会删除你的个人声线和预设。"
    Abort
  ${EndIf}
SectionEnd

Function LaunchVoiceLab
  ExecShell "open" "$INSTDIR\启动声线工坊-Windows.bat" "" SW_SHOWMINIMIZED
FunctionEnd

Section "Uninstall"
  SetShellVarContext current
  SetRegView 64
  Delete "$DESKTOP\声线工坊.lnk"
  RMDir /r "$SMPROGRAMS\声线工坊"
  RMDir /r "$INSTDIR\backend"
  RMDir /r "$INSTDIR\desktop"
  RMDir /r "$INSTDIR\docs"
  RMDir /r "$INSTDIR\scripts"
  RMDir /r "$INSTDIR\bootstrap"
  RMDir /r "$INSTDIR\声线素材"
  RMDir /r "$INSTDIR\.venv"
  RMDir /r "$INSTDIR\.runtime"
  Delete "$INSTDIR\启动声线工坊-Windows.bat"
  Delete "$INSTDIR\修复运行环境-Windows.bat"
  Delete "$INSTDIR\README.md"
  Delete "$INSTDIR\Windows测试说明.md"
  Delete "$INSTDIR\Windows安装说明.md"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\THIRD_PARTY_NOTICES.md"
  Delete "$INSTDIR\.gitignore"
  Delete "$INSTDIR\requirements-engine.txt"
  Delete "$INSTDIR\installer-files.json"
  Delete "$INSTDIR\payload-manifest.json"
  Delete "$INSTDIR\卸载声线工坊.exe"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\VoiceLab"
  DeleteRegKey HKCU "Software\VoiceLab"
  ; Non-recursive removal intentionally leaves .data and unknown user files.
  RMDir "$INSTDIR"
  IfFileExists "$INSTDIR\.data\*.*" 0 +2
    DetailPrint "个人资料已保留：$INSTDIR\.data"
SectionEnd
