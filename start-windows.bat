@echo off
rem Pulse on Windows: double-click this file. The first run sets things up (2-3 minutes).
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
rem Install, or catch up when an update needs something new (installed.ok is a copy of requirements.txt).
set NEED=1
if exist .venv\installed.ok (
  fc /b requirements.txt .venv\installed.ok >nul 2>nul && set NEED=0
)
if "%NEED%"=="1" (
  echo Setting up Pulse, about 2-3 minutes the first time...
  if not exist .venv\Scripts\python.exe (
    py -3.13 -m venv .venv 2>nul || python -m venv .venv
  )
  if not exist .venv\Scripts\python.exe (
    echo.
    echo Python 3.13 isn't installed. Get it from python.org/downloads ^(tick "Add python.exe to PATH"^), then run this again.
    pause
    exit /b 1
  )
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo Setup didn't finish. Check the Wi-Fi and run this again.
    pause
    exit /b 1
  )
  copy /y requirements.txt .venv\installed.ok >nul
)
echo.
echo Leave this window open while you watch. Close it to stop Pulse.
.venv\Scripts\python -m redzone
pause
