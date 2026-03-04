param(
    [string]$BackendHost = "127.0.0.1",
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$WorkerMode = "real_codex_cli",
    [string]$InterpreterMode = "stub",
    [string]$SplitSource = "real",
    [string]$CodexCmd = "",
    [string]$DataRoot = ""
)

$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $PSScriptRoot

$backendScript = Join-Path $repoRoot "scripts\start-backend.ps1"
$frontendScript = Join-Path $repoRoot "scripts\start-frontend.ps1"

$backendArgs = @(
    "-NoExit",
    "-ExecutionPolicy",
    "Bypass",
    "-File",
    $backendScript,
    "-HostAddress",
    $BackendHost,
    "-Port",
    "$BackendPort",
    "-WorkerMode",
    $WorkerMode,
    "-InterpreterMode",
    $InterpreterMode,
    "-SplitSource",
    $SplitSource
)

if (-not [string]::IsNullOrWhiteSpace($DataRoot)) {
    $backendArgs += @("-DataRoot", $DataRoot)
}
if (-not [string]::IsNullOrWhiteSpace($CodexCmd)) {
    $backendArgs += @("-CodexCmd", $CodexCmd)
}

Start-Process powershell -ArgumentList $backendArgs

Start-Sleep -Seconds 1

$frontendArgs = @(
    "-NoExit",
    "-ExecutionPolicy",
    "Bypass",
    "-File",
    $frontendScript,
    "-Port",
    "$FrontendPort"
)

Start-Process powershell -ArgumentList $frontendArgs

Write-Host "Started backend and frontend in separate terminals (worker_mode=$WorkerMode split_source=$SplitSource)."
