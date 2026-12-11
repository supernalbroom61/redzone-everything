# Stop the Pulse that runs from this folder (and only that one), e.g. before an update or uninstall.
# adb is the copy Pulse brings for Fire TV sticks; it keeps running after Pulse starts it.
$app = $PSScriptRoot
Get-Process python, pythonw, adb -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -and $_.Path.StartsWith($app, [StringComparison]::OrdinalIgnoreCase) } |
  Stop-Process -Force -ErrorAction SilentlyContinue
