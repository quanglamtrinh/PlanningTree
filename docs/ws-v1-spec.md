# Coding Agent Workflow - Project Overview (WS v1)

## Goal
Allow user + agent to take a big plan/task, split it into executable nodes, then execute incrementally with control.

Core value:
- User sees the whole plan tree before execution, can edit node prompts, and avoid overload.
- Agent works on narrow scope per node, with progressive context propagation to prevent context bloat.

## Mental Model
One big plan/task starts as a root node.

At each node, user chooses one mode:
- `walking_skeleton`
- `slice`
- `finish`

Each child node can be split again the same way, producing a tree of independent work units.
Execution is dependency-aware and orchestrator-driven.

## Node Model
Each node represents one work unit.

Required fields:
- `prompt`
- `planning_mode`: `walking_skeleton | slice | finish | null`
- `transition_type`: `DEEPEN | NEW_SCOPE`
- `status`
- `children_ids`
- `gates` (only for `finish` flow)
- `split_metadata` (optional planner metadata)
- `hierarchical_number` (string, root = "")
- `short_title` (string, root = "Root")

Walking Skeleton identity metadata:
- Epic/phase lineage is stored under `node.split_metadata.ws_identity`.
- Shape:
  - `epic_id: string`
  - `phase: "A" | "B" | "C" | "D" | "E" | null` (`null` for epic node itself)

UI expectations:
- Nodes are rendered in React Flow tree.
- User can select node, inspect prompt/status/options.
- User can choose mode per node.
- User can edit node prompt before execution.
- Graph display name is computed at render:
  - non-root: `{hierarchical_number} - {short_title}`
  - root: `{short_title}`
- Full path tooltip is computed on-the-fly, not persisted in snapshot.
- Collapse is UI-only session state (not persisted):
  - default collapsed: `locked`, `closed`
  - default expanded: `draft`, `planned`, `running`, `blocked`, `needs_replan`
  - manual toggle overrides default for current session
- Collapsed badge `+N` counts direct hidden children only (not nested descendants).
- If selection is hidden by collapse, UI selects nearest visible ancestor.
- Graph zoom allows deep overview (`minZoom=0.05`, `maxZoom=2.0`).

## Planning Modes
At each node, orchestrator recommends one mode; user may override without friction.

### Walking Skeleton
Use for large/unclear tasks where end-to-end communication must be proven first.

Split shape:
- Journey epics
- Each epic has phases:
  - Phase A: Fake/Walk
  - Phase B: Real/Connect
  - Phase C: Harden
  - Phase D: Refinement (optional)
  - Phase E: Polish (optional)

Constraints:
- Vertical path across layers.
- Definition of done includes UI state + contract + test.
- Avoid horizontal-only splits.

Transition: `DEEPEN`
- Keep same scope.
- Carry full context from prior phase + delta.

### Slice
Use when task can be split into sequential, mostly independent subtasks.

Split shape:
- Ordered subtask nodes (riskiest/uncertain first).

Transition: `NEW_SCOPE`
- Reset task context per node.
- Inject prior node summary + relevant decisions + delta.

Sibling awareness:
- Keep sibling contract snapshots.
- Detect and flag sibling conflicts early.

### Finish
Use when node is already small/clear enough to execute directly.

Execution shape:
- Agent generates gate sequence.
- User confirms/edits gate plan.
- Execute gates sequentially.
- Interpreter summarizes.
- User chooses accept or rollback to gate.

## Split Flow
1. User inputs big plan/task.
2. Root node is created.
3. Orchestrator recommends mode.
4. User confirms/overrides and can edit prompts.
5. Depending on mode:
   - `walking_skeleton`: create epics + phases, then execute by orchestrator order.
   - `slice`: create all subtask nodes, then execute by orchestrator order.
   - `finish`: generate/confirm gates, execute, summarize, accept/rollback.

## Public API (Creation-first)
- `POST /v1/projects`
  - Accepts either:
    - `{ name, workspace_root, root_prompt, root_context? }`
    - `{ name, workspace_root, original_intent, why }` (legacy-compatible)
- `PATCH /v1/projects/{project_id}/nodes/{node_id}`
  - Update node prompt before execution.
- `POST /v1/projects/{project_id}/nodes/{node_id}/split`
  - Split node by `mode=walking_skeleton|slice`.
  - Returns `created_node_ids`, `superseded_node_ids`, `split_source`, `split_revision`, `split_warnings`.

## WS-04 v5 Additions

### Node lifecycle
- Runtime statuses now include `locked`.
- Sequential execution rules:
  - Split children start as: first `draft`, remaining `locked`.
  - Closing a node unlocks the next locked sibling.
  - Parent auto-closes when all active children are closed (except root).

### Walking Skeleton topology
- WS split uses dynamic topology in real mode:
  - epic count: `1..3`
  - phase count per epic: `2..5` (`A..E`)
- Deterministic fallback keeps fixed topology:
  - `2` epic siblings
  - each epic has `3` phase siblings (`A/B/C`)

## WS-05 v4.2 Additions

### Real split with drift guard
- Real split runs two Codex calls per attempt:
  - generation call
  - drift-evaluation call
- Retry loop is internal (`3` attempts total):
  - `standard` -> `guided` -> `strict`
- No user prompt in retry loop.
- If drift persists after retries:
  - `split_source=fallback_drift_exhausted`
  - deterministic fallback payload is applied.

### Drift criteria
- Common criteria:
  - `scope_containment`
  - `root_relevance`
  - `no_phantom_concepts`
- WS-specific criteria:
  - `epic_scope_separation`
  - `phase_lifecycle_coherence`
- Slice-specific criteria:
  - `sequential_logic`
  - `no_overlap`
  - `coverage`

### Split diagnostics
- Split metadata stores `drift_diagnostics` for the latest split:
  - `total_attempts`
  - `drift_retry_count`
  - `last_failed_criteria`
  - `last_drift_reasons`
  - `parent_chain_depth`
  - `parent_chain_truncated`
  - `failure_stage`
- Diagnostics are overwritten per split revision.
- Historical diagnostics are available via version history snapshots.

### Versioned restore
- Version history is append-only and branching via `parent_version_id`.
- `v_0` is created at project initialization.
- Restore flow creates a new version (`trigger=rollback_restore`) from the selected version as parent.
- New endpoints:
  - `GET /v1/projects/{project_id}/versions`
  - `GET /v1/projects/{project_id}/versions/{version_id}/snapshot`
  - `POST /v1/projects/{project_id}/versions/{version_id}/restore`

### Mutation locking
- All mutating operations are serialized per project.
- Lock conflict response (`409`) includes:
  - `reason=mutation_in_progress`
  - `blocking_action`
  - `blocking_node_id`
  - `retry_hint`

## Creation vs Execution
Creation and execution are separated.

Creation:
- Split creates all child nodes immediately.
- User can inspect/edit full tree before running.
- User can re-split a node with another mode.

Execution:
- One node executes at a time.
- Order is orchestrator-decided by dependency/risk.
- Next node starts only after prior node is done.
- Context updates after each done node.

## Progressive Context
Worker gets projected task context, not raw snapshot.

Typical projected fields:
- `original_intent` (immutable anchor)
- `node_prompt`
- `scope_fence`
- `relevant_decisions`
- `active_assumptions`
- `prior_summaries`

Walking Skeleton planning context also carries:
- `prior_phase_summaries` (for DEEPEN continuity), entries shaped as:
  - `node_id`
  - `epic_id`
  - `phase`
  - `goal_achieved`
  - `surfaces_proved` (defaults to `[]` for legacy summaries)

When node finishes, create node summary:
- `goal_achieved`
- decision refs
- artifacts
- unresolved open questions
- unverified assumptions

Propagation:
- `DEEPEN`: keep full context, no reset.
- `NEW_SCOPE`: reset scope, inject summary + relevant decisions.

## Agents
- `Orchestrator` (SSOT): split, state transitions, execution order, context projection, delta apply.
- `Worker`: execute node/gate within scope fence, return standard envelope.
- `Interpreter`: pure snapshot/audit to user summary.
- `ADR Extractor` (optional): off by default in WS v1.

## Standard Envelope
```yaml
status: PASS | FAIL | NEEDS_USER | BLOCKED
messages_for_user: []
artifacts:
  - { type: file|contract|summary|test|diff, ref: "...", version: "...", quality: mock|stub|real }
context_delta:
  decisions: []
  adrs: []
  open_questions: []
  contract_patch:
    patch_type: additive|clarification|tightening|breaking|scope_shift
    details: "..."
  facts: []
  assumptions: []
metrics: { latency_ms?: ..., tokens?: ... }
```

Status handling:
- `PASS` -> apply delta -> continue
- `FAIL` -> escalate to user decision
- `NEEDS_USER` -> interpreter -> user decision -> resume
- `BLOCKED` -> classify/escalate
- `scope_shift` -> re-evaluate siblings, invalidate impacted plans, require reconfirmation

## Tree State
```yaml
node_registry:
  - id: node_001
    prompt: "..."
    parent_id: root
    children_ids: []
    transition_type: DEEPEN | NEW_SCOPE
    planning_mode: walking_skeleton | slice | finish
    status: draft | planned | running | blocked | needs_replan | closed
    depth: 1
    execution_order: 1
    gates: []

current_node_id: node_002
current_gate_id: gate_003
```

## Storage Model
- `state.json`: current snapshot read model
- `audit.ndjson`: append-only trace
- `checkpoints/`: rollback snapshots
- `tx/`: in-flight commit journal

Canonical audit events:
- `NODE_CREATED`, `NODE_UPDATED`, `NODE_SUPERSEDED`, `NODE_SPLIT`, `NODE_STARTED`, `NODE_CLOSED`
- `GATE_STARTED`, `GATE_RECORDED`
- `DELTA_APPLIED`, `CONTRACT_VERSIONED`, `DECISION_APPENDED`
- `GATE_RUN_ARCHIVED`

## WS v1 Scope
In scope:
- Root node from user prompt
- Walking Skeleton split
- Slice split
- Finish + gate execution
- Prompt edit before execution
- Progressive context + node summary propagation
- Sibling conflict detection
- Rollback to gate
- SSE realtime updates
- Single-user local profile

Out of scope:
- Complexity auto-routing
- Multi-user/auth
- ADR extractor (full mode)
- Replay engine
- Distributed lock
