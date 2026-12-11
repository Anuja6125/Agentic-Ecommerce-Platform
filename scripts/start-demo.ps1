param(
    [switch]$RebuildFrontend,
    [switch]$SkipSeed,
    [switch]$KeepAlive
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $RepoRoot ".demo-pids.json"
$LogDir = Join-Path $RepoRoot ".demo-logs"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

# 1. Ensure .env exists from template
$EnvFile = Join-Path $RepoRoot ".env"
$EnvExample = Join-Path $RepoRoot ".env.example"
if (-not (Test-Path $EnvFile)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "[demo] Created .env from .env.example (local demo defaults)." -ForegroundColor Cyan
}

# 2. Stop any previously tracked demo processes
$StopScript = Join-Path $PSScriptRoot "stop-demo.ps1"
if (Test-Path $PidFile) {
    & $StopScript
}

# 3. Start PostgreSQL (pgvector) & Redis
Write-Host "[demo] Starting PostgreSQL (pgvector) and Redis containers..." -ForegroundColor Cyan
Push-Location $RepoRoot
try {
    docker compose up -d postgres redis
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to start Docker Postgres/Redis containers. Is Docker Desktop running?"
    }

    $healthy = $false
    for ($i = 0; $i -lt 30; $i++) {
        $psJson = docker compose ps --format json postgres redis | ConvertFrom-Json
        $allHealthy = $true
        foreach ($svc in $psJson) {
            if ($svc.Health -ne "healthy") { $allHealthy = $false }
        }
        if ($allHealthy -and $psJson.Count -ge 2) {
            $healthy = $true
            break
        }
        Start-Sleep -Seconds 2
    }
    if (-not $healthy) {
        throw "Timed out waiting for Postgres and Redis containers to become healthy."
    }
}
finally {
    Pop-Location
}

# 4. Run Alembic migrations & repeatable demo seed
$BackendDir = Join-Path $RepoRoot "backend"
$PythonExe = Join-Path $BackendDir ".venv\Scripts\python.exe"
$UvicornExe = Join-Path $BackendDir ".venv\Scripts\uvicorn.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Backend virtualenv missing at $PythonExe. Run 'cd backend; python -m venv .venv; .\.venv\Scripts\pip install -e .[dev]'."
}

Write-Host "[demo] Applying Alembic migrations (upgrade head)..." -ForegroundColor Cyan
Push-Location $BackendDir
try {
    & $PythonExe -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Alembic migration failed." }

    if (-not $SkipSeed) {
        Write-Host "[demo] Seeding repeatable demo catalog, merchants, shoppers & coupons..." -ForegroundColor Cyan
        & $PythonExe -m app.db.seed
        if ($LASTEXITCODE -ne 0) { throw "Demo database seeding failed." }
    }
}
finally {
    Pop-Location
}

# 5. Build Next.js frontend if missing or requested
$FrontendDir = Join-Path $RepoRoot "frontend"
$BuildMarker = Join-Path $FrontendDir ".next\BUILD_ID"
if ($RebuildFrontend -or -not (Test-Path $BuildMarker)) {
    Write-Host "[demo] Building Next.js production frontend..." -ForegroundColor Cyan
    Push-Location $FrontendDir
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Next.js build failed." }
    }
    finally {
        Pop-Location
    }
}

# 6. Start FastAPI backend & Next.js production server
$BackendOut = Join-Path $LogDir "backend.out.log"
$BackendErr = Join-Path $LogDir "backend.err.log"
$FrontendOut = Join-Path $LogDir "frontend.out.log"
$FrontendErr = Join-Path $LogDir "frontend.err.log"

$BackendProc = Start-Process -FilePath $UvicornExe `
    -ArgumentList "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $BackendDir `
    -RedirectStandardOutput $BackendOut `
    -RedirectStandardError $BackendErr `
    -PassThru

$FrontendProc = Start-Process -FilePath "npm.cmd" `
    -ArgumentList "run", "start" `
    -WorkingDirectory $FrontendDir `
    -RedirectStandardOutput $FrontendOut `
    -RedirectStandardError $FrontendErr `
    -PassThru

@{
    backend_pid = $BackendProc.Id
    frontend_pid = $FrontendProc.Id
    started_at = (Get-Date).ToString("o")
} | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# 7. Poll health endpoints cleanly
Write-Host "[demo] Waiting for FastAPI (:8000) and Next.js (:3000)..." -ForegroundColor Cyan
$backendUp = $false
$frontendUp = $false
for ($i = 0; $i -lt 30; $i++) {
    if (-not $backendUp) {
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:8000/health/ready" -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -eq 200) { $backendUp = $true }
        } catch {}
    }
    if (-not $frontendUp) {
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:3000/api/health" -UseBasicParsing -TimeoutSec 3
            if ($r.StatusCode -eq 200) { $frontendUp = $true }
        } catch {}
    }
    if ($backendUp -and $frontendUp) { break }
    Start-Sleep -Seconds 2
}

if (-not ($backendUp -and $frontendUp)) {
    & $StopScript
    throw "Demo startup failed health verification (backend=$backendUp, frontend=$frontendUp). Check $LogDir."
}

Write-Host ""
Write-Host "Agentic Commerce Demo Environment Ready!" -ForegroundColor Green
Write-Host "  Web UI:        http://localhost:3000"
Write-Host "  Catalog:       http://localhost:3000/catalog"
Write-Host "  Checkout:      http://localhost:3000/checkout"
Write-Host "  Orders:        http://localhost:3000/orders"
Write-Host "  Watchlist:     http://localhost:3000/watchlist"
Write-Host "  Backend API:   http://127.0.0.1:8000/docs"
Write-Host "  Health Ready:  http://127.0.0.1:8000/health/ready"
Write-Host "  Logs:          $LogDir"
Write-Host "  Stop command:  .\scripts\stop-demo.ps1"

if ($KeepAlive) {
    Write-Host "[demo] Holding servers open (-KeepAlive active). Press Ctrl+C or run stop-demo.ps1 to exit." -ForegroundColor Cyan
    try {
        while (-not $BackendProc.HasExited -and -not $FrontendProc.HasExited) {
            Start-Sleep -Seconds 5
        }
    }
    finally {
        & $StopScript
    }
}
