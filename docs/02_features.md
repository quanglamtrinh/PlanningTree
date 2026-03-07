# 02. Features

## Nhom feature chinh

## 1. Tao va quan ly project

He thong ho tro tao project moi tu:

- `name`
- `workspace_root`
- `root_prompt` hoac `original_intent`
- `root_context` tuy chon

Khi tao project:

- sinh `project_id`
- slug hoa ten project thanh folder name
- tao project workspace root ben trong workspace base root
- tao root node `NODE_ROOT`
- seed snapshot, audit files, version repository (`v_0`)

Gia tri thuc te:

- moi project co vung lam viec tach rieng
- co current snapshot ngay tu dau
- co version baseline de restore ve state goc

## 2. Node tree va lifecycle

Moi node trong he thong co:

- id, type, status
- parent/children relation
- `transition_type`
- `planning_mode`
- `prompt` va `goal_parse`
- `gate_plan`
- `split_revision`, `split_metadata`
- `hierarchical_number`, `short_title`

Status thuc te:

- `locked`
- `draft`
- `planned`
- `running`
- `blocked`
- `needs_replan`
- `closed`

Feature dang co:

- tao node thu cong duoi parent bat ky
- sua prompt truoc khi execute
- short title tu dong qua `NodeTitlePlanner`
- hierarchical numbering tu dong cho tree
- supersede children cu khi re-split

## 3. Split node theo `walking_skeleton`

`walking_skeleton` la feature split theo topology:

- root/current node -> epic nodes
- moi epic -> phase nodes

Hanh vi implementation:

- so epic hop le: `1..3`
- moi epic co `2..5` phase, keys `A..E`
- epic dau tien va phase dau tien duoc unlock o `draft`
- cac epic/phase con lai bi `locked`
- phase metadata duoc ghi vao `split_metadata.ws_identity`

Split pipeline thuc te:

1. Build split context tu current node + parent chain + prior summaries.
2. Goi Codex generation prompt.
3. Parse va validate payload.
4. Goi drift evaluation prompt.
5. Neu drift, retry voi ladder `standard -> guided -> strict`.
6. Neu van drift/timeout/schema error, dung deterministic fallback.
7. Ghi `split_result`, `split_source`, `split_warnings`, `drift_diagnostics`.

Feature gia tri:

- chia task lon thanh hanh trinh co pha A/B/C/D/E
- giu continuity theo phase
- cho phep nguoi dung review tree truoc khi execute

## 4. Split node theo `slice`

`slice` la split theo ordered subtasks:

- subtasks co `order`
- moi subtask la `task`
- transition type la `NEW_SCOPE`

Hanh vi implementation:

- so subtask hop le: `2..10`
- node dau tien `draft`, cac node sau `locked`
- co thong tin `risk_reason`, `what_unblocks`
- subtasks duoc reorder lai theo `order`

Gia tri:

- ep buoc task lon thanh chuoi cong viec tuan tu
- de uu tien uncertainty truoc
- phu hop task da ro nhung can tach nho

## 5. Re-split co supersede history

Neu node da co active children:

- he thong cho re-split neu user `confirmed=true`
- children cu khong bi xoa vat ly
- children cu duoc danh dau:
  - `is_superseded = true`
  - `superseded_by = split_revision_moi`

Gia tri:

- giu lich su tree cu
- cho phep doi chien luoc planning
- version history van truy vet duoc split cu

## 6. Gate planning

Feature `plan_gates` cho mot leaf node:

- project planning context duoc inject
- planner tra ve gate plan
- node chuyen sang `planned`
- gate plan duoc gan vao node
- neu node dang `needs_replan`, `plan_gates` co the resolve reconfirmation queue

Luu y implementation quan trong:

- gate plan hien tai luon duoc normalize ve mot gate duy nhat
- gate id bi normalize thanh `GATE_01`
- title duoc sanitize/truncate
- planner warnings duoc giu lai

Noi cach khac: feature ton tai, nhung hien dang la "single-gate planning" chu chua phai multi-gate workflow day du.

## 7. Chay gate (`run_gate`)

Feature nay la execution path chinh cho node da duoc plan:

- yeu cau `Idempotency-Key`
- runner acquire mutation lock theo project
- tao checkpoint rollback truoc khi chay
- goi worker
- validate envelope
- apply context delta vao snapshot
- classify blocker neu can
- detect sibling conflict neu patch la `scope_shift` hoac `breaking`
- register gate run vao `gate_runs`
- ghi audit events
- publish SSE
- retry neu policy cho phep

Retry policy hien tai:

- retry toi da 3 lan
- backoff: `1s`, `2s`, `4s`
- retry khi:
  - `status == FAIL`
  - `status == BLOCKED` va `blocker_type == external_dependency`

Idempotency thuc te:

- dedup theo client idempotency key o runner level
- dedup theo internal attempt key o orchestrator level

## 8. Direct finish (`finish_node`)

He thong co duong execute truc tiep cho node nho:

- co the overwrite prompt truoc khi chay
- bo qua gate planning va bo qua `run_gate`
- worker chay voi `execution_mode = finish_task`
- neu `PASS` va node la leaf, node se auto close
- neu `PASS` nhung node con active children, node quay lai status cu va khong auto close
- neu `BLOCKED`/`FAIL`, node running duoc reset ve `planned` hoac status phu hop

Gia tri:

- cat ngan flow cho task da rat nho
- tranh overhead plan/run gate khi khong can

Rui ro:

- tao ra mot execution model song song voi `plan_gates + run_gate`
- de gay nham lan cho user va docs/spec

## 9. Blocker classification

He thong nhan 4 nhom blocker:

- `scope_violation`
- `external_dependency`
- `ambiguity`
- `unknown`

Hanh vi:

- `scope_violation`: khong retry, can user decision
- `external_dependency`: retryable
- `ambiguity`: tao open question, dung lai
- `unknown`: dung lai, can user decision

Gia tri:

- tach transient failure khoi failure can user can thiep
- giu thong tin blocker trong audit va snapshot

## 10. Sibling conflict va plan invalidation

Neu context delta tra ve `contract_patch.patch_type` la:

- `scope_shift`
- `breaking`

he thong se:

- tim sibling cung parent
- xac dinh node bi anh huong
- doi status cac node mo sang `needs_replan`
- xoa `gate_plan`
- tao `pending_plan_reconfirmations`
- neu sibling dang `running`, ghi vao `deferred_replan_nodes`

Gia tri:

- tranh viec sibling tiep tuc chay tren contract da khong con dung
- buoc he thong quay lai plan khi pham vi thay doi

## 11. Sequential unlock va auto-close

Node siblings duoc enforce theo chain:

- node dau tien actionable
- node sau bi `locked`
- khi node truoc `closed`, node sau duoc `NODE_UNLOCKED`
- neu parent co tat ca active children `closed`, parent duoc auto-close

Gia tri:

- giu order thuc thi don gian
- tranh chay dong thoi khong kiem soat

## 12. Version history

Moi project co version timeline append-only:

- `v_0` khi tao project
- moi split/close/reset/rollback/restore co the tao version moi
- version co `parent_version_id`
- preview version khong khoa live state
- restore tu version tao ra mot branch moi, khong overwrite lich su cu

Gia tri:

- user co the xem snapshot lich su
- co branch semantics co ban
- restore an toan hon so voi overwrite thang state cu

## 13. Gate rollback

Khi chay gate:

- system tao checkpoint snapshot theo `gate_id` va `snapshot_version`

Khi rollback:

- load checkpoint moi nhat cua gate do
- loai gate runs moi hon checkpoint
- loc reconfirmation/deferred replan moi hon checkpoint
- dua node `running` ve `planned`/`draft`
- reconcile lai locked chain

Gia tri:

- rollback coarse-grained theo gate
- phuc hoi tree progression hop le sau rollback

## 14. Realtime SSE

Frontend subscribe:

- backlog events tu `audit.ndjson` theo `from_seq`
- stream live events tu `EventBroker`
- heartbeat moi 15 giay neu khong co event

Frontend behavior:

- reconnect voi backoff `500ms -> 1s -> 2s -> 4s -> 8s`
- khi nhan event, refresh snapshot va versions
- khi dang preview version, live events chi danh dau `staleWhilePreview`

Gia tri:

- UI co event stream don gian, phu hop local single-user

## 15. Metrics va observability

Dang co:

- logging co ban qua `logging.basicConfig`
- in-memory counter metrics (`/v1/metrics`)
- worker health endpoint (`/v1/worker-health`)
- runtime checkpoints cho mutation
- audit events append-only

Metrics tieu bieu:

- `gate_run_total`
- `gate_blocked_total`
- `gate_retry_total`
- `rollback_total`
- `lock_reclaim_total`
- `tx_recovery_total`

## 16. Resilience va crash recovery

Feature da co:

- commit snapshot bang tx journal (`tx/pending_*.json`)
- recover pending transaction khi load snapshot
- reconcile lai audit cursor neu lech
- migration backup/restore
- stale lock reclaim khi owner cu khong heartbeat
- gate run retention archive sau 100 completed runs

## 17. UI/UX feature dang co

Frontend da co:

- graph visualization
- collapse/expand theo status
- fullscreen graph
- in-graph node detail panel
- theme switcher
- breadcrumb mode
- version navigator
- preview mode
- error banner

Frontend con dang thieu/moi dang noi bo:

- action logs da duoc collect nhung khong render
- `ReconfirmationPanel` co component nhung khong mount vao `App`
- `ContextLens` ton tai nhung khong duoc dung trong main flow
