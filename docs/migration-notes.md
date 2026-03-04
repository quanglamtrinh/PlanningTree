# Migration Notes

WS v1 currently uses `schema_version = "1"`.

Migration handler behavior:
- Backup `state.json` and `meta.json` before migration.
- On failure, restore backups and continue running on prior version.
- Never leave project in read-only dead-end.

Creation-first compatibility notes (Phase A):
- No schema bump required; legacy snapshots are normalized on read.
- Missing node fields are backfilled with defaults:
  - `prompt` <- `goal_parse.what` (or empty string)
  - `planning_mode` <- `null`
  - `is_superseded` <- `false`
  - `superseded_by` <- `null`
  - `split_revision` <- `1`
  - `split_metadata` <- `null`
  - `hierarchical_number` <- `""`
  - `short_title` <- `""` (root normalized to `"Root"`)
  - `status` values without `locked` remain valid; sequential lock normalization runs during restore paths.
- Missing persistent fields are backfilled:
  - `root_prompt` <- `original_intent`
  - `root_context` <- `{}`

Walking Skeleton identity compatibility:
- New WS splits write identity to `node.split_metadata.ws_identity`:
  - `{ epic_id, phase }` where `phase` may be `A|B|C|D|E|null`
- Legacy nodes without `ws_identity` are resolved at runtime via ancestry fallback.
- No one-shot migration is required for existing projects.

Node naming compatibility:
- Naming metadata is source-of-truth:
  - `hierarchical_number`
  - `short_title`
- `display_name` and `full_path` are computed on read/render and are not persisted.

Version history compatibility:
- No schema bump required for existing projects.
- Version repository is lazily initialized on first version access:
  - creates `versions/version_index.json`
  - seeds `v_0` from current snapshot
- Existing projects continue to run without one-shot migration.
