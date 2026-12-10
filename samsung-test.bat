@echo off
rem Test whether RedZone can drive YouTube TV and Prime Video on your Samsung TV. Turn the TV on first.
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist .venv\installed.ok (
  echo Run start-windows.bat once first ^(it sets things up^), close it, then run this.
  pause
  exit /b 1
)
.venv\Scripts\python scripts\samsung_probe.py %*
pause
