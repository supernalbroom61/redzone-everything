@echo off
rem Pulse: start by itself whenever Windows starts, with no window. Run this once.
rem To stop it starting by itself, run pulse-stop.bat and choose to remove it.
cd /d "%~dp0"
if not exist requirements.txt (
  echo Extract the Pulse ZIP first ^(right-click it, Extract All^), then run this from the Pulse folder.
  pause
  exit /b 1
)
if not exist .venv\installed.ok (
  echo Run start-windows.bat once first, so Pulse gets set up. Then run this again.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Startup')+'\Pulse.lnk');" ^
  "$s.TargetPath='%~dp0.venv\Scripts\pythonw.exe'; $s.Arguments='-m redzone'; $s.WorkingDirectory='%~dp0';" ^
  "$s.Description='Pulse: changes the TV to the best game'; $s.Save()"
if errorlevel 1 (
  echo Couldn't add Pulse to Startup. Send Claude this window.
  pause
  exit /b 1
)
rem Start it now too, hidden.
start "" "%~dp0.venv\Scripts\pythonw.exe" -m redzone
echo.
echo Done. Pulse now runs in the background, and starts by itself when Windows starts.
echo Open the Pulse page on your phone as usual. Its log is in data\pulse.log.
echo To stop it: run pulse-stop.bat.
echo.
pause
