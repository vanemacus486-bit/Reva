Unicode true
RequestExecutionLevel user
ManifestDPIAware true
ManifestSupportedOS all
SetCompressor /SOLID lzma
SetCompressorDictSize 32
CRCCheck force
Name "Reva"
OutFile "${OUTPUT}"
BrandingText "Reva   ·   Windows x64"
InstallDir "$LOCALAPPDATA\Programs\Reva"
ShowInstDetails nevershow
ShowUninstDetails nevershow
VIProductVersion "1.0.0.1"
VIAddVersionKey "ProductName" "Reva"
VIAddVersionKey "FileDescription" "Reva Windows 安装程序"
VIAddVersionKey "FileVersion" "1.0.0.1"
VIAddVersionKey "LegalCopyright" "Reva contributors"
!include MUI2.nsh
!include FileFunc.nsh
!include x64.nsh
!include WinVer.nsh
!include nsDialogs.nsh
!define ARP "Software\Microsoft\Windows\CurrentVersion\Uninstall\Reva.Desktop"
!define WV "SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
!define MUI_ICON "${SOURCE}\assets\Reva.ico"
!define MUI_UNICON "${SOURCE}\assets\Reva.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN "$INSTDIR\Reva.exe"
!define MUI_FINISHPAGE_RUN_TEXT "打开 Reva"
!define MUI_FINISHPAGE_TITLE "Reva 已安装"
!define MUI_FINISHPAGE_TEXT "打开 Reva 后，用抖音扫码登录，就可以同步自己的喜欢和收藏了。"
Page custom Options Remember
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!define MUI_UNCONFIRMPAGE_TEXT_TOP "卸载将移除 Reva 程序和内置运行环境。账号、登录信息、喜欢、收藏和个人设置会保留在下方目录。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"
Var Portable
Var DesktopChoice
Var CheckBox
Var Guard
Var StartLink
Var DesktopLink

!macro fail message code
  SetErrorLevel ${code}
  MessageBox MB_ICONSTOP|MB_OK "${message}" /SD IDOK
  Abort
!macroend
!macro missing component url
  MessageBox MB_YESNO|MB_ICONINFORMATION "请先安装 ${component}，再重新打开安装程序。$\r$\n$\r$\n现在打开微软官方下载页吗？" /SD IDNO IDNO +2
  ExecShell "open" "${url}"
  SetErrorLevel 10
  Abort
!macroend
!macro guardProcess
  System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\RevaDesktopInstall") p .r0 ?e'
  Pop $1
  StrCpy $Guard $0
  ${If} $1 == 183
  ${OrIf} $Guard == 0
    !insertmacro fail "另一个安装或卸载程序正在运行。请等它完成后再试。" 11
  ${EndIf}
!macroend
!macro checkRunning
  ${If} ${FileExists} "$INSTDIR\Reva.exe"
    ClearErrors
    FileOpen $0 "$INSTDIR\Reva.exe" a
    ${If} ${Errors}
      !insertmacro fail "请先关闭 Reva，再重试。如果已经退出，请检查安装目录的写入权限。" 12
    ${EndIf}
    FileClose $0
  ${EndIf}
!macroend

Function .onInit
  !insertmacro guardProcess
  SetShellVarContext current
  StrCpy $Portable 0
  StrCpy $DesktopChoice ${BST_CHECKED}
  ; Never let /D select an existing development or ZIP directory.
  StrCpy $INSTDIR "$LOCALAPPDATA\Programs\Reva"
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/PORTABLE" $1
  ${IfNot} ${Errors}
    StrCpy $Portable 1
    StrCpy $INSTDIR "$EXEDIR\Reva"
    StrCpy $DesktopChoice ${BST_UNCHECKED}
  ${EndIf}
  ${IfNot} ${AtLeastWin10}
    !insertmacro fail "Reva 需要 Windows 10 或 11 的 x64 版本。" 10
  ${EndIf}
  ${IfNot} ${IsNativeAMD64}
    !insertmacro fail "此安装包仅支持 Intel 或 AMD 的 64 位 Windows。" 10
  ${EndIf}
  SetRegView 64
  ReadRegDWORD $0 HKLM "SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full" "Release"
  ${If} $0 < 461808
    !insertmacro missing ".NET Framework 4.8" "https://dotnet.microsoft.com/download/dotnet-framework/net48"
  ${EndIf}
  StrCpy $1 0
  !macro checkWV view hive
    SetRegView ${view}
    ReadRegStr $0 ${hive} "${WV}" "pv"
    ${If} $0 != ""
    ${AndIf} $0 != "0.0.0.0"
      StrCpy $1 1
    ${EndIf}
  !macroend
  !insertmacro checkWV 32 HKLM
  !insertmacro checkWV 32 HKCU
  !insertmacro checkWV 64 HKLM
  !insertmacro checkWV 64 HKCU
  ${If} $1 == 0
    !insertmacro missing "Microsoft Edge WebView2 运行时" "https://developer.microsoft.com/microsoft-edge/webview2/"
  ${EndIf}
  ${IfNot} ${FileExists} "$PROGRAMFILES32\Microsoft\Edge\Application\msedge.exe"
  ${AndIfNot} ${FileExists} "$PROGRAMFILES64\Microsoft\Edge\Application\msedge.exe"
  ${AndIfNot} ${FileExists} "$LOCALAPPDATA\Microsoft\Edge\Application\msedge.exe"
    !insertmacro missing "Microsoft Edge 浏览器" "https://www.microsoft.com/edge/download"
  ${EndIf}
FunctionEnd

Function Options
  !insertmacro MUI_HEADER_TEXT "安装 Reva" "Windows 10 / 11   ·   64 位"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 3u 100% 24u "已包含 Python 和所需组件，可离线安装。无需管理员权限。"
  Pop $0
  ${NSD_CreateLabel} 0 32u 100% 12u "安装位置    ·    约 ${SIZE_MB} MB"
  Pop $0
  ${NSD_CreateLabel} 0 48u 100% 27u "$INSTDIR"
  Pop $0
  ${If} $Portable == 0
    ${NSD_CreateCheckbox} 0 81u 100% 14u "创建桌面快捷方式"
    Pop $CheckBox
    ${NSD_SetState} $CheckBox $DesktopChoice
  ${Else}
    ${NSD_CreateLabel} 0 81u 100% 14u "便携模式，不创建系统快捷方式。"
    Pop $0
  ${EndIf}
  ${NSD_CreateLabel} 0 109u 100% 24u "首次使用时扫码登录。同步和播放在线视频需要联网。"
  Pop $0
  nsDialogs::Show
FunctionEnd
Function Remember
  ${If} $Portable == 0
    ${NSD_GetState} $CheckBox $DesktopChoice
  ${EndIf}
FunctionEnd

Section "Reva"
  !include "${BUILD}\guard.nsh"
  ${If} ${FileExists} "$INSTDIR\*.*"
    ${IfNot} ${FileExists} "$INSTDIR\.reva-installed-$Portable"
      !insertmacro fail "目标文件夹已存在，无法确认来源。为保留原文件，安装已停止。请先将这个文件夹改名。$\r$\n$INSTDIR" 13
    ${EndIf}
  ${EndIf}
  !insertmacro checkRunning
  ClearErrors
  SetOutPath "$INSTDIR"
  FileOpen $0 "$INSTDIR\.reva-installed-$Portable" w
  FileWrite $0 "Reva Desktop 1"
  FileClose $0
  IfErrors failed
  SetOverwrite on
  !include "${BUILD}\install.nsh"
  SetOutPath "$INSTDIR"
  IfErrors failed
  DetailPrint "正在检查内置运行环境…"
  nsExec::ExecToStack /TIMEOUT=45000 '"$INSTDIR\venv\Scripts\python.exe" -I -B "$INSTDIR\desktop\check_runtime.py"'
  Pop $0
  Pop $1
  ${If} $0 != 0
    !insertmacro fail "内置运行环境检查失败。请检查磁盘空间和安全软件的隔离记录，然后重新运行安装程序。" 15
  ${EndIf}
  ClearErrors
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  IfErrors failed
  ${If} $Portable == 0
    StrCpy $StartLink "$SMPROGRAMS\Reva.lnk"
    StrCpy $DesktopLink "$DESKTOP\Reva.lnk"
    ${If} ${FileExists} "$StartLink"
      StrCpy $StartLink "$SMPROGRAMS\Reva (Windows x64).lnk"
    ${EndIf}
    ${If} ${FileExists} "$DesktopLink"
      StrCpy $DesktopLink "$DESKTOP\Reva (Windows x64).lnk"
    ${EndIf}
    ReadRegStr $0 HKCU "${ARP}" "StartLink"
    ${If} $0 != ""
      StrCpy $StartLink $0
    ${EndIf}
    ReadRegStr $0 HKCU "${ARP}" "DesktopLink"
    ${If} $0 != ""
      StrCpy $DesktopLink $0
    ${EndIf}
    ClearErrors
    WriteRegStr HKCU "${ARP}" "DisplayName" "Reva"
    WriteRegStr HKCU "${ARP}" "DisplayVersion" "1.0.0"
    WriteRegStr HKCU "${ARP}" "DisplayIcon" "$INSTDIR\Reva.exe"
    WriteRegStr HKCU "${ARP}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${ARP}" "UninstallString" '$\"$INSTDIR\Uninstall.exe$\"'
    WriteRegDWORD HKCU "${ARP}" "EstimatedSize" ${SIZE_KB}
    WriteRegDWORD HKCU "${ARP}" "NoModify" 1
    WriteRegDWORD HKCU "${ARP}" "NoRepair" 1
    CreateShortcut "$StartLink" "$INSTDIR\Reva.exe"
    WriteRegStr HKCU "${ARP}" "StartLink" "$StartLink"
    ${If} $DesktopChoice == ${BST_CHECKED}
      CreateShortcut "$DesktopLink" "$INSTDIR\Reva.exe"
      WriteRegStr HKCU "${ARP}" "DesktopLink" "$DesktopLink"
    ${EndIf}
    IfErrors failed
  ${EndIf}
  SetErrorLevel 0
  Goto done
  failed:
    !insertmacro fail "安装未完成。请检查磁盘空间、写入权限和 Reva 是否已关闭，然后重试。" 14
  done:
SectionEnd

Function un.onInit
  !insertmacro guardProcess
  SetShellVarContext current
  SetRegView 64
  StrCpy $Portable 1
  ${If} ${FileExists} "$INSTDIR\.reva-installed-0"
    StrCpy $Portable 0
    ReadRegStr $0 HKCU "${ARP}" "InstallLocation"
    ${If} $0 != $INSTDIR
      !insertmacro fail "无法确认安装位置，已停止卸载。" 13
    ${EndIf}
  ${ElseIfNot} ${FileExists} "$INSTDIR\.reva-installed-1"
    !insertmacro fail "无法确认安装位置，已停止卸载。" 13
  ${EndIf}
FunctionEnd

Section "Uninstall"
  !include "${BUILD}\guard.nsh"
  !insertmacro checkRunning
  ; Delete only paths shipped by this installer. Never recurse into personal data.
  !include "${BUILD}\remove.nsh"
  ${If} ${FileExists} "$INSTDIR\Reva.exe"
    !insertmacro fail "Reva 还在运行，请完全退出后重试。" 12
  ${EndIf}
  ${If} $Portable == 0
    ReadRegStr $0 HKCU "${ARP}" "StartLink"
    ReadRegStr $1 HKCU "${ARP}" "DesktopLink"
    ${If} $0 == "$SMPROGRAMS\Reva.lnk"
    ${OrIf} $0 == "$SMPROGRAMS\Reva (Windows x64).lnk"
      Delete "$0"
    ${EndIf}
    ${If} $1 == "$DESKTOP\Reva.lnk"
    ${OrIf} $1 == "$DESKTOP\Reva (Windows x64).lnk"
      Delete "$1"
    ${EndIf}
    DeleteRegKey HKCU "${ARP}"
  ${EndIf}
  Delete "$INSTDIR\Uninstall.exe"
  SetOutPath "$TEMP"
  Delete "$INSTDIR\.reva-installed-$Portable"
  RMDir "$INSTDIR"
  ${If} ${FileExists} "$INSTDIR\*.*"
    FileOpen $0 "$INSTDIR\.reva-installed-$Portable" w
    FileWrite $0 "Reva Desktop 1"
    FileClose $0
  ${EndIf}
  SetErrorLevel 0
SectionEnd
