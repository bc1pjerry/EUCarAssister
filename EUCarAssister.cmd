@echo off
setlocal
cd /d "%~dp0"
set "PY=payload\python\pythonw.exe"
if not exist "%PY%" set "PY=.venv\Scripts\pythonw.exe"
if exist "payload\python\python.exe" if not exist ".runtime\complete" goto setup
if not exist "%PY%" goto setup
if not exist "build\euca_capture.dll" goto setup
start "EUCarAssister" /D "%~dp0" "%PY%" -B -E -s -m euca
exit /b %errorlevel%
:setup
echo Please run setup.cmd first.
pause
exit /b 1
