# 07. Known Issues And Changes

## Cach doc file nay

- "Issue" = diem yeu/lech contract dang ton tai trong implementation hien tai.
- "Tac dong" = vi sao no quan trong.
- "De xuat" = huong bo/doi/sua.

## 1. Hai execution model dang chong len nhau

### Issue

He thong co ca:

- `plan_gates` + `run_gate`
- `finish_node` chay truc tiep

Spec mo ta `finish` nhu mot gate-based flow, nhung implementation lai co them duong direct finish bo qua gate planning.

### Tac dong

- user de nham lan giua "Run Gate" va "Finish Task"
- docs/spec de drift
- business logic close/retry/version co hai nhanh khac nhau

### De xuat

Chon mot trong 2 huong:

- Hoac bo direct finish, ep tat ca di qua gate flow.
- Hoac chinh spec/API/UI de `finish` tro thanh first-class direct execution mode, con `run_gate` chi dung cho advanced/manual execution.

## 2. `plan_gates` thuc te chi la single-gate system

### Issue

`WorkerAdapter` va `CodexPlanner` normalize gate plan ve mot gate duy nhat `GATE_01`.

### Tac dong

- ten API/UI dang noi qua nang luc that
- khong co true multi-step execution planning
- mo rong sau nay se kho vi contract da duoc dat ten plural nhung hanh vi singular

### De xuat

- Neu giu WS v1 gon: doi ngon ngu sang `plan_step`/`run_step` hoac ghi ro "single-gate".
- Neu muon giu ten hien tai: implement multi-gate that su va them state machine cho tung gate.

## 3. Scope fence chua duoc enforce that su

### Issue

`current_scope_fence` chu yeu duoc dua vao prompt/context. `is_path_allowed()` ton tai nhung khong duoc su dung de chan runtime. Worker con chay voi `dangerFullAccess`.

### Tac dong

- boundary an toan filesystem la mem
- agent co the thao tac ngoai scope du kien neu prompt/worker sai
- rui ro rat lon neu backend bi expose sai moi truong

### De xuat

- enforce path allowlist server-side
- truyen `cwd` va sandbox policy han che cho ca gate mode
- validate artifact paths va file writes bang code, khong chi bang prompt

## 4. Security posture chi phu hop local trusted use

### Issue

- khong auth
- CORS mo toan bo
- worker full-access
- khong co secret scrubbing/tenant isolation

### Tac dong

- khong an toan neu publish len LAN/Internet
- kho dua vao environment team-shared

### De xuat

- ghi ro "local trusted only" trong docs/runbook
- neu co y dinh mo rong: them auth, CORS whitelist, permission model, secure worker sandbox

## 5. UI cho reconfirmation dang thieu mot man hinh thuc su

### Issue

Backend co:

- `pending_plan_reconfirmations`
- `deferred_replan_nodes`
- `PLAN_RECONFIRMED`

Frontend co component `ReconfirmationPanel`, nhung `App.tsx` khong render no.

### Tac dong

- user khong co dashboard ro rang de xu ly node `needs_replan`
- feature conflict/replan ton tai o backend nhung UX bi dut doan

### De xuat

- mount `ReconfirmationPanel` vao shell chinh
- them deep link tu event/error banner sang impacted nodes
- show pending/resolved history ro rang

## 6. Action logs dang bi thu vao state nhung khong hien thi

### Issue

`App.tsx` co `logs` va `appendLog()`, nhung khong render khu vuc log.

### Tac dong

- mat di mot kenh debug UX quan trong
- user khong thay ket qua raw cua split/run/rollback

### De xuat

- hoac render panel logs
- hoac xoa state nay neu khong muon ho tro

## 7. Contract event bi lech giua registry va runtime

### Issue

`backend/models.py` khai bao `ALLOWED_EVENT_TYPES`, nhung runtime emit them `FINISH_TASK_STARTED` va `FINISH_TASK_RECORDED` ngoai registry nay.

### Tac dong

- event contract khong con mot nguon su that
- de gay bug khi ai do bat dau validate event type theo registry

### De xuat

- tao event registry trung tam va dung no cho:
  - emit
  - docs
  - tests
  - validation

## 8. Version labels dang co bug semantic cho create node

### Issue

`create_node()` sau khi commit version lai goi `_record_version(... trigger="update_node_prompt")`.

### Tac dong

- history labels sai nghia
- kho audit version timeline

### De xuat

- them trigger `create_node`
- sua label mapping cho dung nghiep vu

## 9. Frontend refresh model qua nang

### Issue

Khi nhan moi SSE event, frontend:

- apply event vao `wsState`
- fetch lai full snapshot
- fetch lai version index

### Tac dong

- ton request/IO khong can thiet
- khong scale tot khi event nhieu
- event stream dang duoc dung nhu "trigger refetch", chua phai incremental state sync

### De xuat

- xay event reducer cho snapshot
- chi refetch full snapshot khi detect gap/malformed event/reconnect
- version index chi refresh khi event lien quan den version

## 10. Version storage la full-copy, co nguy co to dung luong

### Issue

Moi version `v_n.json` la full snapshot copy.

### Tac dong

- disk growth theo so version x kich thuoc snapshot
- preview/restore de lam nhung storage khong kinh te

### De xuat

- giu WS v1 nhu hien tai neu uu tien don gian
- phase sau: delta versioning hoac coarse compaction

## 11. Locking chi la single-process local lock

### Issue

`LockManager` dua tren file `.gate.lock` + heartbeat timestamp.

### Tac dong

- phu hop local single-backend
- khong dung duoc cho multi-process/multi-host
- co nguy co stale lock false positive/false negative neu process freeze lau

### De xuat

- giu nhu hien tai cho WS v1
- neu mo rong: chuyen sang distributed lock/coordinator

## 12. Gate execution khong co `cwd` rieng trong gate mode

### Issue

`finish_task` co truyen `cwd=workspace_root` vao Codex transport. `run_gate` gate mode hien tai khong truyen `cwd`, chu yeu dua vao prompt + artifact target.

### Tac dong

- gate execution context kem chac chan hon finish execution
- nguy co worker thao tac ngoai workspace mong doi

### De xuat

- truyen `cwd=workspace_root` cho gate mode
- ket hop voi sandbox/path validation

## 13. Artifact target hien tai mang tinh placeholder

### Issue

Moi gate run tao artifact target `demo.txt` va worker co the write file placeholder.

### Tac dong

- artifacts chua phan anh output thuc te cua task
- de gay on file system

### De xuat

- bo placeholder `demo.txt`
- thay bang artifact manifest co ten va loai do planner/worker quyet dinh

## 14. API contract con long le

### Issue

Routers nhan `payload: dict[str, Any]`, validate bang code tay.

### Tac dong

- OpenAPI schema ngheo
- kho codegen client
- de sai field/shape ma khong co single source of truth

### De xuat

- them Pydantic request/response models
- chia ro external API model va internal orchestrator payload

## 15. Co dead/unused code can don

### Quan sat

- `ReconfirmationPanel` co ma chua render
- `ContextLens` ton tai nhung khong vao shell chinh
- `NodeDetailPanel` ton tai song song voi in-graph detail panel
- `git_hooks.py` hien tai khong thay duoc su dung
- event registry constant khong duoc enforce

### Tac dong

- tang chi phi bao tri
- lam nguoi doc repo kho phan biet feature song va feature chet

### De xuat

- bo file/component khong dung
- hoac dua vao shell chinh va test den noi chon feature ro rang

## 16. Test harness dang mong tren Windows/sandbox

### Issue quan sat

Chay backend test discover trong environment hien tai sinh nhieu `PermissionError` lien quan `%TEMP%` khi tao/xoa test directories.

### Tac dong

- kho tin vao test signal o moi truong agent/CI Windows
- co the che bug that

### De xuat

- cho phep override temp root vao workspace writable
- lam sach test fixtures dung hon
- tach bug moi truong khoi bug san pham

## 17. NFR docs can noi ro "what it is" thay vi "what we wish it was"

### Issue

Trong repo hien co mot so cho spec va implementation chua khop, dac biet quanh `finish`, multi-gate, va UX reconfirmation.

### Tac dong

- de gay hieu nham khi onboarding
- kho uu tien work tiep theo

### De xuat

- giu bo docs nay lam baseline implementation
- moi thay doi lon phai update dong thoi:
  - spec
  - API contract
  - frontend UX flow
  - tests

## Nhung thu nen bo ngay neu muon don he thong

- bo ngon ngu "multi-gate" neu chua support that su
- bo placeholder artifact `demo.txt`
- bo components UI khong mount neu chua co roadmap gan
- bo event registry stale neu chua enforce duoc

## Nhung thu nen doi som nhat

- harden security boundary cho worker execution
- hop nhat execution model (`run_gate` vs `finish_node`)
- render reconfirmation UX
- sua version trigger sai nghia
- typing hoa REST contract
