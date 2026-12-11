@echo off
rem Do remote buttons and phone-style channel jumps work on your Samsung TV? Run samsung-test.bat first. TV on.
cd /d "%~dp0"
if not exist requirements.txt (
  echo.
  echo This file is running on its own, without the rest of Pulse.
  echo That happens when you open it from inside the ZIP. Do this instead:
  echo   1. Right-click Pulse.zip and choose Extract All, then Extract.
  echo   2. Open the Pulse folder it makes and double-click %~nx0 there.
  echo.
  pause
  exit /b 1
)
set PYTHONUTF8=1
if not exist .venv\installed.ok (
  echo Run start-windows.bat once first ^(it sets things up^), close it, then run this.
  pause
  exit /b 1
)
.venv\Scripts\python scripts\samsung_keys_test.py %*
pause
