@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || goto missing
set "ledger_python=runtime\python.exe"
if not exist "%ledger_python%" set "ledger_python=.venv\Scripts\python.exe"
if not exist "%ledger_python%" goto missing
"%ledger_python%" -I -B -X utf8 "tools\install_stockfish.py"
set "result=%errorlevel%"
echo(
pause
exit /b %result%

:missing
echo Extract the full portable kit or finish setting up PlyKeep first.
pause
exit /b 1
