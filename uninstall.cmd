@echo off
setlocal
cd /d "%~dp0"
set "PY=payload\python\python.exe"
if not exist "%PY%" set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
 echo No local runtime. See README.md.
 pause
 exit /b 1
)
if /i "%~1"=="--quiet" goto silent
"%PY%" -B -E -s -m euca.installer uninstall "%~1"
set "RESULT=%errorlevel%"
pause
exit /b %RESULT%
:silent
"%PY%" -B -E -s -m euca.installer uninstall "%~2"
exit /b %errorlevel%
