# Stop the Pulse that runs from this folder (and only that one), e.g. before an update or uninstall.
$app = $PSScriptRoot
Get-Process python, pythonw -ErrorAction SilentlyContinue |
  Where-Object { $_.Path -and $_.Path.StartsWith($app, [StringComparison]::OrdinalIgnoreCase) } |
  Stop-Process -Force -ErrorAction SilentlyContinue
