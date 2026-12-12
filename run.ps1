# Nawa launcher (Windows PowerShell + Docker Desktop).  Usage:  .\run.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .env)) {
  Copy-Item .env.example .env
  Write-Host "Created .env from .env.example. Open it, set ANTHROPIC_API_KEY and NAWA_BUDGET_SAR, then run .\run.ps1 again." -ForegroundColor Yellow
  notepad .env
  exit 1
}
docker compose up --build -d
Write-Host "Waiting for Nawa..."
for ($i = 0; $i -lt 60; $i++) {
  try { Invoke-RestMethod http://localhost:8000/api/health | Out-Null; break } catch { Start-Sleep 2 }
}
Start-Process http://localhost:8000
Write-Host "Nawa is running at http://localhost:8000   (logs: docker compose logs -f   stop: docker compose down)" -ForegroundColor Green
