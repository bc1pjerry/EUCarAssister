@echo off
setlocal
cd /d "%~dp0"
set "PY=payload\python\python.exe"
if exist "%PY%" goto run
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  py -3.12 -m venv .venv
  if errorlevel 1 goto fail
)
"%PY%" -B -c "import sys; sys.exit(0 if sys.version_info[:2]==(3,12) and sys.maxsize>2**32 else 1)"
if errorlevel 1 (
  echo Python 3.12 x64 is required. Check the local .venv.
  goto fail
)
"%PY%" -I -B -m pip install --disable-pip-version-check --only-binary=:all: --no-compile -r requirements.txt
if errorlevel 1 goto fail
:run
if /i "%~1"=="--quiet" goto silent
"%PY%" -B -E -s -m euca.installer install "%~1"
if errorlevel 1 goto fail
pause
exit /b 0
:silent
"%PY%" -B -E -s -m euca.installer install "%~2"
exit /b %errorlevel%
:fail
echo Setup failed. See README.md for troubleshooting.
if /i not "%~1"=="--quiet" pause
exit /b 1
