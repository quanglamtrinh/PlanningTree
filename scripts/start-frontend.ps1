param(
    [int]$Port = 5173
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
$frontendDir = Join-Path $repoRoot "frontend"
Set-Location $frontendDir

if (-not (Test-Path (Join-Path $frontendDir "node_modules"))) {
    Write-Host "[frontend] Installing dependencies..."
    npm install
}

$env:PORT = "$Port"
Write-Host "[frontend] Starting on port $Port"
npm run dev

