@echo off
setlocal DisableDelayedExpansion
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -File "%~dp0tools\sync_windows.ps1"
set "sync_result=%errorlevel%"
echo(
pause
exit /b %sync_result%
