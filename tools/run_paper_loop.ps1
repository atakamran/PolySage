# Resilient overnight PAPER runner for the dip_snipe strategy.
# Auto-restarts the bot if it ever exits (transient network/crash), so an
# unattended run keeps going. Logs (append) to data\dipsnipe_run.log — each
# restart is marked by the bot's own startup banner.
#
#   powershell -ExecutionPolicy Bypass -File tools\run_paper_loop.ps1
#
# Stop it with: Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
#   ? { $_.CommandLine -like '*run.py*trade*' } | % { Stop-Process $_.ProcessId -Force }
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:MODE = "paper"
$env:PYTHONUNBUFFERED = "1"
$py  = Join-Path $root ".venv\Scripts\python.exe"
$log = Join-Path $root "data\dipsnipe_run.log"
while ($true) {
    & $py -u run.py trade --strategy dip_snipe --mode paper --bankroll 100 *>> $log
    Start-Sleep -Seconds 5
}
