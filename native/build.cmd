@echo off
setlocal
cd /d "%~dp0.."
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
if not exist "%VSWHERE%" exit /b 2
for /f "tokens=*" %%i in ('"%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath') do set "VSC=%%i"
if not defined VSC exit /b 3
call "%VSC%\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 4
if not exist build mkdir build
set "OPTS=/nologo /std:c++20 /W4 /EHsc /O2 /LD /MT /utf-8 /guard:cf /Fo:build\"
if /i "%~1" == "nav" goto nav
if /i "%~1" == "plugin" goto plugin
cl %OPTS% native\capture.cpp native\client.cpp /link /out:build\euca_capture.dll /implib:build\capture.lib windowsapp.lib user32.lib d3d11.lib dxgi.lib /DYNAMICBASE /NXCOMPAT /guard:cf
if errorlevel 1 exit /b 5
if /i "%~1" == "capture" exit /b 0
:plugin
cl %OPTS% /I.cache\scs\include native\bridge.cpp /link /out:build\euca_ets2.dll /implib:build\bridge.lib /def:native\bridge.def user32.lib /DYNAMICBASE /NXCOMPAT /guard:cf
if errorlevel 1 exit /b 6
exit /b 0

:nav
cl %OPTS% /I.cache\scs\include native\nav.cpp /link /out:build\euca_nav.dll /implib:build\nav.lib /def:native\nav.def /DYNAMICBASE /NXCOMPAT /guard:cf
exit /b %errorlevel%
