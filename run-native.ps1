# Run Nawa natively on Windows with a VISIBLE browser window (useful for watching / manual takeover).
# Requires Python 3.11+.  Usage:  .\run-native.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) { Copy-Item .env.example .env; notepad .env; exit 1 }
if (-not (Test-Path .venv)) { py -3 -m venv .venv }
.\.venv\Scripts\pip install -q -r requirements.txt
.\.venv\Scripts\python -m playwright install chromium firefox
$env:NAWA_HEADLESS = "false"
Start-Process http://localhost:8000
.\.venv\Scripts\python -m uvicorn nawa.server:app --port 8000
