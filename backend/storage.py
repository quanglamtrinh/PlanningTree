from __future__ import annotations

import json
import os
import re
import shutil
import copy
import unicodedata
from pathlib import Path
from typing import Any

from .migrations import MigrationError, NewerSchemaVersionError, migrate_snapshot
from .models import CURRENT_SCHEMA_VERSION, new_id, resolve_abs_path, utc_now
from .observability import get_logger, inc


def _default_data_root() -> Path:
    if os.name == "nt":
        app_data = os.environ.get("APPDATA")
        if app_data:
            return Path(app_data) / "PlanningTree"
        return Path.home() / "AppData" / "Roaming" / "PlanningTree"
    return Path.home() / ".local" / "share" / "PlanningTree"


class Storage:
    def __init__(self, data_root: str | None = None) -> None:
        self.data_root = Path(data_root) if data_root else _default_data_root()
        self.projects_root = self.data_root / "users" / "local" / "projects"
        self.projects_root.mkdir(parents=True, exist_ok=True)
        self.logger = get_logger("planningtree.storage")
        self.sync_project_folder_names()

    def _folder_root(self, folder_name: str) -> Path:
        return self.projects_root / folder_name

    def _read_json_if_exists(self, path: Path) -> dict[str, Any] | None:
        if not path.exists():
            return None
        try:
            return self._read_json(path)
        except Exception:
            return None

    def _project_record_for_dir(self, project_dir: Path) -> dict[str, Any] | None:
        if not project_dir.is_dir():
            return None
        meta = self._read_json_if_exists(project_dir / "meta.json") or {}
        snapshot = self._read_json_if_exists(project_dir / "state.json") or {}
        project = snapshot.get("project", {}) if isinstance(snapshot, dict) else {}
        if not isinstance(project, dict):
            project = {}
        project_id = str(meta.get("project_id") or project.get("id") or project_dir.name).strip()
        name = str(meta.get("name") or project.get("name") or project_dir.name).strip()
        workspace_root = (
            meta.get("workspace_root")
            or project.get("workspace_base_root")
            or project.get("workspace_root")
        )
        project_workspace_root = meta.get("project_workspace_root")
        if not project_workspace_root and project.get("workspace_base_root"):
            project_workspace_root = project.get("workspace_root")
        created_at = meta.get("created_at") or project.get("created_at")
        schema_version = meta.get("schema_version") or snapshot.get("schema_version") or CURRENT_SCHEMA_VERSION
        return {
            "path": project_dir,
            "folder_name": project_dir.name,
            "project_id": project_id,
            "name": name or project_dir.name,
            "workspace_root": workspace_root,
            "project_workspace_root": project_workspace_root,
            "created_at": created_at,
            "schema_version": schema_version,
            "meta": meta,
        }

    def _project_records(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for item in sorted(self.projects_root.glob("*")):
            record = self._project_record_for_dir(item)
            if record is not None:
                records.append(record)
        return records

    def _slugify_project_name(self, name: str) -> str:
        normalized = unicodedata.normalize("NFKD", str(name or ""))
        ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_name).strip("-").lower()
        slug = slug[:64].strip("-")
        return slug or "project"

    def _allocate_folder_name(
        self,
        name: str,
        *,
        reserved: set[str] | None = None,
        current_path: Path | None = None,
    ) -> str:
        base = self._slugify_project_name(name)
        reserved_names = {item.lower() for item in (reserved or set())}
        candidate = base
        suffix = 2
        while True:
            candidate_path = self._folder_root(candidate)
            candidate_taken = candidate.lower() in reserved_names
            if current_path is not None and current_path.name == candidate:
                candidate_taken = False
            if not candidate_taken and (
                not candidate_path.exists()
                or (current_path is not None and candidate_path.resolve() == current_path.resolve())
            ):
                return candidate
            candidate = f"{base}-{suffix}"
            suffix += 1

    def _write_project_meta(
        self,
        project_dir: Path,
        *,
        project_id: str,
        name: str,
        workspace_root: str | None,
        project_workspace_root: str | None,
        created_at: str | None,
        schema_version: str | None,
        folder_name: str,
    ) -> None:
        existing_meta = self._read_json_if_exists(project_dir / "meta.json") or {}
        payload = dict(existing_meta)
        payload["project_id"] = project_id
        payload["name"] = name
        payload["workspace_root"] = workspace_root or payload.get("workspace_root", "")
        payload["project_workspace_root"] = (
            project_workspace_root
            or payload.get("project_workspace_root", "")
        )
        payload["created_at"] = created_at or payload.get("created_at") or utc_now()
        payload["schema_version"] = str(schema_version or payload.get("schema_version") or CURRENT_SCHEMA_VERSION)
        payload["folder_name"] = folder_name
        self._atomic_write_json(project_dir / "meta.json", payload)

    def _same_resolved_path(self, left: str | None, right: str | None) -> bool:
        if not isinstance(left, str) or not left.strip():
            return False
        if not isinstance(right, str) or not right.strip():
            return False
        try:
            left_resolved = resolve_abs_path(left)
            right_resolved = resolve_abs_path(right)
        except Exception:
            return False
        if os.name == "nt":
            return left_resolved.casefold() == right_resolved.casefold()
        return left_resolved == right_resolved

    def _resolve_project_workspace_root(self, workspace_root: str, folder_name: str) -> str:
        base_root = resolve_abs_path(workspace_root)
        base_path = Path(base_root)
        normalized_folder_name = str(folder_name or "").strip() or "project"
        if base_path.name.casefold() == normalized_folder_name.casefold():
            return str(base_path)
        return str((base_path / normalized_folder_name).resolve())

    def project_workspace_base_root(
        self,
        project_id: str,
        snapshot: dict[str, Any] | None = None,
    ) -> str:
        project_snapshot = snapshot if isinstance(snapshot, dict) else None
        project = project_snapshot.get("project", {}) if isinstance(project_snapshot, dict) else {}
        if not isinstance(project, dict):
            project = {}
        raw_base_root = project.get("workspace_base_root")
        if isinstance(raw_base_root, str) and raw_base_root.strip():
            return resolve_abs_path(raw_base_root)
        meta = self._read_json_if_exists(self._meta_path(project_id)) or {}
        meta_base_root = meta.get("workspace_root")
        if isinstance(meta_base_root, str) and meta_base_root.strip():
            return resolve_abs_path(meta_base_root)
        raw_workspace_root = project.get("workspace_root")
        if isinstance(raw_workspace_root, str) and raw_workspace_root.strip():
            return resolve_abs_path(raw_workspace_root)
        return ""

    def project_workspace_root(
        self,
        project_id: str,
        *,
        snapshot: dict[str, Any] | None = None,
        ensure_exists: bool = False,
    ) -> str:
        project_snapshot = snapshot if isinstance(snapshot, dict) else None
        project = project_snapshot.get("project", {}) if isinstance(project_snapshot, dict) else {}
        if not isinstance(project, dict):
            project = {}

        folder_name = self.project_root(project_id).name
        base_root = self.project_workspace_base_root(project_id, snapshot=project_snapshot)
        meta = self._read_json_if_exists(self._meta_path(project_id)) or {}

        meta_project_root = meta.get("project_workspace_root")
        resolved_project_root = ""
        if isinstance(meta_project_root, str) and meta_project_root.strip():
            resolved_project_root = resolve_abs_path(meta_project_root)
        else:
            raw_workspace_root = project.get("workspace_root")
            if isinstance(raw_workspace_root, str) and raw_workspace_root.strip():
                resolved_current = resolve_abs_path(raw_workspace_root)
                if project.get("workspace_base_root"):
                    resolved_project_root = resolved_current
                elif base_root and self._same_resolved_path(resolved_current, base_root):
                    resolved_project_root = self._resolve_project_workspace_root(base_root, folder_name)
                else:
                    resolved_project_root = resolved_current
            elif base_root:
                resolved_project_root = self._resolve_project_workspace_root(base_root, folder_name)

        if ensure_exists and resolved_project_root:
            Path(resolved_project_root).mkdir(parents=True, exist_ok=True)
        return resolved_project_root

    def sync_project_folder_names(self) -> list[dict[str, str]]:
        records = self._project_records()
        if not records:
            return []

        reserved_names: set[str] = set()
        rename_plans: list[tuple[Path, Path, Path, dict[str, Any]]] = []
        meta_targets: list[tuple[Path, dict[str, Any], str]] = []

        for index, record in enumerate(records):
            current_path = Path(record["path"])
            desired_name = self._allocate_folder_name(
                str(record.get("name") or current_path.name),
                reserved=reserved_names,
                current_path=current_path,
            )
            reserved_names.add(desired_name.lower())
            if current_path.name != desired_name:
                temp_path = self._folder_root(
                    f"__rename__{index}_{self._slugify_project_name(str(record.get('project_id') or current_path.name))}"
                )
                while temp_path.exists():
                    temp_path = self._folder_root(f"{temp_path.name}_next")
                rename_plans.append((current_path, temp_path, self._folder_root(desired_name), record))
            else:
                meta_targets.append((current_path, record, desired_name))

        moved_to_temp: list[tuple[Path, Path, Path, dict[str, Any]]] = []
        moved_to_final: list[tuple[Path, Path, Path, dict[str, Any]]] = []
        try:
            for src, temp, dest, record in rename_plans:
                os.replace(src, temp)
                moved_to_temp.append((src, temp, dest, record))
            for src, temp, dest, record in rename_plans:
                os.replace(temp, dest)
                moved_to_final.append((src, temp, dest, record))
                meta_targets.append((dest, record, dest.name))
        except Exception:
            for src, _temp, dest, _record in reversed(moved_to_final):
                if dest.exists() and not src.exists():
                    os.replace(dest, src)
            for src, temp, _dest, _record in reversed(moved_to_temp):
                if temp.exists() and not src.exists():
                    os.replace(temp, src)
            raise

        for project_dir, record, folder_name in meta_targets:
            self._write_project_meta(
                project_dir,
                project_id=str(record.get("project_id") or project_dir.name),
                name=str(record.get("name") or project_dir.name),
                workspace_root=(
                    str(record.get("workspace_root"))
                    if record.get("workspace_root") is not None
                    else None
                ),
                project_workspace_root=(
                    str(record.get("project_workspace_root"))
                    if record.get("project_workspace_root") is not None
                    else None
                ),
                created_at=(
                    str(record.get("created_at"))
                    if record.get("created_at") is not None
                    else None
                ),
                schema_version=(
                    str(record.get("schema_version"))
                    if record.get("schema_version") is not None
                    else None
                ),
                folder_name=folder_name,
            )

        changes: list[dict[str, str]] = []
        for src, _temp, dest, record in moved_to_final:
            change = {
                "project_id": str(record.get("project_id") or src.name),
                "project_name": str(record.get("name") or src.name),
                "old_folder_name": src.name,
                "new_folder_name": dest.name,
            }
            changes.append(change)
            self.logger.info(
                "project_folder_renamed",
                extra=change,
            )
        return changes

    def project_root(self, project_id: str) -> Path:
        direct_path = self._folder_root(project_id)
        if direct_path.exists():
            direct_record = self._project_record_for_dir(direct_path)
            if direct_record is None or str(direct_record.get("project_id") or "") == project_id:
                return direct_path
        for record in self._project_records():
            if str(record.get("project_id") or "") == project_id:
                return Path(record["path"])
        return direct_path

    def build_gate_artifact_target(
        self,
        project_id: str,
        node_id: str,
        gate_id: str,
        attempt_no: int,
        filename: str,
    ) -> dict[str, Any]:
        artifact_path = (
            self.project_root(project_id)
            / "artifacts"
            / str(node_id)
            / str(gate_id)
            / f"attempt_{attempt_no}"
            / str(filename)
        )
        artifact_id = re.sub(r"[^a-zA-Z0-9]+", "_", str(filename)).strip("_").lower()
        if not artifact_id:
            artifact_id = "artifact"
        return {
            "artifact_id": artifact_id,
            "path": str(artifact_path.resolve()),
            "required": True,
        }

    def ensure_supported_schema_versions(self) -> None:
        current_version = int(CURRENT_SCHEMA_VERSION)
        for item in sorted(self.projects_root.glob("*")):
            if not item.is_dir():
                continue
            state_path = item / "state.json"
            if not state_path.exists():
                continue
            snapshot = self._read_json(state_path)
            schema_version = str(snapshot.get("schema_version", CURRENT_SCHEMA_VERSION))
            try:
                schema_int = int(schema_version)
            except Exception as exc:
                raise RuntimeError(
                    f"Schema version {schema_version} for project {item.name} is invalid"
                ) from exc
            if schema_int > current_version:
                raise RuntimeError(
                    f"Schema version {schema_version} is newer than supported "
                    f"{CURRENT_SCHEMA_VERSION}. Upgrade application."
                )

    def _state_path(self, project_id: str) -> Path:
        return self.project_root(project_id) / "state.json"

    def _audit_path(self, project_id: str) -> Path:
        return self.project_root(project_id) / "audit.ndjson"

    def _meta_path(self, project_id: str) -> Path:
        return self.project_root(project_id) / "meta.json"

    def _tx_dir(self, project_id: str) -> Path:
        return self.project_root(project_id) / "tx"

    def _checkpoint_state_dir(self, project_id: str) -> Path:
        return self.project_root(project_id) / "checkpoints" / "state"

    def _runtime_checkpoint_dir(self, project_id: str) -> Path:
        return self.project_root(project_id) / "checkpoints" / "runtime"

    def _archive_path(self, project_id: str) -> Path:
        return self.project_root(project_id) / "gate_runs_archive.ndjson"

    def _versions_dir(self, project_id: str) -> Path:
        return self.project_root(project_id) / "versions"

    def _version_index_path(self, project_id: str) -> Path:
        return self._versions_dir(project_id) / "version_index.json"

    def _version_snapshot_path(self, project_id: str, version_id: str) -> Path:
        return self._versions_dir(project_id) / f"{version_id}.json"

    def _atomic_write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = path.with_suffix(path.suffix + ".tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=True, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)

    def _append_ndjson(self, path: Path, rows: list[dict[str, Any]]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def _read_json(self, path: Path) -> dict[str, Any]:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def _normalize_snapshot(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        persistent = snapshot.setdefault("persistent_layer", {})
        persistent.setdefault("original_intent", "")
        persistent.setdefault("root_prompt", persistent.get("original_intent", ""))
        persistent.setdefault("root_context", {})
        persistent.setdefault("master_contract", None)
        persistent.setdefault("decisions", [])
        persistent.setdefault("adrs", [])
        persistent.setdefault("open_questions", [])
        persistent.setdefault("node_summaries", [])

        working = snapshot.setdefault("working_layer", {})
        working.setdefault("recent_facts", [])
        working.setdefault("active_assumptions", [])
        working.setdefault("current_scope_fence", {"allowed_paths": [], "forbidden_paths": []})
        working.setdefault("sibling_contract_snapshots", [])
        working.setdefault("pending_plan_reconfirmations", [])
        working.setdefault("deferred_replan_nodes", [])

        tree_state = snapshot.setdefault("tree_state", {})
        tree_state.setdefault("node_registry", [])
        tree_state.setdefault("current_node_id", None)
        tree_state.setdefault("current_gate_id", None)
        for node in tree_state.get("node_registry", []):
            if not isinstance(node, dict):
                continue
            if "prompt" not in node:
                goal_parse = node.get("goal_parse", {})
                if isinstance(goal_parse, dict):
                    prompt = goal_parse.get("what")
                    node["prompt"] = prompt if isinstance(prompt, str) else ""
                else:
                    node["prompt"] = ""
            node.setdefault("children_ids", [])
            node.setdefault("gate_plan", [])
            node.setdefault("references", [])
            node.setdefault("node_summary_ref", None)
            node.setdefault("planning_mode", None)
            node.setdefault("is_superseded", False)
            node.setdefault("superseded_by", None)
            node.setdefault("split_revision", 1)
            node.setdefault("split_metadata", None)
            node.setdefault("hierarchical_number", "")
            node.setdefault("short_title", "")
            if node.get("id") == "NODE_ROOT":
                node["hierarchical_number"] = ""
                if not str(node.get("short_title", "")).strip():
                    node["short_title"] = "Root"
        snapshot.setdefault("gate_runs", [])
        return snapshot

    def _last_audit_seq(self, project_id: str) -> int:
        audit_path = self._audit_path(project_id)
        if not audit_path.exists():
            return 0
        last_seq = 0
        with audit_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                last_seq = int(item.get("seq", last_seq))
        return last_seq

    def _sync_state_cursor_to(self, project_id: str, target_seq: int) -> None:
        state_path = self._state_path(project_id)
        if not state_path.exists():
            return
        snapshot = self._read_json(state_path)
        if int(snapshot.get("last_audit_seq", 0)) == target_seq:
            return
        snapshot["last_audit_seq"] = target_seq
        snapshot["updated_at"] = utc_now()
        self._atomic_write_json(state_path, snapshot)

    def _build_audit_events_from_blueprints(
        self, project_id: str, event_blueprints: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        next_seq = self._last_audit_seq(project_id) + 1
        events: list[dict[str, Any]] = []
        for blueprint in event_blueprints:
            event = {
                "seq": next_seq,
                "event_id": new_id("evt"),
                "timestamp": utc_now(),
                "actor": blueprint.get("actor", "orchestrator"),
                "type": blueprint["type"],
                "payload": blueprint.get("payload", {}),
                "project_id": project_id,
                "node_id": blueprint.get("node_id"),
                "gate_id": blueprint.get("gate_id"),
            }
            events.append(event)
            next_seq += 1
        return events

    def append_raw_marker_events(
        self, project_id: str, event_blueprints: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not event_blueprints:
            return []
        events = self._build_audit_events_from_blueprints(project_id, event_blueprints)
        self._append_ndjson(self._audit_path(project_id), events)
        self._sync_state_cursor_to(project_id, int(events[-1]["seq"]))
        return events

    def _existing_audit_seqs(self, project_id: str) -> set[int]:
        audit_path = self._audit_path(project_id)
        if not audit_path.exists():
            return set()
        seqs: set[int] = set()
        with audit_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                seqs.add(int(item.get("seq", 0)))
        return seqs

    def _missing_tx_events(
        self, project_id: str, tx_audit_events: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        if not tx_audit_events:
            return []
        existing_seqs = self._existing_audit_seqs(project_id)
        return [
            event
            for event in tx_audit_events
            if int(event.get("seq", 0)) not in existing_seqs
        ]

    def _ensure_project_files_in(self, root: Path) -> None:
        root.mkdir(parents=True, exist_ok=True)
        (root / "tx").mkdir(parents=True, exist_ok=True)
        (root / "checkpoints" / "state").mkdir(parents=True, exist_ok=True)
        (root / "checkpoints" / "runtime").mkdir(parents=True, exist_ok=True)
        (root / "versions").mkdir(parents=True, exist_ok=True)
        for relative in [
            "audit.ndjson",
            "decisions.ndjson",
            "adrs.ndjson",
            "gate_runs_archive.ndjson",
        ]:
            file_path = root / relative
            if not file_path.exists():
                file_path.write_text("", encoding="utf-8")

    def _ensure_project_files(self, project_id: str) -> None:
        self._ensure_project_files_in(self.project_root(project_id))

    def create_project(
        self,
        name: str,
        workspace_root: str,
        original_intent: str | None = None,
        why: str | None = None,
        root_prompt: str | None = None,
        root_context: dict[str, Any] | None = None,
    ) -> str:
        resolved_workspace = resolve_abs_path(workspace_root)
        workspace_path = Path(resolved_workspace)
        if not workspace_path.exists():
            raise ValueError("workspace_root must exist")
        if not workspace_path.is_absolute():
            raise ValueError("workspace_root must be absolute")

        normalized_root_prompt = (root_prompt or original_intent or "").strip()
        if not normalized_root_prompt:
            raise ValueError("root_prompt (or original_intent) is required")
        normalized_why = (why or "").strip()
        normalized_root_context = root_context if isinstance(root_context, dict) else {}
        if normalized_why and "why" not in normalized_root_context:
            normalized_root_context = dict(normalized_root_context)
            normalized_root_context["why"] = normalized_why

        project_id = new_id("proj")
        folder_name = self._allocate_folder_name(name)
        project_root = self._folder_root(folder_name)
        self._ensure_project_files_in(project_root)
        project_workspace_root = self._resolve_project_workspace_root(
            resolved_workspace,
            folder_name,
        )
        Path(project_workspace_root).mkdir(parents=True, exist_ok=True)

        root_node = {
            "id": "NODE_ROOT",
            "type": "task",
            "status": "draft",
            "parent_id": None,
            "children_ids": [],
            "transition_type": "DEEPEN",
            "planning_mode": None,
            "depth": 0,
            "prompt": normalized_root_prompt,
            "goal_parse": {"what": normalized_root_prompt, "why": normalized_why},
            "references": [],
            "gate_plan": [],
            "is_superseded": False,
            "superseded_by": None,
            "split_revision": 1,
            "split_metadata": None,
            "hierarchical_number": "",
            "short_title": "Root",
        }
        snapshot = {
            "schema_version": CURRENT_SCHEMA_VERSION,
            "snapshot_version": 1,
            "last_audit_seq": 0,
            "project": {
                "id": project_id,
                "name": name,
                "workspace_root": project_workspace_root,
                "workspace_base_root": resolved_workspace,
                "created_at": utc_now(),
                "why": normalized_why,
            },
            "persistent_layer": {
                "original_intent": normalized_root_prompt,
                "root_prompt": normalized_root_prompt,
                "root_context": normalized_root_context,
                "master_contract": None,
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "node_summaries": [],
            },
            "working_layer": {
                "recent_facts": [],
                "active_assumptions": [],
                "current_scope_fence": {
                    "allowed_paths": [project_workspace_root],
                    "forbidden_paths": [],
                },
                "sibling_contract_snapshots": [],
                "pending_plan_reconfirmations": [],
                "deferred_replan_nodes": [],
            },
            "tree_state": {
                "node_registry": [root_node],
                "current_node_id": "NODE_ROOT",
                "current_gate_id": None,
            },
            "gate_runs": [],
            "updated_at": utc_now(),
        }
        snapshot = self._normalize_snapshot(snapshot)
        self._atomic_write_json(project_root / "state.json", snapshot)
        self._write_project_meta(
            project_root,
            project_id=project_id,
            name=name,
            workspace_root=resolved_workspace,
            project_workspace_root=project_workspace_root,
            created_at=str(snapshot["project"]["created_at"]),
            schema_version=CURRENT_SCHEMA_VERSION,
            folder_name=folder_name,
        )
        self.ensure_version_repository(project_id, snapshot=snapshot)
        return project_id

    def list_projects(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for record in self._project_records():
            item = Path(record["path"])
            project_id = str(record.get("project_id") or item.name)
            state_path = item / "state.json"
            if not state_path.exists():
                continue
            snapshot = self.load_snapshot(project_id)
            results.append(
                {
                    "project_id": project_id,
                    "name": record.get("name"),
                    "folder_name": item.name,
                    "workspace_root": record.get("workspace_root"),
                    "snapshot_version": snapshot.get("snapshot_version", 0),
                    "last_audit_seq": snapshot.get("last_audit_seq", 0),
                    "current_node_id": snapshot["tree_state"].get("current_node_id"),
                    "current_gate_id": snapshot["tree_state"].get("current_gate_id"),
                }
            )
        return results

    def _tx_file_name(self) -> str:
        return f"pending_{new_id('tx')}.json"

    def recover_pending_transactions(self, project_id: str) -> None:
        tx_dir = self._tx_dir(project_id)
        tx_dir.mkdir(parents=True, exist_ok=True)
        state_path = self._state_path(project_id)
        if not state_path.exists():
            return
        state = self._read_json(state_path)
        marker_blueprints: list[dict[str, Any]] = []

        for tx_path in sorted(tx_dir.glob("pending_*.json")):
            tx_data = self._read_json(tx_path)
            tx_snapshot = tx_data.get("snapshot", {})
            tx_audit_events = tx_data.get("audit_events", [])
            tx_version = int(tx_snapshot.get("snapshot_version", 0))
            state_version = int(state.get("snapshot_version", 0))

            missing_events = self._missing_tx_events(project_id, tx_audit_events)
            if tx_version <= state_version:
                if missing_events:
                    self._append_ndjson(self._audit_path(project_id), missing_events)
                    marker_blueprints.append(
                        {
                            "type": "RECOVERED_FROM_TX",
                            "payload": {
                                "tx_file": tx_path.name,
                                "mode": "audit_repaired",
                                "phase_marker": "recovered_from_tx",
                            },
                        }
                    )
                    inc("tx_recovery_total")
                tx_path.unlink(missing_ok=True)
                continue

            if missing_events:
                self._append_ndjson(self._audit_path(project_id), missing_events)

            self._atomic_write_json(state_path, tx_snapshot)
            state = tx_snapshot
            tx_path.unlink(missing_ok=True)
            marker_blueprints.append(
                {
                    "type": "RECOVERED_FROM_TX",
                    "payload": {
                        "tx_file": tx_path.name,
                        "snapshot_version_restored": tx_version,
                        "phase_marker": "recovered_from_tx",
                    },
                }
            )
            inc("tx_recovery_total")

        if marker_blueprints:
            self.append_raw_marker_events(project_id, marker_blueprints)
        self._reconcile_state_audit_cursor(project_id, emit_marker=True)

    def _reconcile_state_audit_cursor(self, project_id: str, emit_marker: bool = False) -> None:
        state_path = self._state_path(project_id)
        if not state_path.exists():
            return
        snapshot = self._read_json(state_path)
        old_seq = int(snapshot.get("last_audit_seq", 0))
        tail_seq = self._last_audit_seq(project_id)
        if old_seq == tail_seq:
            return

        snapshot["last_audit_seq"] = tail_seq
        snapshot["updated_at"] = utc_now()
        self._atomic_write_json(state_path, snapshot)

        if emit_marker:
            marker_events = self.append_raw_marker_events(
                project_id,
                [
                    {
                        "type": "AUDIT_RECONCILED",
                        "payload": {
                            "old_seq": old_seq,
                            "new_seq": tail_seq,
                            "phase_marker": "audit_reconciled",
                        },
                    }
                ],
            )
            if marker_events:
                self.logger.info(
                    "audit_reconciled",
                    extra={
                        "project_id": project_id,
                        "old_seq": old_seq,
                        "new_seq": marker_events[-1]["seq"],
                    },
                )

    def load_snapshot(self, project_id: str) -> dict[str, Any]:
        self.recover_pending_transactions(project_id)
        snapshot = self._normalize_snapshot(self._read_json(self._state_path(project_id)))
        schema_version = str(snapshot.get("schema_version", "1"))
        if schema_version == CURRENT_SCHEMA_VERSION:
            return snapshot
        try:
            migrated = self._normalize_snapshot(migrate_snapshot(self.project_root(project_id), snapshot))
            self._atomic_write_json(self._state_path(project_id), migrated)
            return migrated
        except NewerSchemaVersionError:
            raise
        except MigrationError as exc:
            self.append_raw_marker_events(
                project_id,
                [
                    {
                        "type": "MIGRATION_FAILED",
                        "payload": {
                            "from_version": schema_version,
                            "to_version": CURRENT_SCHEMA_VERSION,
                            "reason": str(exc),
                            "phase_marker": "migration_failed",
                        },
                    },
                    {
                        "type": "MIGRATION_RESTORED",
                        "payload": {
                            "restored_version": schema_version,
                            "phase_marker": "migration_restored",
                        },
                    },
                ],
            )
            return self._normalize_snapshot(self._read_json(self._state_path(project_id)))

    def iter_audit_since(self, project_id: str, from_seq: int = 0) -> list[dict[str, Any]]:
        audit_path = self._audit_path(project_id)
        if not audit_path.exists():
            return []
        events: list[dict[str, Any]] = []
        with audit_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                event = json.loads(line)
                if int(event.get("seq", 0)) > from_seq:
                    events.append(event)
        return events

    def commit_snapshot_with_events(
        self,
        project_id: str,
        updated_snapshot: dict[str, Any],
        event_blueprints: list[dict[str, Any]],
        use_atomic_tx: bool = True,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        current_snapshot = self.load_snapshot(project_id)
        next_snapshot_version = int(current_snapshot.get("snapshot_version", 0)) + 1
        next_seq = int(current_snapshot.get("last_audit_seq", 0)) + 1

        committed_events: list[dict[str, Any]] = []
        for blueprint in event_blueprints:
            committed_events.append(
                {
                    "seq": next_seq,
                    "event_id": new_id("evt"),
                    "timestamp": utc_now(),
                    "actor": blueprint.get("actor", "orchestrator"),
                    "type": blueprint["type"],
                    "payload": blueprint.get("payload", {}),
                    "project_id": project_id,
                    "node_id": blueprint.get("node_id"),
                    "gate_id": blueprint.get("gate_id"),
                }
            )
            next_seq += 1

        snapshot_to_write = self._normalize_snapshot(json.loads(json.dumps(updated_snapshot)))
        snapshot_to_write["snapshot_version"] = next_snapshot_version
        snapshot_to_write["last_audit_seq"] = committed_events[-1]["seq"] if committed_events else int(
            current_snapshot.get("last_audit_seq", 0)
        )
        snapshot_to_write["updated_at"] = utc_now()

        state_path = self._state_path(project_id)
        if use_atomic_tx:
            tx_payload = {"snapshot": snapshot_to_write, "audit_events": committed_events}
            tx_path = self._tx_dir(project_id) / self._tx_file_name()
            self._atomic_write_json(tx_path, tx_payload)

            if committed_events:
                self._append_ndjson(self._audit_path(project_id), committed_events)
            self._atomic_write_json(state_path, snapshot_to_write)
            tx_path.unlink(missing_ok=True)
        else:
            if committed_events:
                self._append_ndjson(self._audit_path(project_id), committed_events)
            self._atomic_write_json(state_path, snapshot_to_write)

        return snapshot_to_write, committed_events

    def _default_version_index(self) -> dict[str, Any]:
        return {
            "active_version_id": None,
            "versions": [],
        }

    def _next_version_id(self, index: dict[str, Any]) -> str:
        max_value = -1
        for item in index.get("versions", []):
            if not isinstance(item, dict):
                continue
            value = str(item.get("version_id", ""))
            if not value.startswith("v_"):
                continue
            try:
                parsed = int(value[2:])
            except Exception:
                continue
            max_value = max(max_value, parsed)
        return f"v_{max_value + 1}"

    def ensure_version_repository(
        self,
        project_id: str,
        snapshot: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_project_files(project_id)
        index_path = self._version_index_path(project_id)
        if index_path.exists():
            index = self._read_json(index_path)
            if isinstance(index.get("versions"), list):
                return index
            fallback_index = self._default_version_index()
            self._atomic_write_json(index_path, fallback_index)
            return fallback_index

        if snapshot is None:
            snapshot = self.load_snapshot(project_id)
        else:
            snapshot = self._normalize_snapshot(copy.deepcopy(snapshot))

        initial_record = {
            "version_id": "v_0",
            "parent_version_id": None,
            "snapshot_version": int(snapshot.get("snapshot_version", 0)),
            "trigger": "project_created",
            "trigger_node_id": "NODE_ROOT",
            "label": "Project initialized",
            "created_at": utc_now(),
            "is_active": True,
        }
        index = {
            "active_version_id": "v_0",
            "versions": [initial_record],
        }
        self._atomic_write_json(self._version_snapshot_path(project_id, "v_0"), snapshot)
        self._atomic_write_json(index_path, index)
        return index

    def save_version(
        self,
        project_id: str,
        snapshot: dict[str, Any],
        trigger: str,
        trigger_node_id: str | None = None,
        parent_version_id: str | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        index = self.ensure_version_repository(project_id)
        version_id = self._next_version_id(index)
        versions = index.get("versions", [])
        if not isinstance(versions, list):
            versions = []
            index["versions"] = versions

        effective_parent = parent_version_id
        if effective_parent is None:
            effective_parent = index.get("active_version_id")

        for item in versions:
            if isinstance(item, dict):
                item["is_active"] = False
        record = {
            "version_id": version_id,
            "parent_version_id": effective_parent,
            "snapshot_version": int(snapshot.get("snapshot_version", 0)),
            "trigger": str(trigger),
            "trigger_node_id": trigger_node_id,
            "label": (label or "State updated").strip() or "State updated",
            "created_at": utc_now(),
            "is_active": True,
        }
        versions.append(record)
        index["active_version_id"] = version_id

        normalized_snapshot = self._normalize_snapshot(copy.deepcopy(snapshot))
        self._atomic_write_json(
            self._version_snapshot_path(project_id, version_id),
            normalized_snapshot,
        )
        self._atomic_write_json(self._version_index_path(project_id), index)
        return record

    def list_versions(self, project_id: str) -> dict[str, Any]:
        index = self.ensure_version_repository(project_id)
        versions = index.get("versions", [])
        if not isinstance(versions, list):
            versions = []
        return {
            "active_version_id": index.get("active_version_id"),
            "versions": versions,
        }

    def load_version_snapshot(self, project_id: str, version_id: str) -> dict[str, Any]:
        index = self.ensure_version_repository(project_id)
        versions = index.get("versions", [])
        known_ids = {
            item.get("version_id")
            for item in versions
            if isinstance(item, dict) and isinstance(item.get("version_id"), str)
        }
        if version_id not in known_ids:
            raise ValueError(f"Version {version_id} not found")
        path = self._version_snapshot_path(project_id, version_id)
        if not path.exists():
            raise ValueError(f"Version snapshot {version_id} is missing")
        return self._normalize_snapshot(self._read_json(path))

    def create_gate_checkpoint(self, project_id: str, gate_id: str, snapshot_version: int) -> Path:
        checkpoint_path = self._checkpoint_state_dir(project_id) / (
            f"gate_{gate_id}_{snapshot_version}.json"
        )
        shutil.copyfile(self._state_path(project_id), checkpoint_path)
        return checkpoint_path

    def restore_checkpoint(self, project_id: str, target_gate_id: str) -> dict[str, Any]:
        pattern = re.compile(rf"^gate_{re.escape(target_gate_id)}_(\d+)\.json$")
        candidates: list[tuple[int, Path]] = []
        for path in self._checkpoint_state_dir(project_id).glob(f"gate_{target_gate_id}_*.json"):
            match = pattern.match(path.name)
            if not match:
                continue
            candidates.append((int(match.group(1)), path))
        if not candidates:
            raise ValueError(f"No checkpoint found for gate {target_gate_id}")
        candidates.sort(key=lambda item: item[0], reverse=True)
        checkpoint_path = candidates[0][1]
        return self._read_json(checkpoint_path)

    def append_decisions(self, project_id: str, decisions: list[Any]) -> None:
        rows = [{"timestamp": utc_now(), "decision": item} for item in decisions]
        if rows:
            self._append_ndjson(self.project_root(project_id) / "decisions.ndjson", rows)

    def append_adrs(self, project_id: str, adrs: list[Any]) -> None:
        rows = [{"timestamp": utc_now(), "adr": item} for item in adrs]
        if rows:
            self._append_ndjson(self.project_root(project_id) / "adrs.ndjson", rows)

    def apply_gate_run_retention(
        self, project_id: str, snapshot: dict[str, Any]
    ) -> tuple[dict[str, Any], int]:
        gate_runs = snapshot.get("gate_runs", [])
        if not isinstance(gate_runs, list):
            return snapshot, 0

        sticky = [
            item
            for item in gate_runs
            if str(item.get("status", "")).upper() in {"IN_PROGRESS", "FAIL"}
        ]
        completed = [
            item
            for item in gate_runs
            if str(item.get("status", "")).upper() not in {"IN_PROGRESS", "FAIL"}
        ]
        if len(completed) <= 100:
            return snapshot, 0

        completed_sorted = sorted(
            completed, key=lambda item: item.get("updated_at", item.get("created_at", ""))
        )
        archive = completed_sorted[:-100]
        keep = completed_sorted[-100:]
        if archive:
            self._append_ndjson(self._archive_path(project_id), archive)
            snapshot["gate_runs"] = sticky + keep
            return snapshot, len(archive)
        return snapshot, 0

    def write_runtime_checkpoint(self, project_id: str, payload: dict[str, Any]) -> Path:
        runtime_dir = self._runtime_checkpoint_dir(project_id)
        runtime_dir.mkdir(parents=True, exist_ok=True)
        checkpoint_id = new_id("runtime")
        checkpoint_path = runtime_dir / f"{checkpoint_id}.json"
        self._atomic_write_json(
            checkpoint_path,
            {
                "checkpoint_id": checkpoint_id,
                "created_at": utc_now(),
                "payload": payload,
            },
        )
        return checkpoint_path

    def latest_runtime_checkpoint(self, project_id: str) -> dict[str, Any] | None:
        runtime_dir = self._runtime_checkpoint_dir(project_id)
        if not runtime_dir.exists():
            return None
        candidates = sorted(runtime_dir.glob("runtime_*.json"))
        if not candidates:
            return None
        return self._read_json(candidates[-1])

    def clear_project_runtime_state(self, project_id: str) -> None:
        state_dir = self._checkpoint_state_dir(project_id)
        runtime_dir = self._runtime_checkpoint_dir(project_id)
        tx_dir = self._tx_dir(project_id)
        for target in [state_dir, runtime_dir, tx_dir]:
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
