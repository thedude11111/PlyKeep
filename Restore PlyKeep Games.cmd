@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || (
  echo Cannot open the PlyKeep folder. Use a local drive.
  pause
  exit /b 1
)
set "python=runtime\python.exe"
if not exist "%python%" set "python=.venv\Scripts\python.exe"
if not exist "%python%" (
  echo Python is missing. Extract the full portable ZIP or finish setup first.
  pause
  exit /b 1
)
"%python%" -I -B -X utf8 "tools\restore_windows.py"
set "restore_result=%errorlevel%"
echo(
pause
exit /b %restore_result%
