param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8000,
    [string]$WorkerMode = "deterministic_stub",
    [string]$InterpreterMode = "stub",
    [string]$DataRoot = ""
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

if ([string]::IsNullOrWhiteSpace($DataRoot)) {
    $DataRoot = Join-Path $repoRoot ".local-data"
}

$env:PLANNINGTREE_WORKER_MODE = $WorkerMode
$env:PLANNINGTREE_INTERPRETER_MODE = $InterpreterMode
$env:PLANNINGTREE_DATA_ROOT = $DataRoot

Write-Host "[backend] worker_mode=$WorkerMode interpreter_mode=$InterpreterMode data_root=$DataRoot"
python -m uvicorn backend.main:app --host $HostAddress --port $Port

