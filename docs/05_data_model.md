# 05. Data Model

## Tong quan

Data model cua he thong la "snapshot + append-only audit + version snapshots". Khong co relational DB cho domain data chinh. Mot project la mot folder doc lap tren filesystem.

## Cau truc luu tru theo project

Mot project root thong thuong co:

```text
<project-folder>/
  meta.json
  state.json
  audit.ndjson
  decisions.ndjson
  adrs.ndjson
  gate_runs_archive.ndjson
  checkpoints/
    state/
    runtime/
  tx/
  versions/
    version_index.json
    v_0.json
    v_1.json
    ...
  artifacts/
    <node_id>/<gate_id>/attempt_<n>/demo.txt
```

## 1. `meta.json`

Dung de luu metadata folder-level:

- `project_id`
- `name`
- `workspace_root`: workspace base root ma user da chon
- `project_workspace_root`: workspace root thuc su cua project
- `created_at`
- `schema_version`
- `folder_name`

## 2. `state.json`

La current read model de frontend va orchestrator lam viec. Cac top-level field:

- `schema_version`
- `snapshot_version`
- `last_audit_seq`
- `project`
- `persistent_layer`
- `working_layer`
- `tree_state`
- `gate_runs`
- `updated_at`

## 3. `project`

Schema thuc te:

```json
{
  "id": "proj_x",
  "name": "Demo",
  "workspace_root": "C:/repo/demo",
  "workspace_base_root": "C:/repo",
  "created_at": "2026-03-06T00:00:00+00:00",
  "why": "Milestone rationale"
}
```

### Y nghia

- `workspace_base_root`: root user truyen vao
- `workspace_root`: project-specific workspace root sau khi slug project name

## 4. `persistent_layer`

La phan du lieu ben vung qua cac lan run:

- `original_intent`
- `root_prompt`
- `root_context`
- `master_contract`
- `decisions`
- `adrs`
- `open_questions`
- `node_summaries`

### `master_contract`

Neu co `contract_patch` trong context delta, he thong tao:

```json
{
  "version": "v7",
  "details": "..."
}
```

`version` hien tai duoc suy ra bang tong so decisions + adrs, khong phai version stream doc lap.

### `open_questions`

Danh sach van de mo, thuong duoc them vao khi blocker la ambiguity.

### `node_summaries`

Duoc tao khi node close/auto-close. Moi item gom:

- `summary_id`
- `node_id`
- `parent_id`
- `node_type`
- `status`
- `goal_achieved`
- `key_decisions`
- `contract_final`
- `artifacts`
- `open_questions_unresolved`
- `assumptions_unverified`
- `created_at`
- tuy chon `children_summary_refs`

## 5. `working_layer`

La phan du lieu phuc vu workflow hien tai:

- `recent_facts`
- `active_assumptions`
- `current_scope_fence`
- `sibling_contract_snapshots`
- `pending_plan_reconfirmations`
- `deferred_replan_nodes`

### `current_scope_fence`

Shape:

```json
{
  "allowed_paths": ["C:/repo/demo"],
  "forbidden_paths": []
}
```

### `sibling_contract_snapshots`

Du lieu tong hop de biet sibling status/gates/contract version tai thoi diem snapshot.

### `pending_plan_reconfirmations`

Moi item thuong co:

- `reconfirmation_id`
- `parent_node_id`
- `source_node_id`
- `source_gate_id`
- `source_snapshot_version`
- `patch_type`
- `impacted_node_ids`
- `status`: `pending|resolved`
- `resolution`
- `created_at`
- `resolved_at`

### `deferred_replan_nodes`

Moi item thuong co:

- `node_id`
- `source_node_id`
- `source_gate_id`
- `source_snapshot_version`
- `reason`
- `created_at`

## 6. `tree_state`

La representation cua planning tree:

- `node_registry`
- `current_node_id`
- `current_gate_id`

## 7. `node_registry[*]` / `NodeRecord`

Schema thuc te cua mot node:

```json
{
  "id": "NODE_x",
  "type": "task|epic|phase",
  "status": "locked|draft|planned|running|blocked|needs_replan|closed",
  "parent_id": "NODE_ROOT",
  "children_ids": ["NODE_a", "NODE_b"],
  "transition_type": "DEEPEN|NEW_SCOPE",
  "planning_mode": "walking_skeleton|slice|finish|null",
  "depth": 1,
  "prompt": "Implement API",
  "goal_parse": {
    "what": "Implement API",
    "why": "Reduce risk",
    "constraints": [],
    "acceptance_criteria": [],
    "out_of_scope": []
  },
  "references": [],
  "gate_plan": [],
  "node_summary_ref": "ns_x",
  "is_superseded": false,
  "superseded_by": null,
  "split_revision": 1,
  "split_metadata": {},
  "hierarchical_number": "1.2",
  "short_title": "API Wiring"
}
```

### Truong bo sung quan trong

#### `split_metadata`

Co the chua:

- `mode`
- `split_source`
- `split_result`
- `split_warnings`
- `drift_diagnostics`
- `created_node_ids`
- `superseded_node_ids`
- `ws_identity`

#### `ws_identity`

Cho `walking_skeleton`:

```json
{
  "epic_id": "WS-01",
  "phase": "A"
}
```

Voi epic node, `phase = null`.

## 8. `gate_plan`

Gate plan hien tai la list, nhung implementation normalize ve 1 item:

```json
[
  {
    "gate_id": "GATE_01",
    "title": "Implement current task slice",
    "status": "planned"
  }
]
```

## 9. `gate_runs`

La audit-friendly execution registry trong snapshot. Moi run gom:

- `run_id`
- `idempotency_key`
- `idempotency_key_client`
- `idempotency_key_internal`
- `attempt_no`
- `node_id`
- `gate_id`
- `status`
- `blocker_type`
- `requires_replan`
- `impacted_node_ids`
- `snapshot_version_at_creation`
- `created_at`
- `updated_at`

Retention:

- giu tat ca run `IN_PROGRESS` va `FAIL`
- giu toi da 100 completed run moi nhat
- archive phan cu vao `gate_runs_archive.ndjson`

## 10. `audit.ndjson`

Moi dong la mot event JSON doc lap:

```json
{
  "seq": 42,
  "event_id": "evt_x",
  "timestamp": "2026-03-06T00:00:00+00:00",
  "actor": "orchestrator",
  "type": "NODE_SPLIT",
  "payload": {},
  "project_id": "proj_x",
  "node_id": "NODE_x",
  "gate_id": null
}
```

### Vai tro

- backlog cho SSE
- append-only trace de debug
- co the dung de recover `last_audit_seq`

## 11. `decisions.ndjson` va `adrs.ndjson`

La denormalized append-only stream rieng:

- `decisions.ndjson`: `{ timestamp, decision }`
- `adrs.ndjson`: `{ timestamp, adr }`

No khong phai source of truth duy nhat, vi `persistent_layer` van giu data tong hop.

## 12. `versions/version_index.json`

Shape:

```json
{
  "active_version_id": "v_4",
  "versions": [
    {
      "version_id": "v_0",
      "parent_version_id": null,
      "snapshot_version": 1,
      "trigger": "project_created",
      "trigger_node_id": "NODE_ROOT",
      "label": "Project initialized",
      "created_at": "...",
      "is_active": false
    }
  ]
}
```

### Tinh chat

- append-only
- co branch semantics qua `parent_version_id`
- `is_active` danh dau head hien tai

## 13. `versions/v_*.json`

Moi file la mot full snapshot cua mot version. Nghia la restore/preview de doc rat don gian, nhung dung luong luu tru tang theo kich thuoc snapshot.

## 14. `checkpoints/state/gate_<gate_id>_<snapshot_version>.json`

Duoc tao truoc moi gate run de rollback gate.

## 15. `checkpoints/runtime/runtime_*.json`

Chua runtime breadcrumb:

- action dang xay ra
- payload lien quan
- timestamp/checkpoint id

Dung cho debug va crash recovery, khong phai source of truth business.

## 16. `tx/pending_*.json`

La transaction journal:

```json
{
  "snapshot": { "...": "..." },
  "audit_events": [{ "...": "..." }]
}
```

Neu crash giua qua trinh commit:

- `load_snapshot()` se recover file nay
- append event con thieu neu can
- restore snapshot moi hon neu can
- emit marker `RECOVERED_FROM_TX`

## 17. SQLite checkpointer

Neu import duoc `langgraph.checkpoint.sqlite.SqliteSaver`, backend tao:

- `.langgraph_checkpoints.db`

File nay khong chua business snapshot chinh. No chi giu state cua LangGraph split flow.

## Data relationships quan trong

### Project -> Tree

- 1 project co 1 `tree_state`
- `NODE_ROOT` luon ton tai

### Node -> Node

- quan he parent/children duoc luu bang id
- `children_ids` la thu tu execution order

### Node -> Summary

- node close se co `node_summary_ref`
- summary duoc append vao `persistent_layer.node_summaries`

### Node -> GatePlan -> GateRuns

- node planned co `gate_plan`
- moi gate run append vao `gate_runs`

### Snapshot -> Audit

- `snapshot.last_audit_seq` tro vao event seq moi nhat da commit

### Snapshot -> Version

- version record tro den `snapshot_version` cua snapshot luc save version
- version snapshot la copy day du cua state tai thoi diem do

## Migration va compatibility

Schema version hien tai:

- `schema_version = "1"`

Compatibility behavior:

- missing fields duoc backfill khi `load_snapshot()`
- root naming duoc normalize thanh `short_title = "Root"`
- legacy project folder co the duoc rename theo slug ten project khi `Storage` init

## DB schema?

Neu hoi theo nghia "database schema" thi he thong hien tai **khong co DB schema domain**. Thay vao do:

- business schema = JSON snapshot + NDJSON event/file schema
- SQLite chi la checkpointer phu cho split graph
