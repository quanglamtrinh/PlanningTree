# 01. Scope

## Muc tieu cua bo tai lieu

Bo tai lieu nay mo ta he thong PlanningTreeCodex theo implementation hien tai trong repo, khong chi theo spec muc tieu. Muc dich la tra loi 4 cau hoi:

- He thong hien dang lam duoc gi.
- Nguoi dung di theo cac luong nao.
- Contract ky thuat giua frontend, backend, event stream va file storage dang la gi.
- Nhung diem nao dang lech spec, can bo, can doi, hoac can lam chat hon.

Tai lieu nay duoc tong hop tu:

- `backend/` va `frontend/` implementation hien tai
- `docs/ws-v1-spec.md`, `docs/runbook.md`, `docs/migration-notes.md`
- test backend/frontend co san

## Tong quan san pham

PlanningTreeCodex la mot local-first workflow kernel cho mo hinh user + coding agent. Thay vi giai quyet mot task lon trong mot chat thread dai, he thong bien task lon thanh mot cay node. Moi node co the:

- duoc tao thu cong
- duoc split thanh node con
- duoc plan gate
- duoc execute
- duoc close
- duoc rollback/restore theo version

He thong uu tien:

- chia nho pham vi
- giu audit trail append-only
- co snapshot hien tai de render nhanh
- co version history de preview/restore
- co realtime event qua SSE

## Ranh gioi he thong

### Trong scope hien tai

- Tao project tu root prompt va workspace root
- Quan ly tree node theo mo hinh root -> node con -> node chau
- Hai kieu split thuc su:
  - `walking_skeleton`
  - `slice`
- Hai kieu execute thuc su:
  - `plan_gates` + `run_gate`
  - `finish_node` chay truc tiep
- Realtime update qua SSE
- Version history + preview + restore
- Gate rollback theo checkpoint
- Mutation locking theo tung project
- Audit/event persistence tren filesystem
- Progressive context projection cho planner/worker

### Trong scope nhung chi moi o muc WS v1

- Single-user local profile
- File-based persistence
- Split co retry + drift check, nhung fallback deterministic rat manh
- Metrics va logging muc co ban
- LangGraph chi duoc dung cho split retry graph, khong phai workflow engine tong the

### Ngoai scope hien tai

- Multi-user va auth
- Permission model/tenant isolation
- Distributed locking
- Replay engine
- Real database cho business data
- Strong sandbox enforcement cho worker execution
- Fully typed OpenAPI schema
- Multi-gate phuc tap theo dung nghia planner execution pipeline

## Kien truc muc cao

### Backend

`FastAPI` trong `backend/main.py` khoi tao:

- `Storage`: file-based persistence
- `LockManager`: khoa mutation theo project
- `CodexAppClient`: giao tiep `codex app-server` qua stdio JSON-RPC
- `WorkerAdapter`: bridge giua orchestrator va planner/worker
- `Interpreter`: render summary sau execution
- `NodeTitlePlanner`: sinh short title cho node
- `Orchestrator`: business logic chinh
- `EventBroker`: pub/sub in-memory cho SSE
- `LangGraphRunner`: lop execution mong, quan ly lock/retry/heartbeat/publish event

### Frontend

Frontend la React + React Flow:

- `App.tsx` quan ly project list, snapshot, version preview, split/plan/run/rollback/reset
- `WorkflowGraph.tsx` render tree, collapse state, in-graph node detail, action menu
- `VersionNavigator.tsx` preview/restore version
- `BreadcrumbView.tsx` cho phep xem node theo ancestry path
- `sseManager.ts` quan ly ket noi EventSource va reconnect

### Persistence

Persistence business data khong dung DB quan he. He thong luu:

- `state.json`: current snapshot
- `audit.ndjson`: append-only event log
- `versions/version_index.json` + `versions/v_*.json`: version history
- `checkpoints/state/*.json`: gate rollback checkpoint
- `checkpoints/runtime/*.json`: runtime breadcrumbs
- `tx/pending_*.json`: transaction journal de recover neu crash

Ngoai ra co mot SQLite file `.langgraph_checkpoints.db` de luu checkpointer cho split graph khi package `langgraph.checkpoint.sqlite` co san.

## Tac nhan va trach nhiem

### User

- tao project
- chon node
- sua prompt node
- split node
- plan gate
- run gate
- finish node
- rollback/restore/reset

### Orchestrator

- source of truth cho node lifecycle
- split tree
- apply context delta
- phat hien sibling conflict
- invalidate plan khi `scope_shift`/`breaking`
- auto unlock sibling va auto close parent
- ghi event, checkpoint, version

### Worker/Planner

- planner: de xuat gate plan
- split planner: tao split payload va drift evaluation
- worker: tra envelope sau khi execute gate/finish task

### Frontend

- show snapshot va version tree
- goi API mutation
- nghe SSE
- preview live state va historical state

## Gia dinh van hanh

- Chay tren may local cua mot nguoi dung
- Workspace root phai la absolute path ton tai
- Moi project duoc materialize thanh mot project workspace root rieng, slug theo ten project
- Worker duoc ky vong thao tac tren workspace do
- He thong co the dung Codex App Server, nhung van co fallback deterministic trong nhieu nhanh split/plan

## Pham vi implementation thuc te vs pham vi spec

Co hai diem quan trong:

- Spec mo ta `finish` nhu mot flow co gate generation + user confirm + execute; implementation hien tai co them duong `finish_node` chay truc tiep, bo qua gate planning.
- He thong goi la `plan_gates`, nhung planner hien tai normalize ve mot gate duy nhat `GATE_01`. Nghia la "gate pipeline" thuc te dang la single-step execution model.

Hai diem nay anh huong truc tiep den feature list, user flow va phan change recommendations o cac file sau.
