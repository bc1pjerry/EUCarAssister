@echo off
setlocal
cd /d "%~dp0"
set "PY=payload\python\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if exist "payload\python\python.exe" if not exist ".runtime\complete" goto setup
"%PY%" -B -E -s -m euca.nav %*
if errorlevel 1 pause
exit /b %errorlevel%
:setup
echo Please run setup.cmd first.
pause
exit /b 1
