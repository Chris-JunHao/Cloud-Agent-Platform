<#
.SYNOPSIS
    One-time Windows setup for Cloud Agent Platform.

.DESCRIPTION
    1. Creates .env from .env.example if it does not exist.
    2. Injects HOST_WORKSPACE_ROOT and HOST_REPO_PATH (forward-slash Windows
       paths required by Docker bind mounts) into .env.
    3. Starts the Docker Compose stack.

    Re-running this script is safe — it only updates the two path variables.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File setup.ps1
#>
[CmdletBinding()]
param()
$ErrorActionPreference = "Stop"

Write-Host "Cloud Agent Platform -- Windows Setup" -ForegroundColor Cyan
Write-Host ("=" * 50)

# ── 1. Create .env if missing ─────────────────────────────────────────────
if (-not (Test-Path ".env")) {
    if (-not (Test-Path ".env.example")) {
        Write-Host "ERROR: .env.example not found. Run this script from the project root." -ForegroundColor Red
        exit 1
    }
    Copy-Item ".env.example" ".env"
    Write-Host ""
    Write-Host "[1/3] Created .env from .env.example." -ForegroundColor Yellow
    Write-Host "      Open .env and set:  ANTHROPIC_API_KEY=sk-ant-..." -ForegroundColor Yellow
    Write-Host "      Then re-run this script." -ForegroundColor Yellow
    exit 0
}

# ── 2. Inject Windows host paths (forward slashes for Docker) ─────────────
# Docker Desktop requires C:/Users/... style paths in bind mounts.
$root  = (Get-Location).Path -replace '\\', '/'
$wsRoot = "$root/workspaces"

$lines  = @(Get-Content ".env")
$out    = [System.Collections.Generic.List[string]]::new()
$sawWs   = $false
$sawRepo = $false

foreach ($ln in $lines) {
    if ($ln -match '^HOST_WORKSPACE_ROOT=') {
        $out.Add("HOST_WORKSPACE_ROOT=$wsRoot")
        $sawWs = $true
    } elseif ($ln -match '^HOST_REPO_PATH=') {
        $out.Add("HOST_REPO_PATH=$root")
        $sawRepo = $true
    } else {
        $out.Add($ln)
    }
}
if (-not $sawWs)   { $out.Add("HOST_WORKSPACE_ROOT=$wsRoot") }
if (-not $sawRepo) { $out.Add("HOST_REPO_PATH=$root") }

# Write UTF-8 without BOM (PowerShell 5.1 default adds BOM; python-dotenv
# tolerates BOM but writing clean UTF-8 is safer for other tooling).
$utf8NoBom = [System.Text.UTF8Encoding]::new($false)
[System.IO.File]::WriteAllLines((Join-Path (Get-Location) ".env"), $out, $utf8NoBom)

Write-Host ""
Write-Host "[2/3] .env updated with Windows paths:" -ForegroundColor Green
Write-Host "      HOST_WORKSPACE_ROOT = $wsRoot"
Write-Host "      HOST_REPO_PATH      = $root"

# ── 3. Verify API key ─────────────────────────────────────────────────────
$hasKey = ($out | Where-Object { $_ -match '^ANTHROPIC_API_KEY=sk-ant-' }).Count -gt 0
if (-not $hasKey) {
    Write-Host ""
    Write-Host "ANTHROPIC_API_KEY is not set in .env." -ForegroundColor Red
    Write-Host "Edit .env and add:  ANTHROPIC_API_KEY=sk-ant-..." -ForegroundColor Red
    exit 1
}

# ── 4. Start the stack ────────────────────────────────────────────────────
Write-Host ""
Write-Host "[3/3] Starting Docker stack (docker compose up -d --build) ..." -ForegroundColor Cyan
docker compose up -d --build
if ($LASTEXITCODE -ne 0) {
    Write-Host "docker compose failed (exit $LASTEXITCODE)." -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "All done!  Run the demo:" -ForegroundColor Green
Write-Host "  python demo.py" -ForegroundColor White
Write-Host "Or open the Web UI: http://localhost:8000" -ForegroundColor White
