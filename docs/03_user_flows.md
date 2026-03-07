# 03. User Flows

## Nguyen tac doc flow

- "User action" = thao tac tu UI/API caller.
- "System action" = behavior backend/frontend tu dong.
- "State effect" = thay doi snapshot/audit/version.

## Flow 1. Tao project moi

### Muc tieu

Khoi tao mot workspace co root node de bat dau planning.

### Cac buoc

1. User nhap `name` va `workspace_root`.
2. Frontend goi `POST /v1/projects`.
3. Backend validate `workspace_root` ton tai va la absolute path.
4. Storage tao folder project moi, project workspace root moi va seed snapshot.
5. Frontend refresh danh sach project, snapshot va version index.

### Ket qua

- project duoc tao
- `NODE_ROOT` o status `draft`
- `v_0` duoc tao
- current node la `NODE_ROOT`

## Flow 2. Tao node thu cong

### Muc tieu

Cho phep user them task thu cong vao tree.

### Cac buoc

1. User click `Create Node`.
2. Frontend chon parent:
   - selected node, neu co
   - neu khong co thi current node
   - fallback `NODE_ROOT`
3. Frontend goi `POST /v1/projects/{project_id}/nodes`.
4. Backend tao node moi, gan vao `children_ids` cua parent.
5. Node moi duoc numbering va short title.

### Ket qua

- node moi o status `draft`
- current node chuyen sang node moi
- audit co `NODE_CREATED`

### Luu y

- create node hien tai la flow "legacy manual node", khong co wizard phan loai task.

## Flow 3. Sua prompt node

### Muc tieu

Tinh prompt lai truoc khi split hoac execute.

### Cac buoc

1. User mo node detail.
2. Sua field `Prompt`.
3. Click `Save Prompt`.
4. Frontend goi `PATCH /nodes/{node_id}`.
5. Backend cap nhat `node.prompt` va `goal_parse.what`.

### Ket qua

- snapshot tang version
- audit co `NODE_UPDATED`

### Rang buoc

- node `running` hoac `closed` khong duoc edit

## Flow 4. Split root/node theo `walking_skeleton`

### Muc tieu

Chia task lon thanh epics va phases.

### Cac buoc

1. User chon node `draft` hoac `planned`.
2. User click `Walking Skeleton`.
3. Frontend goi `POST /split` voi `mode = walking_skeleton`.
4. Backend build split context:
   - root prompt
   - current node prompt
   - parent chain
   - prior node summaries compact
   - prior phase summaries
5. WorkerAdapter chay split graph:
   - generation
   - parse/validate
   - drift evaluation
   - retry neu drift
   - fallback neu can
6. Orchestrator tao epic nodes va phase nodes.
7. Node con dau tien duoc unlock, phan con lai bi lock.
8. Frontend refresh snapshot va auto select node con dau tien actionable.

### Ket qua

- node cha co `planning_mode = walking_skeleton`
- `split_metadata` luu split result, warnings, diagnostics
- audit co `NODE_SPLIT`, co the co `NODE_SUPERSEDED`
- version moi duoc tao

### Neu re-split

- neu node co active children, frontend bat confirm dialog
- neu co running descendant, backend tra `409`
- neu confirm, children cu bi superseded, children moi duoc tao

## Flow 5. Split node theo `slice`

### Muc tieu

Chia task thanh subtasks tuan tu.

### Cac buoc

1. User chon node `draft` hoac `planned`.
2. User click `Slice`.
3. Backend chay split graph tuong tu walking skeleton.
4. Orchestrator tao danh sach task con `NEW_SCOPE`.
5. Node con dau tien `draft`, cac node sau `locked`.

### Ket qua

- tree moi phu hop execution tuan tu
- numbering dang `1`, `2`, `3`...

## Flow 6. Plan gate cho leaf node

### Muc tieu

Chuan bi node de chay qua execution path `run_gate`.

### Cac buoc

1. User chon leaf node.
2. User click `Plan Gates`.
3. Backend build planning context:
   - original intent
   - current node goal
   - current scope fence
   - relevant decisions
   - blocking open questions
   - active assumptions
   - references
   - recent facts
   - prior sibling summaries neu `NEW_SCOPE`
4. Planner tra gate plan.
5. WorkerAdapter normalize ve 1 gate `GATE_01`.
6. Node chuyen tu `draft|needs_replan|blocked` sang `planned`.
7. Neu node dang trong reconfirmation queue, `plan_gates` co the mark `PLAN_RECONFIRMED`.

### Ket qua

- `gate_plan` duoc gan vao node
- current node = node vua plan
- audit co `NODE_STARTED`

## Flow 7. Chay gate

### Muc tieu

Execute mot gate da duoc plan.

### Cac buoc

1. User click `Run Gate`.
2. Frontend lay gate dau tien trong `gate_plan` va tao `Idempotency-Key`.
3. Backend check mutation lock.
4. Runner tao checkpoint rollback cho gate.
5. Runner bat heartbeat lock trong nen.
6. Orchestrator build execution context.
7. Worker execute va tra JSON envelope.
8. Backend validate/sanitize envelope.
9. He thong apply context delta.
10. Neu blocker:
    - classify blocker
    - them open question neu ambiguity
11. Neu co contract patch `scope_shift`/`breaking`:
    - invalidate sibling plan
    - tao reconfirmation hoac deferred replan
12. Register gate run, archive neu vuot retention.
13. Publish audit events va SSE.
14. Neu retryable failure thi runner tu dong retry.

### Ket qua

- node chuyen sang `running`
- `current_gate_id` = gate id
- `gate_runs` co them record moi
- decisions/adrs duoc append ra file rieng

### Retry branches

- `FAIL`: retry toi da 3 lan
- `BLOCKED/external_dependency`: retry toi da 3 lan
- `BLOCKED/ambiguity`, `scope_violation`, `unknown`: khong retry

## Flow 8. Finish task truc tiep

### Muc tieu

Execute nhanh task nho ma khong muon di qua gate flow.

### Cac buoc

1. User chon node nho.
2. User click `Finish Task`.
3. Frontend co the gui `prompt_override` neu prompt draft da doi.
4. Runner lock project.
5. Neu prompt override khac prompt hien tai:
   - backend update prompt truoc
6. Orchestrator build finish-task context:
   - workspace root
   - scope fence
   - node prompt
   - node short title
7. Worker chay voi `execution_mode = finish_task`.
8. Neu `PASS`:
   - neu leaf node: node auto close, mo khoa sibling tiep theo, co the auto close cascade parent
   - neu con active children: khong auto close, node quay ve status truoc
9. Neu `FAIL`/`BLOCKED`: node running duoc restore ve `planned`/status truoc.

### Ket qua

- voi leaf node: node `closed`, co node summary, co version moi
- voi non-leaf: execution xong nhung node van mo

## Flow 9. Scope shift / breaking -> can replan

### Muc tieu

Ngung cac node anh huong khi contract thay doi.

### Cac buoc

1. Node A chay gate va tra `contract_patch.patch_type = scope_shift` hoac `breaking`.
2. Orchestrator tim sibling cung parent.
3. Cac sibling mo bi doi sang `needs_replan`, xoa `gate_plan`.
4. Tao `pending_plan_reconfirmations`.
5. Neu sibling dang `running`, tao `deferred_replan_nodes`.
6. Frontend snapshot sau do cho thay node o status `needs_replan`.
7. User phai chay `Plan Gates` lai tren tung node bi anh huong.
8. Khi tat ca impacted node ve `planned` hoac `closed`, reconfirmation duoc mark `resolved`.

### Gap hien tai

- backend co flow reconfirmation ro rang
- frontend hien tai khong mount `ReconfirmationPanel`, nen user khong co man hinh rieng de xu ly queue nay

## Flow 10. Blocker do ambiguity

### Muc tieu

Dung lai va doi bo sung thong tin.

### Cac buoc

1. Worker tra `BLOCKED` + fact `blocker_type = ambiguity`.
2. Backend classify thanh ambiguity.
3. Tao open question trong persistent layer.
4. Add message cho user.
5. Khong retry.

### Ket qua

- snapshot co them open question
- node van o status execution path phu hop, thuong se can user can thiep truoc khi chay tiep

## Flow 11. Rollback gate hien tai

### Muc tieu

Phuc hoi state ve truoc mot gate da chay.

### Cac buoc

1. User click `Rollback`.
2. Frontend lay `current_gate_id`.
3. Backend load checkpoint moi nhat cua gate do.
4. Loai gate runs va reconfirmation/deferred moi hon checkpoint.
5. Dua node `running` ve `planned`/`draft`.
6. Reconcile lai enable chain `draft/locked`.
7. Tao version moi cho rollback.

### Ket qua

- snapshot quay lai state an toan hon
- current gate = target gate rollback
- co event `DELTA_APPLIED` va version moi

## Flow 12. Preview va restore version

### Preview

1. User mo `Version History`.
2. Click `Preview`.
3. Frontend goi `GET /versions/{version_id}/snapshot`.
4. UI chuyen sang preview mode.
5. Mutation buttons bi disable.
6. Neu live state thay doi trong luc preview, UI danh dau `staleWhilePreview = true`.

### Return to live

1. User click `Return to Live`.
2. Frontend fetch lai live snapshot + version index.

### Restore

1. User chon version cu.
2. Click `Restore`.
3. Backend tu version snapshot tao current snapshot moi.
4. Reconcile lai lock chain.
5. Tao version moi `rollback_restore` co `parent_version_id = version duoc restore`.

### Ket qua

- khong mat lich su cu
- timeline branch them mot nhanh moi

## Flow 13. Reset project

### Muc tieu

Quay project ve root-only state nhung giu project identity.

### Cac buoc

1. User click `Reset`.
2. Backend giu lai:
   - original intent
   - root prompt
   - root context
   - workspace mapping
3. Xoa tree hien tai va dung lai root node.
4. Xoa working layer, gate runs, runtime checkpoints.
5. Tao version moi.

### Ket qua

- project tro ve mot root node `draft`
- version history van tiep tuc ton tai

## Flow 14. SSE reconnect

### Muc tieu

Dam bao UI khong mat state khi stream bi dut.

### Cac buoc

1. Frontend fetch snapshot truoc.
2. Mo EventSource voi `from_seq = last_audit_seq + 1`.
3. Neu stream loi:
   - dong stream
   - doi backoff
   - fetch lai snapshot
   - mo stream moi
4. Neu backend khong co event, gui `: heartbeat`.

### Ket qua

- UI uu tien snapshot nhat quan hon la event local cache
- simple, de debug, nhung kha ton bandwidth/call
