# 04. API Contracts

## Nguyen tac chung

- Transport chinh: HTTP JSON
- Realtime transport: Server-Sent Events (SSE)
- Data format chinh: `application/json`
- API base mac dinh tren frontend: `http://localhost:8000`
- Prefix REST: `/v1`

## Error model chung

REST endpoints hien tai khong dung Pydantic request/response models day du. Contract duoc ap dat bang code tay va convention:

- `400`: invalid input
- `404`: project/node/version khong ton tai
- `409`: conflict do mutation lock hoac split conflict
- `422`: envelope khong hop le

### 409 detail shape: mutation lock

```json
{
  "reason": "mutation_in_progress",
  "blocking_action": "run_gate",
  "blocking_node_id": "NODE_xxx",
  "retry_hint": "wait_completion",
  "running_gate_id": "GATE_01"
}
```

### 409 detail shape: re-split bi chan boi running descendant

```json
{
  "reason": "resplit_blocked_running_descendant",
  "blocking_child_ids": ["NODE_child_1", "NODE_child_2"]
}
```

## REST endpoints

## 1. `POST /v1/projects`

### Request

```json
{
  "name": "WS v1 Demo",
  "workspace_root": "C:/abs/path/to/workspace",
  "root_prompt": "Build checkout flow",
  "root_context": {}
}
```

Ho tro legacy:

```json
{
  "name": "WS v1 Demo",
  "workspace_root": "C:/abs/path/to/workspace",
  "original_intent": "Build checkout flow",
  "why": "Milestone rationale"
}
```

### Response

```json
{
  "project_id": "proj_xxxxxxxxxx"
}
```

### Rang buoc

- `workspace_root` phai ton tai
- `workspace_root` phai la absolute path
- can co `root_prompt` hoac `original_intent`

## 2. `GET /v1/projects`

### Response

```json
{
  "projects": [
    {
      "project_id": "proj_x",
      "name": "Demo",
      "folder_name": "demo",
      "workspace_root": "C:/repo",
      "snapshot_version": 12,
      "last_audit_seq": 48,
      "current_node_id": "NODE_ROOT",
      "current_gate_id": null
    }
  ]
}
```

## 3. `GET /v1/projects/{project_id}/snapshot`

### Response shape

Tra ve nguyen snapshot JSON. Cac field can user/service consumer quan tam:

```json
{
  "schema_version": "1",
  "snapshot_version": 12,
  "last_audit_seq": 48,
  "project": {
    "id": "proj_x",
    "name": "Demo",
    "workspace_root": "C:/repo/demo",
    "workspace_base_root": "C:/repo",
    "created_at": "2026-03-06T00:00:00+00:00",
    "why": "..."
  },
  "persistent_layer": {},
  "working_layer": {},
  "tree_state": {},
  "gate_runs": []
}
```

## 4. `POST /v1/projects/{project_id}/nodes`

### Request

```json
{
  "parent_id": "NODE_ROOT",
  "node_type": "task",
  "goal_parse": {
    "what": "Implement API",
    "why": "Manual add"
  },
  "transition_type": "DEEPEN",
  "planning_mode": "finish"
}
```

### Response

```json
{
  "node_id": "NODE_x",
  "version_id": "v_3",
  "snapshot": { "...": "..." },
  "events": [{ "...": "..." }]
}
```

## 5. `PATCH /v1/projects/{project_id}/nodes/{node_id}`

### Request

```json
{
  "prompt": "Updated node prompt"
}
```

### Response

```json
{
  "node_id": "NODE_x",
  "snapshot": { "...": "..." },
  "events": [{ "...": "..." }]
}
```

## 6. `POST /v1/projects/{project_id}/nodes/{node_id}/split`

### Request

```json
{
  "mode": "walking_skeleton",
  "prompt_override": "Optional override prompt",
  "confirmed": false
}
```

### Response

```json
{
  "node_id": "NODE_x",
  "created_node_ids": ["NODE_1", "NODE_2"],
  "superseded_node_ids": [],
  "mode": "walking_skeleton",
  "split_source": "real",
  "split_revision": 2,
  "split_result": { "...": "..." },
  "split_warnings": [
    {
      "code": "drift_detected_retry_1",
      "message": "Split drift detected; retrying with stricter prompt (attempt 2).",
      "recoverable": true,
      "action_hint": "retry_real_split"
    }
  ],
  "version_id": "v_4",
  "snapshot_version": 15,
  "last_audit_seq": 60,
  "snapshot": { "...": "..." },
  "events": [{ "...": "..." }]
}
```

### `split_source` co the la

- `real`
- `fallback_timeout`
- `fallback_parse`
- `fallback_schema`
- `fallback_error`
- `fallback_drift_exhausted`

## 7. `POST /v1/projects/{project_id}/nodes/{node_id}/plan-gates`

### Request

Body hien tai co the la `{}`.

### Response

```json
{
  "node_id": "NODE_x",
  "gate_plan": [
    {
      "gate_id": "GATE_01",
      "title": "Implement current task slice",
      "status": "planned"
    }
  ],
  "planning_source": "real",
  "planning_warnings": [],
  "resolved_reconfirmation_ids": [],
  "snapshot": { "...": "..." },
  "events": [{ "...": "..." }]
}
```

### Luu y contract

- Dung ten plural, nhung implementation normalize ve 1 gate.

## 8. `POST /v1/projects/{project_id}/nodes/{node_id}/gates/{gate_id}/run`

### Headers

```http
Idempotency-Key: idem-123
```

### Body

Khong can body.

### Response

```json
{
  "run_id": "run_x",
  "deduplicated": false,
  "gate_status": "PASS",
  "blocker_type": null,
  "retryable": false,
  "requires_replan": false,
  "impacted_node_ids": [],
  "summary": "Gate completed. GATE_01 status: PASS",
  "snapshot_version": 21,
  "last_audit_seq": 88,
  "execution_thread_id": "thread_x",
  "messages_for_user": [],
  "events": [{ "...": "..." }]
}
```

### Dedup response

```json
{
  "run_id": "run_x",
  "deduplicated": true,
  "gate_status": "PASS",
  "requires_replan": false,
  "impacted_node_ids": [],
  "snapshot_version": 21,
  "last_audit_seq": 88,
  "execution_thread_id": null,
  "events": []
}
```

## 9. `POST /v1/projects/{project_id}/nodes/{node_id}/finish`

### Request

```json
{
  "prompt_override": "Optional override"
}
```

### Response

```json
{
  "node_id": "NODE_x",
  "planned_now": false,
  "planning_source": "direct_finish",
  "planning_warnings": [],
  "resolved_reconfirmation_ids": [],
  "gate_id": null,
  "run_id": "run_x",
  "gate_status": "PASS",
  "blocker_type": null,
  "retryable": false,
  "requires_replan": false,
  "impacted_node_ids": [],
  "execution_thread_id": "thread_x",
  "closed": true,
  "final_node_status": "closed",
  "next_node_id": "NODE_next",
  "node_summary": { "...": "..." },
  "version_id": "v_7",
  "snapshot_version": 25,
  "last_audit_seq": 102,
  "messages_for_user": [],
  "events": [{ "...": "..." }]
}
```

### Luu y contract

- `finish` khong yeu cau `plan_gates` truoc.
- `gate_id` hien tai luon `null`.

## 10. `POST /v1/projects/{project_id}/nodes/{node_id}/close`

### Response

```json
{
  "node_summary": { "...": "..." },
  "next_node_id": "NODE_next",
  "version_id": "v_8",
  "snapshot": { "...": "..." },
  "events": [{ "...": "..." }]
}
```

### Ghi chu

- Endpoint ton tai o backend.
- Frontend chinh hien tai khong su dung flow nay truc tiep.

## 11. `POST /v1/projects/{project_id}/actions/rollback`

### Request

```json
{
  "target_gate_id": "GATE_01"
}
```

### Response

```json
{
  "target_gate_id": "GATE_01",
  "version_id": "v_9",
  "snapshot_version": 30,
  "last_audit_seq": 120,
  "reconcile_changes_count": 2,
  "events": [{ "...": "..." }]
}
```

## 12. `POST /v1/projects/{project_id}/actions/reset`

### Response

```json
{
  "project_id": "proj_x",
  "version_id": "v_10",
  "snapshot_version": 31,
  "last_audit_seq": 121,
  "events": [{ "...": "..." }]
}
```

## 13. `GET /v1/projects/{project_id}/versions`

### Response

```json
{
  "active_version_id": "v_3",
  "versions": [
    {
      "version_id": "v_0",
      "parent_version_id": null,
      "snapshot_version": 1,
      "trigger": "project_created",
      "trigger_node_id": "NODE_ROOT",
      "label": "Project initialized",
      "created_at": "2026-03-06T00:00:00+00:00",
      "is_active": false
    }
  ]
}
```

## 14. `GET /v1/projects/{project_id}/versions/{version_id}/snapshot`

Tra ve snapshot JSON cua version duoc chon.

## 15. `POST /v1/projects/{project_id}/versions/{version_id}/restore`

### Response

```json
{
  "restored_from_version_id": "v_0",
  "new_active_version_id": "v_11",
  "parent_version_id": "v_0",
  "snapshot_version": 40,
  "reconcile_changes_count": 1,
  "events": [{ "...": "..." }],
  "snapshot": { "...": "..." }
}
```

## 16. `GET /v1/metrics`

### Response

```json
{
  "gate_run_total": 12,
  "gate_retry_total": 3,
  "rollback_total": 1
}
```

### Ghi chu

- chi la in-memory counters
- reset khi process restart

## 17. `GET /v1/worker-health`

### Query

- `probe=true|false`

### Response

```json
{
  "split_worker": {
    "worker_class": "WorkerAdapter",
    "execution_path": "Orchestrator.split_node -> WorkerAdapter.split_node -> split_graph -> CodexAppClient.send_prompt -> StdioTransport -> codex app-server",
    "planner_class": "RealSplitPlanner",
    "client_class": "CodexAppClient",
    "transport_class": "StdioTransport",
    "client_started": true,
    "client_alive": true,
    "probe_ok": true
  }
}
```

## SSE contract

## Endpoint

`GET /v1/projects/{project_id}/events?from_seq={n}`

## Client cursor

- neu co `from_seq`, backend uu tien gia tri nay
- neu khong, backend doc `Last-Event-ID`
- neu khong parse duoc thi fallback `0`

## Wire format

Backend stream theo SSE:

```text
id: 42
event: message
data: {"seq":42,"event_id":"evt_x","type":"NODE_SPLIT", ...}
```

Heartbeat:

```text
: heartbeat
```

## Event envelope shape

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
  "gate_id": "GATE_01"
}
```

## Event types dang duoc emit trong implementation

- `NODE_CREATED`
- `NODE_UPDATED`
- `NODE_SUPERSEDED`
- `NODE_SPLIT`
- `NODE_STARTED`
- `PLAN_RECONFIRMED`
- `PLAN_INVALIDATED`
- `SIBLING_CONFLICT_DETECTED`
- `FINISH_TASK_STARTED`
- `FINISH_TASK_RECORDED`
- `GATE_STARTED`
- `GATE_RECORDED`
- `DELTA_APPLIED`
- `CONTRACT_VERSIONED`
- `DECISION_APPENDED`
- `BLOCKER_CLASSIFIED`
- `RETRY_ATTEMPT`
- `GATE_RUN_ARCHIVED`
- `NODE_UNLOCKED`
- `NODE_CLOSED`
- `NODE_AUTO_CLOSED`
- `NODE_SUMMARY_PROPAGATED`
- `VERSION_CREATED`
- `VERSION_RESTORED`
- `LOCK_RECLAIMED`
- `RECOVERED_FROM_TX`
- `AUDIT_RECONCILED`
- `MIGRATION_FAILED`
- `MIGRATION_RESTORED`
- `SPLIT_PROGRESS`

## Frontend contracts

Frontend TypeScript contracts dang model hoa:

- `ProjectSummary`
- `Snapshot`
- `NodeRecord`
- `VersionIndex`
- `AuditEvent`
- `SplitWarning`
- `PendingPlanReconfirmation`
- `DeferredReplanNode`

Nhung contracts nay duoc map truc tiep tu JSON backend, khong co codegen schema.
