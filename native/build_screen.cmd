@echo off
setlocal
cd /d "%~dp0.."
if "%~1"=="" exit /b 1
set "OUT=%~f1"
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" exit /b 2
for /f "tokens=*" %%i in ('"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath') do set "VSC=%%i"
if not defined VSC exit /b 3
call "%VSC%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 4
set "MH=.cache\minhook"
set "OPTS=/nologo /O2 /MT /utf-8 /guard:cf /I%MH%\include /I.cache\scs\include"
cl %OPTS% /W3 /c %MH%\src\buffer.c %MH%\src\hook.c %MH%\src\trampoline.c %MH%\src\hde\hde64.c /Fo"%OUT%\\"
if errorlevel 1 exit /b 5
cl %OPTS% /std:c++20 /W4 /EHsc /LD /Fo"%OUT%\\" native\screen.cpp "%OUT%\buffer.obj" "%OUT%\hook.obj" "%OUT%\trampoline.obj" "%OUT%\hde64.obj" /link /def:native\screen.def /out:"%OUT%\euca_screen.dll" /implib:"%OUT%\screen.lib" user32.lib d3d11.lib dxgi.lib /DYNAMICBASE /NXCOMPAT /guard:cf
exit /b %ERRORLEVEL%
