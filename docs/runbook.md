# Runbook

## Backend

1. Create venv and install deps:
   - `python -m venv .venv`
   - `.venv\Scripts\Activate.ps1`
   - `pip install -r backend/requirements.txt`
2. Start API:
   - `uvicorn backend.main:app --reload --port 8000`

## Frontend

1. `cd frontend`
2. `npm install`
3. `npm run dev`

## One-command local dev (cross-platform)

- `python scripts/dev.py`
- default worker mode is `real_codex_cli` (LLM-enabled split)
- default split source is `real`
- dev scripts auto-resolve `codex` path and set `PLANNINGTREE_CODEX_CMD` for backend
- to force deterministic worker: `python scripts/dev.py --worker-mode deterministic_stub`

## Environment variables

- `PLANNINGTREE_DATA_ROOT` (optional)
- `PLANNINGTREE_WORKER_MODE` = `real_codex_cli` or `deterministic_stub`
- `PLANNINGTREE_PLAN_SOURCE` = `deterministic` or `real` (default: `deterministic`)
- `PLANNINGTREE_PLAN_TIMEOUT_SEC` (default: `60`)
- `PLANNINGTREE_SPLIT_SOURCE` = `real` or `deterministic` (default: `real`)
- `PLANNINGTREE_SPLIT_TIMEOUT_SEC` (default: `60`)
- `PLANNINGTREE_NODE_TITLE_SOURCE` = `real` or `deterministic` (default: `real`)
- `PLANNINGTREE_NODE_TITLE_TIMEOUT_SEC` (default: `20`)
- `PLANNINGTREE_CODEX_CMD` (default: `codex`)
- `PLANNINGTREE_INTERPRETER_MODE` = `stub` or `full`

## Debug tips

- To inspect Walking Skeleton lineage metadata, open project `state.json` and check:
  - `tree_state.node_registry[*].split_metadata.ws_identity`
  - expected shape: `{ "epic_id": "...", "phase": "A|B|C|null" }`
- WS v4.2 phase range:
  - `phase` may be `A|B|C|D|E|null`
- To inspect node naming metadata:
  - `tree_state.node_registry[*].hierarchical_number`
  - `tree_state.node_registry[*].short_title`
  - `display_name` and `full_path` are computed in UI/backend helpers and not stored.
- Graph collapse behavior is UI-only (session scope):
  - default collapsed: `locked`, `closed`
  - default expanded: `draft`, `planned`, `running`, `blocked`, `needs_replan`
  - manual toggle overrides defaults until page reload
  - collapsed badge `+N` counts direct hidden children only
- To inspect version history files:
  - `versions/version_index.json`
  - `versions/v_*.json`
  - `active_version_id` points to current timeline head.
- To inspect split drift diagnostics (latest split on that node):
  - `tree_state.node_registry[*].split_metadata.drift_diagnostics`
  - fields:
    - `total_attempts`
    - `drift_retry_count`
    - `last_failed_criteria`
    - `last_drift_reasons`
    - `parent_chain_depth`
    - `parent_chain_truncated`
    - `failure_stage`
- Common split warning/source codes in WS-05:
  - warning codes: `drift_detected_retry_1`, `drift_detected_retry_2`, `fallback_drift_exhausted`, `parent_chain_truncated`
  - split sources include: `real`, `deterministic_config`, `fallback_timeout`, `fallback_parse`, `fallback_schema`, `fallback_error`, `fallback_drift_exhausted`
- Restore APIs:
  - `GET /v1/projects/{project_id}/versions`
  - `GET /v1/projects/{project_id}/versions/{version_id}/snapshot`
  - `POST /v1/projects/{project_id}/versions/{version_id}/restore`

## Tests

- Backend tests:
  - `python -m unittest discover -s backend/tests -p "test_*.py"`
- Frontend unit tests:
  - `npm --prefix frontend run test:unit`
- Frontend E2E tests:
  - `npx --prefix frontend playwright install` (one-time browser install)
  - `python scripts/test_e2e.py`
