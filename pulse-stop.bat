@echo off
rem Pulse: stop the background copy, and optionally stop it starting with Windows.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*-m redzone*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Pulse stopped.
set /p RM=Also stop it starting with Windows? [y/n] 
if /i "%RM%"=="y" (
  del "%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Pulse.lnk" 2>nul
  echo Removed from Startup.
)
pause
