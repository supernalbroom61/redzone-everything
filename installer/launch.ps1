# Start Pulse (hidden) if it isn't running, then open the "connect your phone" page once it answers.
$app = $PSScriptRoot
$up = { try { (Invoke-WebRequest "http://127.0.0.1:8777/connect" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200 } catch { $false } }
if (-not (& $up)) {
  Start-Process (Join-Path $app "python\pythonw.exe") -ArgumentList "-m", "redzone" -WorkingDirectory $app
  for ($i = 0; $i -lt 60 -and -not (& $up); $i++) { Start-Sleep 1 }
}
Start-Process "http://localhost:8777/connect"
