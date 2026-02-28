# PlanningTreeCodex WS v1

Local-first coding workflow kernel with snapshot + append-only audit.

## Layout
- `backend/`: FastAPI transport + orchestration core.
- `frontend/`: React Flow UI.
- `docs/`: spec, runbook, migration notes.

## Quick start
See [runbook](docs/runbook.md).

## One-command local start (PowerShell)
- Start backend only:
  - `powershell -ExecutionPolicy Bypass -File .\scripts\start-backend.ps1`
- Start frontend only:
  - `powershell -ExecutionPolicy Bypass -File .\scripts\start-frontend.ps1`
- Start both in two terminals:
  - `powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1`

## One-command local start (cross-platform)
- `python scripts/dev.py`
