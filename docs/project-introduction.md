# PlanningTreeCodex: Simple Project Introduction

## What is this project?

PlanningTreeCodex is a local-first tool that helps a user and a coding agent work on big tasks in a clear, step-by-step way.

Instead of doing everything in one long chat, the project turns one big goal into a tree of smaller nodes.  
Each node is a work unit that can be planned, executed, tracked, and reviewed.

## Why this project exists

Large coding tasks often fail because:

- scope is too big
- context becomes messy
- progress is hard to track
- rollback is painful

PlanningTreeCodex solves this by:

- splitting work into smaller nodes
- running nodes in a controlled order
- keeping an audit trail of every important action
- supporting version restore when needed

## Core ideas

### 1. Everything starts from a root prompt

You create a project with one root intent (the big goal).

### 2. Work is organized as a tree

Each node is a task. A node can create child nodes by using a planning mode.

### 3. Three planning modes

- `walking_skeleton`: build a thin end-to-end path first, then improve
- `slice`: split into sequential subtasks
- `finish`: execute directly when the task is already small and clear

### 4. Execution is controlled by an orchestrator

The orchestrator decides what runs next, applies updates, and keeps state consistent.

### 5. Context is progressive

Workers do not receive the whole world each time. They receive focused context for the current node, plus important summaries from previous work.

## High-level architecture

- `backend/`
  - FastAPI API
  - orchestrator and workflow logic
  - storage, migration, version restore, locking
- `frontend/`
  - React + React Flow UI
  - tree visualization and node interaction
  - SSE event updates
- `docs/`
  - product behavior spec
  - runbook and migration notes

## Typical workflow

1. Create project from root prompt.
2. Select a node and choose a mode (`walking_skeleton`, `slice`, or `finish`).
3. Split node (if needed) and review generated children.
4. Edit node prompt before execution (optional).
5. Run execution in orchestrator order.
6. Review summaries, decisions, and artifacts.
7. If needed, restore from a previous version.

## Concrete example: split one large plan

Goal from user:

"Build a complete comment system for tasks (create, edit, delete, view history), with UI + API + tests."

### Step 1: Create root node

- Root node prompt = the full goal above.

### Step 2: Choose planning mode

- Choose `walking_skeleton` because scope is large and touches many layers.

### Step 3: First split (large to medium)

The root is split into epics.  
In real mode, each epic can have 2-5 phases (A-E).  
In this example, each epic has three phases (A/B/C):

- Epic 1: Comment creation and display
  - Phase A: Fake end-to-end flow (UI click -> mocked API -> visible comment in UI)
  - Phase B: Real API + real storage connection
  - Phase C: Harden with validation, errors, and tests
- Epic 2: Comment edit/delete and history
  - Phase A: Fake end-to-end flow for edit/delete/history
  - Phase B: Real API + persistence + permission checks
  - Phase C: Harden with edge cases, rollback safety, and tests

At this point, user can review all nodes before execution starts.

### Step 4: Optional second split (medium to small)

Suppose `Epic 1 - Phase B` is still too big.  
User can split that node again with `slice`:

- Create DB model and migration
- Add API endpoints
- Connect frontend to real endpoints
- Add integration tests

Now execution nodes are smaller and easier to control.

### Step 5: Execution order

- Orchestrator starts the first runnable node.
- Later sibling nodes stay `locked` until previous required nodes are `closed`.
- After each node is done, summary + decisions are saved and passed forward as focused context.

### Step 6: If something goes wrong

- If a node fails or causes a bad change, user can restore from a previous version.
- Work continues from restored state without losing full audit history.

This is the main idea: large goal -> clear tree -> controlled execution -> safe recovery.

## Node lifecycle (simple view)

Common statuses:

- `draft`
- `planned`
- `running`
- `blocked`
- `needs_replan`
- `locked`
- `closed`

In sequential flows, later sibling nodes can stay `locked` until earlier ones are `closed`.

## Data and safety model

Project data is local-first and file-based:

- `state.json`: current snapshot
- `audit.ndjson`: append-only event history
- `versions/`: version timeline and snapshots

This design helps debugging, traceability, and rollback safety.

## Current status and roadmap

### Current status (as of WS v1)

The project is already in a usable WS v1 stage for local single-user workflows.

Main parts that are implemented:

- Tree planning with `walking_skeleton`, `slice`, and `finish`
- Node edit before execution
- Sequential orchestration with `locked` lifecycle
- Progressive context propagation
- Conflict/replan handling
- Version history + restore API
- Mutation locking and SSE updates

### What is not implemented yet

These items are intentionally out of WS v1 scope:

- Complexity auto-routing
- Multi-user/auth
- ADR extractor in full mode
- Replay engine
- Distributed lock

### Suggested roadmap (next phases)

1. WS v1 hardening
   - Improve UX polish, observability, and reliability checks.
2. WS v2 collaboration and replay
   - Add replay engine and stronger multi-session workflows.
3. WS v3 team-scale operation
   - Add multi-user/auth and distributed lock model.

## Step-by-step project plan (with recommended options)

Use this template when planning a new big milestone.

### Step 1: Define one milestone goal

Example:
- "Ship WS v2 collaboration + replay in a safe local-first way."

### Step 2: Choose planning mode for the root

Options:
- `walking_skeleton` (Recommended): use when work is cross-layer (API + UI + storage) and still uncertain.
- `slice`: use when work is already clear and can be done as ordered subtasks.
- `finish`: use only when the node is already small and executable now.

### Step 3: If using `walking_skeleton`, split to epics and phases

Recommended split:
- Epic 1: Replay foundation
  - Phase A: Fake replay flow end-to-end
  - Phase B: Real replay storage + restore linkage
  - Phase C: Harden with failure tests and performance checks
- Epic 2: Collaboration foundation
  - Phase A: Fake shared-session flow in UI
  - Phase B: Real session state + conflict handling
  - Phase C: Harden with permission and recovery tests

### Step 4: Re-split large phase nodes with `slice`

If a phase is still too large, split it into smaller subtasks:
- Contract/API update
- Backend implementation
- Frontend integration
- Integration and regression tests

### Step 5: Execute in strict order

- Let orchestrator run one node at a time.
- Keep later siblings `locked` until earlier required nodes are `closed`.
- After each node, review summary, decisions, and artifacts before continuing.

### Step 6: Use `finish` for small tail work

For small remaining tasks (docs polish, minor refactor, one endpoint fix):
- choose `finish`
- generate gates
- execute and verify quickly

### Step 7: Stabilize and release

Before calling a milestone done:
- run backend unit + integration tests
- run frontend unit + E2E smoke
- perform one restore drill from version history
- update runbook and migration notes

## How to run locally

Quick options:

- backend only: `powershell -ExecutionPolicy Bypass -File .\scripts\start-backend.ps1`
- frontend only: `powershell -ExecutionPolicy Bypass -File .\scripts\start-frontend.ps1`
- both (PowerShell helper): `powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1`
- cross-platform helper: `python scripts/dev.py`

More details: see `docs/runbook.md`.

## Important APIs 

- `POST /v1/projects`
- `PATCH /v1/projects/{project_id}/nodes/{node_id}`
- `POST /v1/projects/{project_id}/nodes/{node_id}/split`
- `GET /v1/projects/{project_id}/versions`
- `POST /v1/projects/{project_id}/versions/{version_id}/restore`
