@echo off
call "D:\VS2026\VC\Auxiliary\Build\vcvars64.bat" >nul
cd /d "%~dp0"
cl /nologo /LD /O2 /MT /D_USRDLL /D_WINDLL bridge.c /Fe:"%~dp0..\..\build\cmo_bridge_wd.dll" /link /MACHINE:X64 user32.lib
echo EXIT=%ERRORLEVEL%
dir "%~dp0..\..\build\cmo_bridge_wd.dll" 2>nul