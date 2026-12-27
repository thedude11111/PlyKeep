@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || (
  echo Cannot open the PlyKeep folder. Use a local drive.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  if exist "Install Offline.cmd" (
    echo To prepare this copy, double-click Install Offline.cmd.
  ) else (
    echo To prepare this copy, run tools\setup_windows.ps1 from PowerShell.
  )
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -X utf8 -m dgtledger serve --open
if errorlevel 1 (
  pause
  exit /b 1
)
