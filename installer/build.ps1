# Builds Pulse Setup.exe on Windows (GitHub Actions runs this; it also works on any Windows PC with
# Python 3.13 and Inno Setup 6). Output: installer\dist\Pulse-Setup.exe
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$build = Join-Path $PSScriptRoot "build"
$app = Join-Path $build "app"
$py = Join-Path $app "python"
Remove-Item -Recurse -Force $build -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $py | Out-Null

# 1. Python of its own, next to Pulse (nothing installed on the PC, nothing to set up)
$ver = (python -c "import platform; print(platform.python_version())").Trim()
$zip = Join-Path $build "python-embed.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/$ver/python-$ver-embed-amd64.zip" -OutFile $zip
Expand-Archive $zip -DestinationPath $py
$pth = Get-ChildItem $py -Filter "python*._pth" | Select-Object -First 1
# its own folder, its packages, and the Pulse folder above it (where the redzone package lives)
Set-Content $pth.FullName -Value @(($pth.BaseName + ".zip"), ".", "Lib\site-packages", "..", "import site") -Encoding ascii

# 2. Pulse's packages, built for this Python
python -m pip install --upgrade pip
python -m pip install --only-binary=:all: --target (Join-Path $py "Lib\site-packages") -r (Join-Path $PSScriptRoot "requirements-app.txt")

# 3. Pulse itself (code, phone page, default settings): not the tests, the Android source or your data
Copy-Item -Recurse (Join-Path $root "redzone") (Join-Path $app "redzone")
Get-ChildItem $app -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Copy-Item (Join-Path $root "README.md"), (Join-Path $root "WINDOWS_SAMSUNG.md") $app
Copy-Item (Join-Path $PSScriptRoot "pulse.ico") $app

# 3b. For Fire TV / Google TV sticks: the TV app (Downloader on the stick fetches it from <PC>:8777/tv) and
#     adb, so the phone's "Let this computer turn them on" can grant the stick app's permissions.
#     Both are optional: without them the installer still builds and Pulse still works with a Samsung.
$apk = Join-Path $root "android\app\build\outputs\apk\debug\app-debug.apk"
if (Test-Path $apk) {
  New-Item -ItemType Directory -Force (Join-Path $app "stick") | Out-Null
  Copy-Item $apk (Join-Path $app "stick\Pulse-TV.apk")
  Write-Host "TV app included"
} else { Write-Host "No TV app built: the installer won't hand one to a stick" }
try {
  $pt = Join-Path $build "platform-tools.zip"
  Invoke-WebRequest "https://dl.google.com/android/repository/platform-tools-latest-windows.zip" -OutFile $pt
  Expand-Archive $pt -DestinationPath (Join-Path $build "pt")
  New-Item -ItemType Directory -Force (Join-Path $app "adb") | Out-Null
  foreach ($f in "adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll", "NOTICE.txt") {
    Copy-Item (Join-Path $build "pt\platform-tools\$f") (Join-Path $app "adb") -ErrorAction SilentlyContinue
  }
  Write-Host "adb included"
} catch { Write-Host "adb not included: $_" }

# 4. Smoke test: it imports, starts, and serves the phone page
& (Join-Path $py "python.exe") -c "import redzone.engine, redzone.web.server, numpy, sounddevice, samsungtvws, uvicorn; print('imports ok')"
if ($LASTEXITCODE -ne 0) { throw "imports failed" }
$p = Start-Process (Join-Path $py "python.exe") -ArgumentList "-m", "redzone" -WorkingDirectory $app -PassThru
$ok = $false
for ($i = 0; $i -lt 40 -and -not $ok; $i++) {
  Start-Sleep 1
  try { $r = Invoke-WebRequest "http://127.0.0.1:8777/connect" -UseBasicParsing; $ok = $r.StatusCode -eq 200 } catch {}
}
Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
if (-not $ok) { throw "Pulse didn't start" }
Remove-Item -Recurse -Force (Join-Path $app "data") -ErrorAction SilentlyContinue   # no test data in the installer
Write-Host "smoke test ok"

# 5. The installer
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { choco install innosetup -y --no-progress; $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $iscc (Join-Path $PSScriptRoot "pulse.iss")
if ($LASTEXITCODE -ne 0) { throw "installer build failed" }
