# Single paper process. Never restart on storage or validation errors.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
python -u run.py paper
exit $LASTEXITCODE
