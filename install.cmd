@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "REVA_INSTALL_EXIT=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %REVA_INSTALL_EXIT%
