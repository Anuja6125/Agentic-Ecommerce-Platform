param(
    [switch]$HardResetDatabase
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"

& (Join-Path $PSScriptRoot "stop-demo.ps1")

Push-Location $BackendDir
try {
    if ($HardResetDatabase) {
        Write-Host "[demo-reset] Downgrading database schema to base and re-migrating..." -ForegroundColor Yellow
        & $PythonExe -m alembic downgrade base
        if ($LASTEXITCODE -ne 0) { throw "Alembic downgrade failed." }
    }

    Write-Host "[demo-reset] Running Alembic upgrade head..." -ForegroundColor Cyan
    & $PythonExe -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic upgrade head failed." }

    Write-Host "[demo-reset] Running repeatable demo seed..." -ForegroundColor Cyan
    & $PythonExe -m app.db.seed
    if ($LASTEXITCODE -ne 0) { throw "Seed script failed." }

    Write-Host "[demo-reset] Reset complete. Start stack with .\scripts\start-demo.ps1" -ForegroundColor Green
}
finally {
    Pop-Location
}
