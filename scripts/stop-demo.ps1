param(
    [switch]$StopInfra
)

$ErrorActionPreference = "Continue"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $RepoRoot ".demo-pids.json"

function Stop-ProcessTree([int]$ProcessId) {
    try {
        $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$ProcessId" -ErrorAction SilentlyContinue
        foreach ($child in $children) {
            Stop-ProcessTree -ProcessId $child.ProcessId
        }
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    } catch {}
}

if (Test-Path $PidFile) {
    try {
        $info = Get-Content $PidFile -Raw | ConvertFrom-Json
        if ($info.frontend_pid) {
            Stop-ProcessTree -ProcessId ([int]$info.frontend_pid)
            Write-Host "[demo] Stopped Next.js frontend process ($($info.frontend_pid))."
        }
        if ($info.backend_pid) {
            Stop-ProcessTree -ProcessId ([int]$info.backend_pid)
            Write-Host "[demo] Stopped FastAPI backend process ($($info.backend_pid))."
        }
    } finally {
        Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    }
}

# Clean up any leftover listeners on 8000 / 3000
foreach ($port in @(8000, 3000)) {
    try {
        $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
        foreach ($c in $conns) {
            if ($c.OwningProcess -gt 0) {
                Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue
                Write-Host "[demo] Freed port $port (PID $($c.OwningProcess))."
            }
        }
    } catch {}
}

if ($StopInfra) {
    Push-Location $RepoRoot
    try {
        docker compose stop postgres redis
        Write-Host "[demo] Stopped Postgres and Redis containers."
    }
    finally {
        Pop-Location
    }
}
