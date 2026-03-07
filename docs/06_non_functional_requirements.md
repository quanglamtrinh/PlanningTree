# 06. Non-Functional Requirements

## 1. Runtime va deployment assumptions

He thong duoc thiet ke cho:

- local-first
- single-user
- mot backend process
- mot frontend session hoac mot vai session cung may
- filesystem local co quyen doc/ghi day du

Khong co yeu cau:

- HA
- multi-region
- cluster
- distributed coordination

## 2. Performance

### Muc tieu thuc te tu implementation

- snapshot read nhanh bang `state.json` duy nhat
- audit append theo NDJSON, khong can rewrite toan bo file
- split/plan co timeout ro rang:
  - `PLANNINGTREE_PLAN_TIMEOUT_SEC`, mac dinh `60`
  - `PLANNINGTREE_SPLIT_TIMEOUT_SEC`, mac dinh `120`
  - `PLANNINGTREE_NODE_TITLE_TIMEOUT_SEC`, mac dinh `20`
- retry gate chi toi da 3 lan
- reconnect SSE voi exponential-ish backoff

### Gioi hanh vi hien tai

- frontend refresh full snapshot sau moi event
- frontend refresh version index sau snapshot/event
- version snapshots la full copy
- rollback restore doc full checkpoint/snapshot file
- `iter_audit_since()` doc tu dau file audit va filter theo `seq`

Dieu nay co nghia:

- phu hop project nho va vua
- se giam hieu nang khi:
  - `audit.ndjson` rat lon
  - version count lon
  - `node_registry` lon
  - co nhieu SSE event trong thoi gian ngan

### Chi so/nguyen tac nen giu

- thoi gian split/plan phai ton tai timeout va fallback
- UI phai co kha nang reconnect khong mat live state
- mutation lock phai dam bao 1 mutation/project tai 1 thoi diem
- rollback phai hoat dong khong yeu cau rebuild toan bo audit

## 3. Reliability va recoverability

### Co che dang co

- atomic-ish commit qua `tx/pending_*.json`
- append event truoc, write snapshot sau, xoa tx file cuoi cung
- recover pending tx khi `load_snapshot()`
- reconcile `last_audit_seq` neu state va audit lech
- migration backup/restore
- stale lock reclaim
- gate checkpoint rollback
- version restore branching

### Yeu cau reliability ngam

- he thong khong duoc lam mat current snapshot khi crash giua commit
- audit log khong duoc mat event da append
- rollback phai dua tree ve trang thai hop le (`draft/locked/planned`)
- restore version khong duoc de node `running` ton tai sau restore

### Diem canh bao

- lock manager dua tren file `.gate.lock` va heartbeat file write, chua co fs-level advisory lock phuc tap
- `EventBroker` la in-memory, restart process se mat live subscribers
- metrics counters reset khi restart

## 4. Security

### Hien trang

- khong co auth
- khong co permission model
- CORS `allow_origins=["*"]`
- worker execution qua Codex App Server duoc goi voi:
  - `approvalPolicy = "never"`
  - `sandboxPolicy = dangerFullAccess`
- API key duoc doc tu `OPENAI_API_KEY`

### Scope fence hien tai

He thong co `current_scope_fence` voi:

- `allowed_paths`
- `forbidden_paths`

Nhung:

- enforcement chu yeu la logic/prompt-level
- helper `is_path_allowed()` ton tai nhung khong duoc dung de chan worker write/read trong runtime chinh
- `run_gate` khong truyen `cwd` cho worker gate mode
- `finish_task` co truyen `cwd`, nhung van la `dangerFullAccess`

### Security requirement nen hieu dung

Implementation hien tai chi an toan neu:

- backend khong bi expose ra network cong khai
- nguoi dung tin backend va worker
- workspace la may local duoc tin cay

Neu dua len environment nhieu nguoi dung hoac expose cong khai thi can:

- authn/authz
- CORS whitelist
- sandbox enforcement that su
- path allowlist server-side
- audit security / secrets policy

## 5. Scaling

### Scale hien tai

Phu hop:

- it project
- it user
- it event concurrent
- mot process backend

### Nut co chai se gap som

- `EventBroker` la in-memory, khong chia se giua process
- `LockManager` la file-based local lock, khong phai distributed lock
- full snapshot refresh o frontend sau moi SSE event
- `audit.ndjson` va version snapshot tang linearly
- `gate_runs` duoc trim sau 100 completed run, nhung version snapshots van co the lon

### Requirement cho phase tiep theo neu muon scale

- chuyen event transport sang persisted queue hoac websocket hub co replay cursor
- index audit theo seq thay vi scan file
- delta-driven UI state update
- chunked hoac incremental version storage
- distributed locking neu co nhieu backend instance

## 6. Logging va observability

### Dang co

- Python logging `INFO`
- loggers theo module
- in-memory counters qua `/v1/metrics`
- runtime checkpoints theo action
- audit events append-only
- worker health endpoint voi optional probe

### Chua co

- structured logging co correlation id end-to-end
- tracing
- persistent metrics backend
- alerting
- dashboard
- log retention/chinh sach scrub secrets

### Yeu cau toi thieu de van hanh an toan

- moi mutation quan trong phai co event audit
- moi retry phai co marker event
- lock reclaim phai co marker event
- migration failure phai co marker event
- rollback/restore/reset phai tao version va event

## 7. Data retention

### Dang co

- `gate_runs` inline retention: giu 100 completed run moi nhat
- phan cu archive vao `gate_runs_archive.ndjson`
- version history hien tai khong co retention policy
- audit history hien tai khong co retention policy

### He qua

- audit va versions co the lon dan vo han
- local disk growth la concern that su neu project duoc dung lau

## 8. Compatibility va migrations

### Hien trang

- schema version la `"1"`
- normalize legacy snapshot on read
- folder rename legacy project theo slug ten project
- migration failure se backup/restore

### Yeu cau compatibility

- khong de project vao trang thai read-only dead-end sau migration fail
- schema moi hon current app phai fail som va ro rang

## 9. Testing expectations

### Test assets dang co

- backend unit tests
- backend integration tests
- frontend unit tests
- frontend Playwright E2E

### Quan sat tu lan kiem tra hien tai

Chay `python -m unittest discover -s backend/tests -p "test_*.py"` trong environment Windows agent hien tai cho ra nhieu loi, phan lon lien quan `PermissionError` quanh `%TEMP%` khi tao/xoa temporary directory. Dieu nay cho thay:

- suite co do nhay cam moi truong kha cao
- pass/fail local chua du de khang dinh production health
- can co test harness on dinh hon cho Windows/sandbox

## 10. UX responsiveness

Frontend co mot so co che de giu trai nghiem chap nhan duoc:

- optimistic-ish local disabled states (`Planning...`, `Running...`, `Saving...`)
- preview mode disable mutations
- collapse state va theme duoc luu `localStorage`
- reconnect SSE tu dong

Nhung responsiveness bi han che boi:

- moi event deu keo theo full refetch
- action logs duoc collect nhung khong hien thi
- reconfirmation queue backend co, UI chua render
