param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8000,
    [string]$WorkerMode = "real_codex_cli",
    [string]$InterpreterMode = "stub",
    [string]$SplitSource = "real",
    [string]$CodexCmd = "",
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
$env:PLANNINGTREE_SPLIT_SOURCE = $SplitSource
$env:PLANNINGTREE_DATA_ROOT = $DataRoot

if ([string]::IsNullOrWhiteSpace($CodexCmd)) {
    $codexCommand = Get-Command codex -ErrorAction SilentlyContinue
    if ($null -ne $codexCommand) {
        $CodexCmd = $codexCommand.Source
    } else {
        $extensionRoot = Join-Path $env:USERPROFILE ".vscode\extensions"
        if (Test-Path $extensionRoot) {
            $candidates = Get-ChildItem -Path $extensionRoot -Directory -Filter "openai.chatgpt-*"
            foreach ($candidate in ($candidates | Sort-Object Name -Descending)) {
                $candidateExe = Join-Path $candidate.FullName "bin\windows-x86_64\codex.exe"
                if (Test-Path $candidateExe) {
                    $CodexCmd = $candidateExe
                    break
                }
            }
        }
        if ([string]::IsNullOrWhiteSpace($CodexCmd)) {
            $CodexCmd = "codex"
        }
    }
}

$env:PLANNINGTREE_CODEX_CMD = $CodexCmd

Write-Host "[backend] worker_mode=$WorkerMode split_source=$SplitSource interpreter_mode=$InterpreterMode codex_cmd=$CodexCmd data_root=$DataRoot"
python -m uvicorn backend.main:app --host $HostAddress --port $Port
