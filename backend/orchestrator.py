from __future__ import annotations

import copy
from typing import Any

from .context_projection import (
    project_finish_task_context,
    project_planning_context,
    project_task_context,
)
from .envelope import validate_envelope
from .envelope_handlers import classify_blocker, classify_status, route_blocker
from .fsm import assert_node_transition
from .models import new_id, utc_now
from .node_title_planner import NodeTitlePlanner
from .observability import get_logger, inc
from .storage import Storage
from .worker_adapter import WorkerAdapter


class ConflictError(RuntimeError):
    def __init__(
        self,
        message: str,
        running_gate_id: str | None = None,
        reason: str = "gate_already_running",
        blocking_action: str | None = None,
        blocking_node_id: str | None = None,
        retry_hint: str = "wait_completion",
    ) -> None:
        super().__init__(message)
        self.running_gate_id = running_gate_id
        self.reason = reason
        self.blocking_action = blocking_action
        self.blocking_node_id = blocking_node_id
        self.retry_hint = retry_hint


class NotFoundError(RuntimeError):
    pass


class SplitConflictError(RuntimeError):
    def __init__(self, message: str, blocking_child_ids: list[str]) -> None:
        super().__init__(message)
        self.blocking_child_ids = list(blocking_child_ids)


class Orchestrator:
    def __init__(
        self,
        storage: Storage,
        worker_adapter,
        interpreter,
        node_title_planner: NodeTitlePlanner | None = None,
    ) -> None:
        self.storage = storage
        if isinstance(worker_adapter, WorkerAdapter):
            self.worker_adapter = worker_adapter
        else:
            self.worker_adapter = WorkerAdapter(
                worker_override=worker_adapter,
            )
        self.interpreter = interpreter
        self.node_title_planner = node_title_planner or NodeTitlePlanner()
        self.logger = get_logger("planningtree.orchestrator")

    def create_project(
        self,
        name: str,
        workspace_root: str,
        original_intent: str | None = None,
        why: str | None = None,
        root_prompt: str | None = None,
        root_context: dict[str, Any] | None = None,
    ) -> str:
        return self.storage.create_project(
            name=name,
            workspace_root=workspace_root,
            original_intent=original_intent,
            why=why,
            root_prompt=root_prompt,
            root_context=root_context,
        )

    def list_projects(self) -> list[dict[str, Any]]:
        return self.storage.list_projects()

    def get_snapshot(self, project_id: str) -> dict[str, Any]:
        return self.storage.load_snapshot(project_id)

    def _find_node(self, snapshot: dict[str, Any], node_id: str) -> dict[str, Any]:
        for node in snapshot["tree_state"]["node_registry"]:
            if node["id"] == node_id:
                return node
        raise NotFoundError(f"Node {node_id} was not found")

    def _node_index(self, snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {
            node["id"]: node
            for node in snapshot["tree_state"]["node_registry"]
            if isinstance(node, dict) and node.get("id")
        }

    def _active_child_nodes(
        self, snapshot: dict[str, Any], parent_node_id: str
    ) -> list[dict[str, Any]]:
        node_by_id = self._node_index(snapshot)
        parent = node_by_id.get(parent_node_id)
        if parent is None:
            return []
        result: list[dict[str, Any]] = []
        for child_id in parent.get("children_ids", []):
            child = node_by_id.get(child_id)
            if child is None:
                continue
            if child.get("is_superseded"):
                continue
            result.append(child)
        return result

    def _assert_leaf_node_for_execution(self, snapshot: dict[str, Any], node_id: str) -> None:
        active_children = self._active_child_nodes(snapshot, node_id)
        if active_children:
            raise ValueError(f"Node {node_id} has active children; execute a leaf node")

    def _has_running_descendant(self, snapshot: dict[str, Any], node_id: str) -> tuple[bool, list[str]]:
        node_by_id = self._node_index(snapshot)
        start = node_by_id.get(node_id)
        if start is None:
            return False, []
        queue = list(start.get("children_ids", []))
        visited: set[str] = set()
        running_ids: list[str] = []
        while queue:
            current_id = queue.pop(0)
            if current_id in visited:
                continue
            visited.add(current_id)
            node = node_by_id.get(current_id)
            if node is None:
                continue
            if node.get("is_superseded"):
                continue
            if node.get("status") == "running":
                running_ids.append(current_id)
            queue.extend(
                child_id
                for child_id in node.get("children_ids", [])
                if isinstance(child_id, str)
            )
        return bool(running_ids), running_ids

    def _version_label(
        self,
        trigger: str,
        snapshot: dict[str, Any],
        trigger_node_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> str:
        extra = extra or {}
        resolved_node: dict[str, Any] | None = None
        if trigger_node_id:
            try:
                resolved_node = self._find_node(snapshot, trigger_node_id)
            except NotFoundError:
                resolved_node = None
        if trigger == "project_created":
            return "Project initialized"
        if trigger == "split_node":
            name = (
                self.compute_display_name(resolved_node)
                if isinstance(resolved_node, dict)
                else trigger_node_id or "node"
            )
            mode = str(extra.get("mode", "")).strip()
            return f"Split {name}{f' ({mode})' if mode else ''}"
        if trigger == "close_node":
            name = (
                self.compute_display_name(resolved_node)
                if isinstance(resolved_node, dict)
                else trigger_node_id or "node"
            )
            return f"Closed {name}"
        if trigger == "gate_rollback":
            gate_id = str(extra.get("gate_id", "")).strip()
            return f"Gate rollback to {gate_id or 'checkpoint'}"
        if trigger == "rollback_restore":
            source_version = str(extra.get("source_version_id", "")).strip()
            return f"Restored from {source_version or 'version'}"
        if trigger == "reset_project":
            return "Project reset"
        if trigger == "update_node_prompt":
            name = (
                self.compute_display_name(resolved_node)
                if isinstance(resolved_node, dict)
                else trigger_node_id or "node"
            )
            return f"Updated prompt for {name}"
        return "State updated"

    def _record_version(
        self,
        project_id: str,
        snapshot: dict[str, Any],
        trigger: str,
        trigger_node_id: str | None = None,
        parent_version_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
        version_record = self.storage.save_version(
            project_id=project_id,
            snapshot=snapshot,
            trigger=trigger,
            trigger_node_id=trigger_node_id,
            parent_version_id=parent_version_id,
            label=self._version_label(
                trigger=trigger,
                snapshot=snapshot,
                trigger_node_id=trigger_node_id,
                extra=extra,
            ),
        )
        version_events = self.storage.append_raw_marker_events(
            project_id,
            [
                {
                    "type": "VERSION_CREATED",
                    "node_id": trigger_node_id,
                    "payload": version_record,
                }
            ],
        )
        refreshed_snapshot = self.storage.load_snapshot(project_id)
        return version_record, version_events, refreshed_snapshot

    def _phase_label(self, phase_key: str | None) -> str:
        if phase_key == "A":
            return "Fake/Walk"
        if phase_key == "B":
            return "Real/Connect"
        if phase_key == "C":
            return "Harden"
        if phase_key == "D":
            return "Refinement"
        if phase_key == "E":
            return "Polish"
        if isinstance(phase_key, str) and phase_key.strip():
            return f"Phase {phase_key.strip()}"
        return ""

    def _fallback_short_title(self, prompt: str, phase_key: str | None = None) -> str:
        phase_label = self._phase_label(phase_key)
        if phase_label:
            return phase_label
        text = " ".join(str(prompt or "").replace("\n", " ").split())
        if not text:
            return "Untitled Node"
        words = [part for part in text.split(" ") if part]
        return " ".join(words[:4]).strip() or "Untitled Node"

    def _format_display_name(self, hierarchical_number: str, short_title: str) -> str:
        number = str(hierarchical_number or "").strip()
        title = str(short_title or "").strip() or "Untitled Node"
        if number:
            return f"{number} · {title}"
        return title

    def _type_label(self, node: dict[str, Any]) -> str:
        if node.get("id") == "NODE_ROOT" or node.get("parent_id") is None:
            return "Root"
        node_type = str(node.get("type", "task"))
        if node_type == "epic":
            return "Epic"
        if node_type == "phase":
            return "Phase"
        if node_type == "task" and node.get("transition_type") == "NEW_SCOPE":
            return "Slice"
        return "Task"

    def _next_numeric_child_number(self, parent_number: str, position: int) -> str:
        if parent_number:
            return f"{parent_number}.{position}"
        return str(position)

    def _phase_key_for_node(self, node: dict[str, Any], node_by_id: dict[str, dict[str, Any]]) -> str | None:
        metadata_identity = self._ws_identity_from_split_metadata(node)
        if metadata_identity is not None:
            _, phase = metadata_identity
            if phase in {"A", "B", "C", "D", "E"}:
                return phase
        if node.get("type") != "phase":
            return None
        phase_depth = 1
        parent_id = node.get("parent_id")
        while parent_id:
            parent = node_by_id.get(parent_id)
            if parent is None:
                break
            parent_identity = self._ws_identity_from_split_metadata(parent)
            if parent_identity is not None:
                _, parent_phase = parent_identity
                if parent_phase in {"A", "B", "C", "D", "E"}:
                    phase_depth += 1
                else:
                    break
            elif parent.get("type") == "phase":
                phase_depth += 1
            elif parent.get("type") == "epic":
                break
            parent_id = parent.get("parent_id")
        return {1: "A", 2: "B", 3: "C", 4: "D", 5: "E"}.get(phase_depth)

    def _find_epic_anchor_number(
        self,
        node: dict[str, Any],
        node_by_id: dict[str, dict[str, Any]],
        epic_id_hint: str | None = None,
    ) -> str:
        if epic_id_hint:
            for item in node_by_id.values():
                identity = self._ws_identity_from_split_metadata(item)
                if identity is None:
                    continue
                identity_epic_id, identity_phase = identity
                if identity_epic_id == epic_id_hint and identity_phase is None:
                    return str(item.get("hierarchical_number", "")).strip()

        current = node
        parent_id = current.get("parent_id")
        while parent_id:
            parent = node_by_id.get(parent_id)
            if parent is None:
                break
            if parent.get("type") == "epic":
                return str(parent.get("hierarchical_number", "")).strip()
            parent_id = parent.get("parent_id")
        return ""

    def _assign_node_naming(
        self,
        node: dict[str, Any],
        hierarchical_number: str,
        short_title: str,
    ) -> None:
        node["hierarchical_number"] = str(hierarchical_number or "").strip()
        node["short_title"] = str(short_title or "").strip() or "Untitled Node"

    def _generate_short_titles(
        self,
        entries: list[dict[str, Any]],
    ) -> dict[str, str]:
        if not entries:
            return {}
        raw = self.node_title_planner.generate_titles(entries)
        resolved: dict[str, str] = {}
        for item in entries:
            node_key = str(item.get("node_key", "")).strip()
            if not node_key:
                continue
            phase_key = item.get("phase_key")
            phase = str(phase_key).strip() if isinstance(phase_key, str) else None
            prompt = str(item.get("node_prompt", ""))
            title = raw.get(node_key)
            if isinstance(title, str) and title.strip():
                resolved[node_key] = title.strip()
            else:
                resolved[node_key] = self._fallback_short_title(prompt, phase)
        return resolved

    def _normalize_or_rebuild_node_naming(self, snapshot: dict[str, Any]) -> None:
        node_by_id = self._node_index(snapshot)
        root = node_by_id.get("NODE_ROOT")
        if root is not None:
            root["hierarchical_number"] = ""
            root["short_title"] = "Root"

        for parent in snapshot["tree_state"].get("node_registry", []):
            if not isinstance(parent, dict):
                continue
            parent_number = str(parent.get("hierarchical_number", "")).strip()
            active_children: list[dict[str, Any]] = []
            for child_id in parent.get("children_ids", []):
                child = node_by_id.get(child_id)
                if child is None:
                    continue
                if child.get("is_superseded"):
                    continue
                active_children.append(child)

            for index, child in enumerate(active_children, start=1):
                existing_number = str(child.get("hierarchical_number", "")).strip()
                if child.get("type") == "phase":
                    identity = self._ws_identity_from_split_metadata(child)
                    epic_id_hint = identity[0] if identity is not None else None
                    anchor = self._find_epic_anchor_number(child, node_by_id, epic_id_hint=epic_id_hint)
                    if not anchor:
                        anchor = parent_number
                    phase_key = self._phase_key_for_node(child, node_by_id)
                    computed = f"{anchor}.{phase_key}" if anchor and phase_key else existing_number
                else:
                    computed = self._next_numeric_child_number(parent_number, index)

                if not existing_number and computed:
                    child["hierarchical_number"] = computed

                existing_title = str(child.get("short_title", "")).strip()
                if not existing_title:
                    prompt = str(child.get("prompt", ""))
                    phase_key = self._phase_key_for_node(child, node_by_id)
                    child["short_title"] = self._fallback_short_title(prompt, phase_key)

    def compute_display_name(self, node: dict[str, Any]) -> str:
        return self._format_display_name(
            str(node.get("hierarchical_number", "")).strip(),
            str(node.get("short_title", "")).strip(),
        )

    def compute_full_path(self, snapshot: dict[str, Any], node_id: str) -> str:
        node_by_id = self._node_index(snapshot)
        current = node_by_id.get(node_id)
        if current is None:
            raise NotFoundError(f"Node {node_id} was not found")
        segments: list[str] = []
        visited: set[str] = set()
        while current is not None:
            current_id = str(current.get("id", ""))
            if current_id in visited:
                break
            visited.add(current_id)
            type_label = self._type_label(current)
            if current_id == "NODE_ROOT":
                segments.append("Root")
            else:
                display = self.compute_display_name(current)
                segments.append(f"{type_label} {display}")
            parent_id = current.get("parent_id")
            if not parent_id:
                break
            current = node_by_id.get(parent_id)
        return " > ".join(reversed(segments))

    def _recompute_sibling_contract_snapshots(self, snapshot: dict[str, Any]) -> None:
        master_contract = snapshot["persistent_layer"].get("master_contract") or {}
        contract_version = (
            master_contract.get("version")
            if isinstance(master_contract, dict)
            else None
        )
        registry = snapshot["tree_state"]["node_registry"]
        node_by_id = self._node_index(snapshot)
        snapshot_items: list[dict[str, Any]] = []
        for parent in registry:
            if not isinstance(parent, dict):
                continue
            children = parent.get("children_ids", [])
            if not isinstance(children, list) or not children:
                continue
            parent_id = parent.get("id")
            for child_id in children:
                child = node_by_id.get(child_id)
                if child is None:
                    continue
                if child.get("is_superseded"):
                    continue
                gate_ids = [
                    gate.get("gate_id")
                    for gate in child.get("gate_plan", [])
                    if isinstance(gate, dict) and gate.get("gate_id")
                ]
                snapshot_items.append(
                    {
                        "parent_node_id": parent_id,
                        "sibling_node_id": child_id,
                        "sibling_status": child.get("status"),
                        "gate_ids": gate_ids,
                        "contract_version": contract_version,
                        "captured_snapshot_version": snapshot.get("snapshot_version", 0),
                        "captured_audit_seq": snapshot.get("last_audit_seq", 0),
                        "captured_at": utc_now(),
                    }
                )
        snapshot["working_layer"]["sibling_contract_snapshots"] = snapshot_items

    def create_node(
        self,
        project_id: str,
        parent_id: str | None,
        node_type: str,
        goal_parse: dict[str, Any],
        transition_type: str,
        planning_mode: str | None,
    ) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        if parent_id is None:
            parent_id = "NODE_ROOT"
        parent = self._find_node(snapshot, parent_id)
        active_children = self._active_child_nodes(snapshot, parent_id)
        node_id = new_id("NODE")
        prompt = ""
        if isinstance(goal_parse, dict):
            what = goal_parse.get("what")
            if isinstance(what, str):
                prompt = what
        node = {
            "id": node_id,
            "type": node_type,
            "status": "draft",
            "parent_id": parent_id,
            "children_ids": [],
            "transition_type": transition_type,
            "planning_mode": planning_mode,
            "depth": int(parent.get("depth", 0)) + 1,
            "prompt": prompt,
            "goal_parse": goal_parse or {},
            "references": [],
            "gate_plan": [],
            "node_summary_ref": None,
            "is_superseded": False,
            "superseded_by": None,
            "split_revision": 1,
            "split_metadata": None,
            "hierarchical_number": "",
            "short_title": "",
        }

        parent_number = str(parent.get("hierarchical_number", "")).strip()
        active_position = len(active_children) + 1
        if node_type == "phase":
            node_by_id = self._node_index(snapshot)
            anchor = self._find_epic_anchor_number(parent, node_by_id)
            if not anchor:
                anchor = parent_number
            phase_letter = chr(ord("A") + max(0, active_position - 1))
            node_number = f"{anchor}.{phase_letter}" if anchor else phase_letter
            phase_key: str | None = phase_letter
        else:
            node_number = self._next_numeric_child_number(parent_number, active_position)
            phase_key = None

        titles = self._generate_short_titles(
            [
                {
                    "node_key": node_id,
                    "node_prompt": prompt,
                    "node_type": node_type,
                    "phase_key": phase_key,
                }
            ]
        )
        self._assign_node_naming(node, node_number, titles.get(node_id, ""))
        updated = copy.deepcopy(snapshot)
        updated_parent = self._find_node(updated, parent_id)
        updated_parent["children_ids"].append(node_id)
        updated["tree_state"]["node_registry"].append(node)
        updated["tree_state"]["current_node_id"] = node_id
        updated["tree_state"]["current_gate_id"] = None
        self._normalize_or_rebuild_node_naming(updated)
        self._recompute_sibling_contract_snapshots(updated)

        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            [
                {
                    "type": "NODE_CREATED",
                    "node_id": node_id,
                    "payload": {
                        "parent_id": parent_id,
                        "transition_type": transition_type,
                        "planning_mode": planning_mode,
                    },
                }
            ],
            use_atomic_tx=True,
        )
        version_record, version_events, refreshed_snapshot = self._record_version(
            project_id=project_id,
            snapshot=committed_snapshot,
            trigger="update_node_prompt",
            trigger_node_id=node_id,
        )
        return {
            "node_id": node_id,
            "version_id": version_record.get("version_id"),
            "snapshot": refreshed_snapshot,
            "events": events + version_events,
        }

    def update_node_prompt(self, project_id: str, node_id: str, prompt: str) -> dict[str, Any]:
        normalized_prompt = str(prompt or "").strip()
        if not normalized_prompt:
            raise ValueError("prompt is required")

        snapshot = self.storage.load_snapshot(project_id)
        node = self._find_node(snapshot, node_id)
        if node.get("status") == "running":
            raise ValueError(f"Node {node_id} is running and cannot be edited")
        if node.get("status") == "closed":
            raise ValueError(f"Node {node_id} is closed and cannot be edited")

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        updated_node["prompt"] = normalized_prompt
        goal_parse = updated_node.get("goal_parse")
        if not isinstance(goal_parse, dict):
            goal_parse = {}
            updated_node["goal_parse"] = goal_parse
        goal_parse["what"] = normalized_prompt
        updated["tree_state"]["current_node_id"] = node_id
        self._normalize_or_rebuild_node_naming(updated)

        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            [
                {
                    "type": "NODE_UPDATED",
                    "node_id": node_id,
                    "payload": {"field": "prompt"},
                }
            ],
            use_atomic_tx=True,
        )
        return {
            "node_id": node_id,
            "snapshot": committed_snapshot,
            "events": events,
        }

    def _build_prior_node_summaries_compact(
        self, snapshot: dict[str, Any], node_id: str, max_items: int = 5
    ) -> list[dict[str, Any]]:
        node = self._find_node(snapshot, node_id)
        parent_id = node.get("parent_id")
        if not parent_id:
            return []
        node_by_id = self._node_index(snapshot)
        parent = node_by_id.get(parent_id)
        if parent is None:
            return []
        summaries_index = {
            (item.get("summary_ref") or item.get("summary_id")): item
            for item in snapshot.get("persistent_layer", {}).get("node_summaries", [])
            if isinstance(item, dict) and (item.get("summary_ref") or item.get("summary_id"))
        }
        compact: list[dict[str, Any]] = []
        for sibling_id in parent.get("children_ids", []):
            if sibling_id == node_id:
                continue
            sibling = node_by_id.get(sibling_id)
            if sibling is None:
                continue
            if sibling.get("is_superseded"):
                continue
            if sibling.get("status") != "closed":
                continue
            summary_ref = sibling.get("node_summary_ref")
            summary = summaries_index.get(summary_ref, {})
            compact.append(
                {
                    "node_id": sibling_id,
                    "goal_achieved": summary.get("goal_achieved", ""),
                    "key_decision_refs": summary.get("key_decisions", []),
                    "assumptions_unverified": summary.get("assumptions_unverified", []),
                }
            )
        return compact[-max_items:]

    def _ws_identity_from_split_metadata(self, node: dict[str, Any]) -> tuple[str, str | None] | None:
        split_metadata = node.get("split_metadata")
        if not isinstance(split_metadata, dict):
            return None
        ws_identity = split_metadata.get("ws_identity")
        if not isinstance(ws_identity, dict):
            return None
        epic_id = ws_identity.get("epic_id")
        if not isinstance(epic_id, str) or not epic_id.strip():
            return None
        phase_value = ws_identity.get("phase")
        phase: str | None
        if phase_value is None:
            phase = None
        elif isinstance(phase_value, str) and phase_value in {"A", "B", "C", "D", "E"}:
            phase = phase_value
        else:
            phase = None
        return epic_id.strip(), phase

    def _resolve_ws_identity(
        self,
        node_id: str,
        node_by_id: dict[str, dict[str, Any]],
    ) -> tuple[str, str | None] | None:
        node = node_by_id.get(node_id)
        if node is None:
            return None
        metadata_identity = self._ws_identity_from_split_metadata(node)
        if metadata_identity is not None:
            return metadata_identity

        current = node
        phase_depth = 0
        if current.get("type") == "phase":
            phase_depth = 1

        parent_id = current.get("parent_id")
        while parent_id:
            parent = node_by_id.get(parent_id)
            if parent is None:
                break
            parent_identity = self._ws_identity_from_split_metadata(parent)
            if parent_identity is not None:
                epic_id, _ = parent_identity
                if phase_depth <= 0:
                    return epic_id, None
                phase = {1: "A", 2: "B", 3: "C", 4: "D", 5: "E"}.get(phase_depth)
                return epic_id, phase
            if parent.get("type") == "epic":
                epic_id = str(parent.get("id", "")).strip() or "WS-LEGACY"
                if phase_depth <= 0:
                    return epic_id, None
                phase = {1: "A", 2: "B", 3: "C", 4: "D", 5: "E"}.get(phase_depth)
                return epic_id, phase
            if parent.get("type") == "phase":
                phase_depth += 1
            parent_id = parent.get("parent_id")
        return None

    def _build_prior_phase_summaries(
        self, snapshot: dict[str, Any], node_id: str, max_items: int = 5
    ) -> list[dict[str, Any]]:
        node_by_id = self._node_index(snapshot)
        summaries_index = {
            (item.get("summary_ref") or item.get("summary_id")): item
            for item in snapshot.get("persistent_layer", {}).get("node_summaries", [])
            if isinstance(item, dict) and (item.get("summary_ref") or item.get("summary_id"))
        }
        result: list[dict[str, Any]] = []
        current = node_by_id.get(node_id)
        visited: set[str] = set()
        while current is not None:
            parent_id = current.get("parent_id")
            if not parent_id or parent_id in visited:
                break
            visited.add(parent_id)
            ancestor = node_by_id.get(parent_id)
            if ancestor is None:
                break
            if ancestor.get("status") == "closed":
                identity = self._resolve_ws_identity(str(ancestor.get("id")), node_by_id)
                if identity is not None:
                    epic_id, phase = identity
                    if phase in {"A", "B", "C", "D", "E"}:
                        summary = summaries_index.get(ancestor.get("node_summary_ref"), {})
                        surfaces_proved = summary.get("surfaces_proved", [])
                        if not isinstance(surfaces_proved, list):
                            surfaces_proved = []
                        result.append(
                            {
                                "node_id": ancestor.get("id"),
                                "epic_id": epic_id,
                                "phase": phase,
                                "goal_achieved": summary.get(
                                    "goal_achieved",
                                    ancestor.get("goal_parse", {}).get("what", ""),
                                ),
                                "surfaces_proved": [
                                    item
                                    for item in surfaces_proved
                                    if isinstance(item, str) and item.strip()
                                ],
                            }
                        )
            current = ancestor
        if len(result) > max_items:
            result = result[:max_items]
        return list(reversed(result))

    def _build_parent_chain_prompts(
        self,
        snapshot: dict[str, Any],
        node_id: str,
        max_depth: int = 6,
    ) -> tuple[list[str], int, bool]:
        node_by_id = self._node_index(snapshot)
        current = node_by_id.get(node_id)
        if current is None:
            return [], 0, False

        chain: list[str] = []
        parent_id = current.get("parent_id")
        while isinstance(parent_id, str):
            if parent_id == "NODE_ROOT":
                break
            parent = node_by_id.get(parent_id)
            if parent is None:
                break
            prompt = str(parent.get("prompt", "")).strip()
            if not prompt:
                goal_parse = parent.get("goal_parse", {})
                if isinstance(goal_parse, dict):
                    prompt = str(goal_parse.get("what", "")).strip()
            if prompt:
                chain.append(prompt)
            parent_id = parent.get("parent_id")

        chain = list(reversed(chain))
        depth = len(chain)
        truncated = depth > max_depth
        if truncated:
            chain = [chain[0], *chain[-5:]]
        return chain, depth, truncated

    def _merge_split_metadata(
        self, node: dict[str, Any], updates: dict[str, Any]
    ) -> dict[str, Any]:
        existing = node.get("split_metadata")
        if isinstance(existing, dict):
            merged = copy.deepcopy(existing)
        else:
            merged = {}
        merged.update(updates)
        node["split_metadata"] = merged
        return merged

    def _new_split_node(
        self,
        parent: dict[str, Any],
        prompt: str,
        node_type: str,
        transition_type: str,
        planning_mode: str | None,
        goal_parse_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        node_id = new_id("NODE")
        goal_parse = {"what": prompt}
        if goal_parse_extra:
            goal_parse.update(goal_parse_extra)
        return {
            "id": node_id,
            "type": node_type,
            "status": "draft",
            "parent_id": parent.get("id"),
            "children_ids": [],
            "transition_type": transition_type,
            "planning_mode": planning_mode,
            "depth": int(parent.get("depth", 0)) + 1,
            "prompt": prompt,
            "goal_parse": goal_parse,
            "references": [],
            "gate_plan": [],
            "node_summary_ref": None,
            "is_superseded": False,
            "superseded_by": None,
            "split_revision": 1,
            "split_metadata": None,
            "hierarchical_number": "",
            "short_title": "",
        }

    def _validate_split_mode(self, mode: str) -> str:
        normalized = str(mode or "").strip().lower()
        if normalized in {"walking_skeleton", "ws"}:
            return "walking_skeleton"
        if normalized in {"slice"}:
            return "slice"
        raise ValueError("mode must be walking_skeleton or slice")

    def split_node(
        self,
        project_id: str,
        node_id: str,
        mode: str,
        prompt_override: str | None = None,
        confirmed: bool = False,
        progress_callback: Any | None = None,
    ) -> dict[str, Any]:
        split_mode = self._validate_split_mode(mode)
        snapshot = self.storage.load_snapshot(project_id)
        node = self._find_node(snapshot, node_id)

        if node.get("status") in {"locked", "running", "blocked"}:
            raise ValueError(f"Node {node_id} cannot be split in status {node.get('status')}")
        if node.get("status") == "closed":
            raise ValueError(f"Node {node_id} is closed and cannot be split")

        effective_prompt = str(prompt_override or node.get("prompt") or "").strip()
        if not effective_prompt:
            goal_parse = node.get("goal_parse", {})
            if isinstance(goal_parse, dict):
                what = goal_parse.get("what")
                if isinstance(what, str):
                    effective_prompt = what.strip()
        if not effective_prompt:
            raise ValueError(f"Node {node_id} does not have a prompt to split")

        parent_chain_prompts, parent_chain_depth, parent_chain_truncated = (
            self._build_parent_chain_prompts(snapshot, node_id)
        )
        split_context = {
            "mode": "split",
            "split_mode": split_mode,
            "project_id": project_id,
            "node_id": node_id,
            "root_prompt": snapshot.get("persistent_layer", {}).get(
                "root_prompt",
                snapshot.get("persistent_layer", {}).get("original_intent", ""),
            ),
            "root_intent": snapshot.get("persistent_layer", {}).get("original_intent", ""),
            "current_node_prompt": effective_prompt,
            "tree_depth": int(node.get("depth", 0)),
            "existing_children_count": len(self._active_child_nodes(snapshot, node_id)),
            "prior_node_summaries_compact": self._build_prior_node_summaries_compact(
                snapshot, node_id
            ),
            "prior_phase_summaries": self._build_prior_phase_summaries(snapshot, node_id),
            "parent_chain_prompts": parent_chain_prompts,
            "parent_chain_depth": parent_chain_depth,
            "parent_chain_truncated": parent_chain_truncated,
        }
        split_result = self.worker_adapter.split_node(split_context, progress_callback=progress_callback)
        planner_payload = split_result.get("split_result")
        if not isinstance(planner_payload, dict):
            raise ValueError("split planner must return split_result object")
        split_source = str(split_result.get("split_source", "fallback_error"))
        split_warnings = split_result.get("split_warnings", [])
        if not isinstance(split_warnings, list):
            split_warnings = []
        if parent_chain_truncated:
            split_warnings.append(
                {
                    "code": "parent_chain_truncated",
                    "message": "Parent chain was truncated to first + last five prompts.",
                    "recoverable": False,
                    "action_hint": "review_split_result",
                }
            )

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        updated_node["prompt"] = effective_prompt
        goal_parse = updated_node.get("goal_parse")
        if not isinstance(goal_parse, dict):
            goal_parse = {}
            updated_node["goal_parse"] = goal_parse
        goal_parse["what"] = effective_prompt
        updated_node["planning_mode"] = split_mode
        self._normalize_or_rebuild_node_naming(updated)

        active_children = self._active_child_nodes(updated, node_id)
        _, running_descendants = self._has_running_descendant(updated, node_id)
        blocking_child_ids = list(running_descendants)
        if blocking_child_ids:
            raise SplitConflictError(
                "Cannot re-split: running descendants exist",
                blocking_child_ids=blocking_child_ids,
            )
        if active_children and not confirmed:
            raise ValueError("Re-split requires confirmation")

        prior_revision = int(updated_node.get("split_revision", 1))
        next_revision = prior_revision + 1
        superseded_node_ids: list[str] = []
        for child in active_children:
            child["is_superseded"] = True
            child["superseded_by"] = next_revision
            superseded_node_ids.append(child["id"])

        created_node_ids: list[str] = []
        parent_children = updated_node.setdefault("children_ids", [])
        registry = updated["tree_state"]["node_registry"]
        parent_number = str(updated_node.get("hierarchical_number", "")).strip()
        title_requests: list[dict[str, Any]] = []
        created_nodes_by_id: dict[str, dict[str, Any]] = {}

        if split_mode == "walking_skeleton":
            epics_raw = planner_payload.get("epics", [])
            phases = planner_payload.get("phases_per_epic", {})
            if not isinstance(epics_raw, list) or not epics_raw:
                raise ValueError("walking_skeleton split_result must include epics")
            if not isinstance(phases, dict):
                raise ValueError("walking_skeleton split_result must include phases_per_epic")
            seen_epic_ids: set[str] = set()
            normalized_epics: list[dict[str, str]] = []
            for epic_index, epic_item in enumerate(epics_raw, start=1):
                if not isinstance(epic_item, dict):
                    raise ValueError("walking_skeleton epic item must be object")
                epic_id = str(epic_item.get("epic_id", "")).strip() or f"WS-{epic_index:02d}"
                if epic_id in seen_epic_ids:
                    raise ValueError(f"walking_skeleton epic_id duplicated: {epic_id}")
                seen_epic_ids.add(epic_id)
                epic_prompt = str(epic_item.get("prompt", "")).strip() or str(
                    epic_item.get("title", "")
                ).strip()
                epic_title = str(epic_item.get("title", epic_prompt)).strip()
                if not epic_prompt:
                    raise ValueError(f"walking_skeleton epic prompt missing for {epic_id}")
                if not epic_title:
                    epic_title = epic_prompt
                normalized_epics.append(
                    {
                        "epic_id": epic_id,
                        "epic_prompt": epic_prompt,
                        "epic_title": epic_title,
                    }
                )

            for epic_index, epic_data in enumerate(normalized_epics, start=1):
                epic_id = epic_data["epic_id"]
                epic_prompt = epic_data["epic_prompt"]
                epic_title = epic_data["epic_title"]
                epic_node = self._new_split_node(
                    parent=updated_node,
                    prompt=epic_prompt,
                    node_type="epic",
                    transition_type="NEW_SCOPE",
                    planning_mode=None,
                    goal_parse_extra={"why": f"Walking Skeleton epic {epic_title}"},
                )
                epic_node["status"] = "draft" if epic_index == 1 else "locked"
                self._merge_split_metadata(
                    epic_node,
                    {"ws_identity": {"epic_id": epic_id, "phase": None}},
                )
                epic_number = self._next_numeric_child_number(parent_number, epic_index)
                self._assign_node_naming(
                    epic_node,
                    epic_number,
                    "",
                )
                title_requests.append(
                    {
                        "node_key": epic_node["id"],
                        "node_prompt": epic_prompt,
                        "node_type": "epic",
                        "phase_key": None,
                    }
                )
                created_nodes_by_id[epic_node["id"]] = epic_node
                parent_children.append(epic_node["id"])
                registry.append(epic_node)
                created_node_ids.append(epic_node["id"])

                phase_set = phases.get(epic_id)
                if not isinstance(phase_set, dict):
                    raise ValueError(f"walking_skeleton phases missing for {epic_id}")
                ordered_phase_keys = [
                    phase_key
                    for phase_key in ["A", "B", "C", "D", "E"]
                    if phase_key in phase_set
                ]
                if not ordered_phase_keys:
                    raise ValueError(f"walking_skeleton phases empty for {epic_id}")
                for phase_index, phase_key in enumerate(ordered_phase_keys, start=1):
                    phase_entry = phase_set.get(phase_key)
                    phase_prompt = ""
                    phase_dod = ""
                    if isinstance(phase_entry, dict):
                        phase_prompt = str(phase_entry.get("prompt", "")).strip()
                        phase_dod = str(phase_entry.get("definition_of_done", "")).strip()
                    if not phase_prompt:
                        phase_label = self._phase_label(phase_key)
                        phase_prompt = f"{phase_label} phase for {epic_title}".strip()
                    phase_node = self._new_split_node(
                        parent=epic_node,
                        prompt=phase_prompt,
                        node_type="phase",
                        transition_type="DEEPEN",
                        planning_mode=None,
                        goal_parse_extra={
                            "why": f"Walking Skeleton phase {phase_key}",
                            "acceptance_criteria": [phase_dod] if phase_dod else [],
                        },
                    )
                    phase_node["status"] = (
                        "draft" if epic_index == 1 and phase_index == 1 else "locked"
                    )
                    self._merge_split_metadata(
                        phase_node,
                        {"ws_identity": {"epic_id": epic_id, "phase": phase_key}},
                    )
                    self._assign_node_naming(
                        phase_node,
                        f"{epic_number}.{phase_key}",
                        "",
                    )
                    title_requests.append(
                        {
                            "node_key": phase_node["id"],
                            "node_prompt": phase_prompt,
                            "node_type": "phase",
                            "phase_key": phase_key,
                        }
                    )
                    created_nodes_by_id[phase_node["id"]] = phase_node
                    epic_node.setdefault("children_ids", []).append(phase_node["id"])
                    registry.append(phase_node)
                    created_node_ids.append(phase_node["id"])
        else:
            subtasks = planner_payload.get("subtasks", [])
            if not isinstance(subtasks, list) or not subtasks:
                raise ValueError("slice split_result must include subtasks")
            sorted_subtasks = sorted(
                [item for item in subtasks if isinstance(item, dict)],
                key=lambda item: int(item.get("order", 0)),
            )
            for subtask_index, subtask in enumerate(sorted_subtasks, start=1):
                subtask_prompt = str(subtask.get("prompt", "")).strip()
                if not subtask_prompt:
                    raise ValueError("slice subtask prompt must be non-empty")
                subtask_node = self._new_split_node(
                    parent=updated_node,
                    prompt=subtask_prompt,
                    node_type="task",
                    transition_type="NEW_SCOPE",
                    planning_mode=None,
                    goal_parse_extra={
                        "why": str(subtask.get("risk_reason", "")).strip(),
                        "constraints": [
                            str(subtask.get("what_unblocks", "")).strip()
                        ]
                        if str(subtask.get("what_unblocks", "")).strip()
                        else [],
                    },
                )
                subtask_node["status"] = "draft" if subtask_index == 1 else "locked"
                self._assign_node_naming(
                    subtask_node,
                    self._next_numeric_child_number(parent_number, subtask_index),
                    "",
                )
                title_requests.append(
                    {
                        "node_key": subtask_node["id"],
                        "node_prompt": subtask_prompt,
                        "node_type": "task",
                        "phase_key": None,
                    }
                )
                created_nodes_by_id[subtask_node["id"]] = subtask_node
                parent_children.append(subtask_node["id"])
                registry.append(subtask_node)
                created_node_ids.append(subtask_node["id"])

        generated_titles = self._generate_short_titles(title_requests)
        for child_id, child in created_nodes_by_id.items():
            assigned = generated_titles.get(child_id, "")
            if not isinstance(assigned, str) or not assigned.strip():
                phase_key = self._phase_key_for_node(child, self._node_index(updated))
                assigned = self._fallback_short_title(str(child.get("prompt", "")), phase_key)
            child["short_title"] = assigned.strip()

        updated_node["split_revision"] = next_revision
        drift_diagnostics = split_result.get("drift_diagnostics")
        if not isinstance(drift_diagnostics, dict):
            drift_diagnostics = {}
        self._merge_split_metadata(
            updated_node,
            {
                "mode": split_mode,
                "split_source": split_source,
                "split_result": planner_payload,
                "split_warnings": split_warnings,
                # Overwritten per split revision; version history preserves prior diagnostics.
                "drift_diagnostics": drift_diagnostics,
                "created_node_ids": created_node_ids,
                "superseded_node_ids": superseded_node_ids,
            },
        )
        updated["tree_state"]["current_node_id"] = node_id
        updated["tree_state"]["current_gate_id"] = None
        self._normalize_or_rebuild_node_naming(updated)
        self._recompute_sibling_contract_snapshots(updated)

        warning_codes = [
            item.get("code")
            for item in split_warnings
            if isinstance(item, dict) and isinstance(item.get("code"), str)
        ]
        event_blueprints: list[dict[str, Any]] = []
        for superseded_id in superseded_node_ids:
            event_blueprints.append(
                {
                    "type": "NODE_SUPERSEDED",
                    "node_id": superseded_id,
                    "payload": {
                        "parent_node_id": node_id,
                        "superseded_by_revision": next_revision,
                    },
                }
            )
        event_blueprints.append(
            {
                "type": "NODE_SPLIT",
                "node_id": node_id,
                "payload": {
                    "created_node_ids": created_node_ids,
                    "superseded_node_ids": superseded_node_ids,
                    "split_source": split_source,
                    "split_revision": next_revision,
                    "mode": split_mode,
                    "warning_codes": warning_codes,
                },
            }
        )
        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            event_blueprints,
            use_atomic_tx=True,
        )
        version_record, version_events, refreshed_snapshot = self._record_version(
            project_id=project_id,
            snapshot=committed_snapshot,
            trigger="split_node",
            trigger_node_id=node_id,
            extra={"mode": split_mode},
        )
        return {
            "node_id": node_id,
            "created_node_ids": created_node_ids,
            "superseded_node_ids": superseded_node_ids,
            "mode": split_mode,
            "split_source": split_source,
            "split_revision": next_revision,
            "split_result": planner_payload,
            "split_warnings": split_warnings,
            "version_id": version_record.get("version_id"),
            "snapshot_version": refreshed_snapshot.get("snapshot_version"),
            "last_audit_seq": refreshed_snapshot.get("last_audit_seq"),
            "snapshot": refreshed_snapshot,
            "events": events + version_events,
        }

    def _resolve_reconfirmations_after_replan(
        self, snapshot: dict[str, Any], node_id: str
    ) -> tuple[list[str], list[dict[str, Any]]]:
        node_by_id = self._node_index(snapshot)
        pending = snapshot["working_layer"].get("pending_plan_reconfirmations", [])
        resolved_ids: list[str] = []
        event_blueprints: list[dict[str, Any]] = []
        for item in pending:
            if not isinstance(item, dict):
                continue
            if item.get("status") != "pending":
                continue
            impacted = item.get("impacted_node_ids", [])
            if not isinstance(impacted, list) or node_id not in impacted:
                continue
            all_ready = True
            for impacted_id in impacted:
                impacted_node = node_by_id.get(impacted_id)
                if impacted_node is None:
                    all_ready = False
                    break
                if impacted_node.get("status") not in {"planned", "closed"}:
                    all_ready = False
                    break
            if not all_ready:
                continue
            item["status"] = "resolved"
            item["resolution"] = "replanned"
            item["resolved_at"] = utc_now()
            reconfirmation_id = item.get("reconfirmation_id")
            if reconfirmation_id:
                resolved_ids.append(reconfirmation_id)
            event_blueprints.append(
                {
                    "type": "PLAN_RECONFIRMED",
                    "node_id": node_id,
                    "payload": {
                        "reconfirmation_id": reconfirmation_id,
                        "impacted_node_ids": impacted,
                    },
                }
            )
        return resolved_ids, event_blueprints

    def plan_gates(self, project_id: str, node_id: str) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        node = self._find_node(snapshot, node_id)
        if node.get("is_superseded"):
            raise ValueError(f"Node {node_id} is superseded")
        if node.get("status") == "locked":
            raise ValueError(f"Node {node_id} is locked")
        self._assert_leaf_node_for_execution(snapshot, node_id)
        transition_type = str(node.get("transition_type", "DEEPEN"))
        planning_context = project_planning_context(snapshot, node_id, transition_type)
        planning_result = self.worker_adapter.plan_gates(planning_context)
        gate_plan = planning_result.get("gate_plan", [])
        if not isinstance(gate_plan, list):
            raise ValueError("plan_gates worker result must include gate_plan list")
        normalized_gate_plan: list[dict[str, Any]] = []
        for index, gate in enumerate(gate_plan):
            if not isinstance(gate, dict):
                raise ValueError("gate_plan items must be objects")
            gate_id = gate.get("gate_id")
            title = gate.get("title")
            status = gate.get("status")
            if not isinstance(gate_id, str) or not gate_id:
                raise ValueError(f"gate_plan[{index}].gate_id must be non-empty string")
            if not isinstance(title, str) or not title:
                raise ValueError(f"gate_plan[{index}].title must be non-empty string")
            if not isinstance(status, str) or not status:
                raise ValueError(f"gate_plan[{index}].status must be non-empty string")
            normalized_gate_plan.append(
                {
                    "gate_id": gate_id,
                    "title": title,
                    "status": status,
                }
            )
        planning_source = planning_result.get("planning_source", "deterministic_config")
        planning_warnings = planning_result.get("planning_warnings", [])
        if not isinstance(planning_warnings, list):
            planning_warnings = []

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        previous_status = updated_node["status"]
        assert_node_transition(previous_status, "planned")
        updated_node["status"] = "planned"
        updated_node["gate_plan"] = normalized_gate_plan
        updated["tree_state"]["current_node_id"] = node_id

        resolved_reconfirmation_ids, reconfirm_events = (
            self._resolve_reconfirmations_after_replan(updated, node_id)
        )
        self._recompute_sibling_contract_snapshots(updated)

        event_blueprints: list[dict[str, Any]] = [
            {
                "type": "NODE_STARTED",
                "node_id": node_id,
                "payload": {"gate_count": len(normalized_gate_plan)},
            }
        ]
        event_blueprints.extend(reconfirm_events)

        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            event_blueprints,
            use_atomic_tx=True,
        )
        return {
            "node_id": node_id,
            "gate_plan": normalized_gate_plan,
            "planning_source": planning_source,
            "planning_warnings": planning_warnings,
            "resolved_reconfirmation_ids": resolved_reconfirmation_ids,
            "snapshot": committed_snapshot,
            "events": events,
        }

    def _apply_context_delta(self, snapshot: dict[str, Any], context_delta: dict[str, Any]) -> None:
        persistent = snapshot["persistent_layer"]
        working = snapshot["working_layer"]

        persistent["decisions"].extend(context_delta.get("decisions", []))
        persistent["adrs"].extend(context_delta.get("adrs", []))
        persistent["open_questions"].extend(context_delta.get("open_questions", []))
        working["recent_facts"].extend(context_delta.get("facts", []))
        working["active_assumptions"].extend(context_delta.get("assumptions", []))

        patch = context_delta.get("contract_patch")
        if isinstance(patch, dict) and patch.get("details"):
            version = len(persistent.get("decisions", [])) + len(persistent.get("adrs", []))
            persistent["master_contract"] = {"version": f"v{version}", "details": patch.get("details")}

    def _find_internal_dedup_run(
        self,
        snapshot: dict[str, Any],
        node_id: str,
        gate_id: str,
        internal_idempotency_key: str,
    ) -> dict[str, Any] | None:
        for run in snapshot.get("gate_runs", []):
            run_key = run.get("idempotency_key_internal", run.get("idempotency_key"))
            if (
                run_key == internal_idempotency_key
                and run.get("node_id") == node_id
                and run.get("gate_id") == gate_id
                and str(run.get("status", "")).upper() != "IN_PROGRESS"
            ):
                return run
        return None

    def _register_gate_run(
        self,
        snapshot: dict[str, Any],
        run_id: str,
        idempotency_key_client: str,
        idempotency_key_internal: str,
        node_id: str,
        gate_id: str,
        status: str,
        attempt_no: int,
        blocker_type: str | None,
        requires_replan: bool,
        impacted_node_ids: list[str],
    ) -> None:
        snapshot["gate_runs"].append(
            {
                "run_id": run_id,
                "idempotency_key": idempotency_key_internal,
                "idempotency_key_client": idempotency_key_client,
                "idempotency_key_internal": idempotency_key_internal,
                "attempt_no": attempt_no,
                "node_id": node_id,
                "gate_id": gate_id,
                "status": status,
                "blocker_type": blocker_type,
                "requires_replan": requires_replan,
                "impacted_node_ids": impacted_node_ids,
                "snapshot_version_at_creation": int(snapshot.get("snapshot_version", 0)) + 1,
                "created_at": utc_now(),
                "updated_at": utc_now(),
            }
        )

    def _extract_impacted_node_ids(self, context_delta: dict[str, Any]) -> list[str]:
        impacted: set[str] = set()
        patch = context_delta.get("contract_patch")
        if isinstance(patch, dict):
            for item in patch.get("impacted_node_ids", []):
                if isinstance(item, str):
                    impacted.add(item)
        for decision in context_delta.get("decisions", []):
            if not isinstance(decision, dict):
                continue
            for item in decision.get("impacted_node_ids", []):
                if isinstance(item, str):
                    impacted.add(item)
        return sorted(impacted)

    def _append_deferred_replan(
        self,
        snapshot: dict[str, Any],
        node_id: str,
        source_node_id: str,
        source_gate_id: str,
        source_snapshot_version: int,
        reason: str,
    ) -> None:
        deferred = snapshot["working_layer"].get("deferred_replan_nodes", [])
        for item in deferred:
            if (
                item.get("node_id") == node_id
                and item.get("source_node_id") == source_node_id
                and item.get("source_gate_id") == source_gate_id
                and int(item.get("source_snapshot_version", -1)) == source_snapshot_version
            ):
                return
        deferred.append(
            {
                "node_id": node_id,
                "source_node_id": source_node_id,
                "source_gate_id": source_gate_id,
                "source_snapshot_version": source_snapshot_version,
                "reason": reason,
                "created_at": utc_now(),
            }
        )

    def _invalidate_node_plan(
        self,
        node: dict[str, Any],
        node_id: str,
        gate_id: str,
        source_node_id: str,
        source_gate_id: str,
        reason: str,
        event_blueprints: list[dict[str, Any]],
    ) -> None:
        if node.get("status") == "closed":
            return
        assert_node_transition(str(node.get("status")), "needs_replan")
        node["status"] = "needs_replan"
        node["gate_plan"] = []
        event_blueprints.append(
            {
                "type": "PLAN_INVALIDATED",
                "node_id": node_id,
                "gate_id": gate_id,
                "payload": {
                    "reason": reason,
                    "source_node_id": source_node_id,
                    "source_gate_id": source_gate_id,
                },
            }
        )

    def _detect_and_apply_sibling_conflicts(
        self,
        snapshot: dict[str, Any],
        source_node_id: str,
        source_gate_id: str,
        context_delta: dict[str, Any],
        event_blueprints: list[dict[str, Any]],
    ) -> dict[str, Any]:
        patch = context_delta.get("contract_patch")
        patch_type = patch.get("patch_type") if isinstance(patch, dict) else None
        if patch_type not in {"scope_shift", "breaking"}:
            return {"requires_replan": False, "impacted_node_ids": [], "touched": False}

        source_node = self._find_node(snapshot, source_node_id)
        parent_id = source_node.get("parent_id")
        if not parent_id:
            return {"requires_replan": False, "impacted_node_ids": [], "touched": False}
        node_by_id = self._node_index(snapshot)
        parent_node = node_by_id.get(parent_id)
        if parent_node is None:
            return {"requires_replan": False, "impacted_node_ids": [], "touched": False}

        sibling_ids = [
            item
            for item in parent_node.get("children_ids", [])
            if item != source_node_id
            and item in node_by_id
            and not node_by_id[item].get("is_superseded")
        ]
        source_snapshot_version = int(snapshot.get("snapshot_version", 0)) + 1
        if patch_type == "scope_shift":
            impacted = [
                sibling_id
                for sibling_id in sibling_ids
                if node_by_id[sibling_id].get("status") != "closed"
            ]
        else:
            explicit_impacts = set(self._extract_impacted_node_ids(context_delta))
            if explicit_impacts:
                impacted = [
                    sibling_id
                    for sibling_id in sibling_ids
                    if sibling_id in explicit_impacts
                    and node_by_id[sibling_id].get("status") != "closed"
                ]
            else:
                # Fallback for breaking patches without explicit impacted ids:
                # invalidate open siblings that already have a plan.
                impacted = [
                    sibling_id
                    for sibling_id in sibling_ids
                    if node_by_id[sibling_id].get("status") != "closed"
                    and bool(node_by_id[sibling_id].get("gate_plan"))
                ]

        if not impacted:
            return {"requires_replan": False, "impacted_node_ids": [], "touched": False}

        immediate_impacted: list[str] = []
        deferred_impacted: list[str] = []
        for sibling_id in impacted:
            sibling = node_by_id[sibling_id]
            if sibling.get("status") == "running":
                self._append_deferred_replan(
                    snapshot,
                    node_id=sibling_id,
                    source_node_id=source_node_id,
                    source_gate_id=source_gate_id,
                    source_snapshot_version=source_snapshot_version,
                    reason=str(patch_type),
                )
                deferred_impacted.append(sibling_id)
                continue
            self._invalidate_node_plan(
                sibling,
                node_id=sibling_id,
                gate_id=source_gate_id,
                source_node_id=source_node_id,
                source_gate_id=source_gate_id,
                reason=f"{patch_type}_detected",
                event_blueprints=event_blueprints,
            )
            immediate_impacted.append(sibling_id)

        reconfirmation_id = new_id("pr")
        snapshot["working_layer"]["pending_plan_reconfirmations"].append(
            {
                "reconfirmation_id": reconfirmation_id,
                "parent_node_id": parent_id,
                "source_node_id": source_node_id,
                "source_gate_id": source_gate_id,
                "source_snapshot_version": source_snapshot_version,
                "patch_type": patch_type,
                "impacted_node_ids": impacted,
                "status": "pending",
                "resolution": "deferred" if deferred_impacted else None,
                "created_at": utc_now(),
                "resolved_at": None,
            }
        )
        event_blueprints.append(
            {
                "type": "SIBLING_CONFLICT_DETECTED",
                "node_id": source_node_id,
                "gate_id": source_gate_id,
                "payload": {
                    "reconfirmation_id": reconfirmation_id,
                    "patch_type": patch_type,
                    "impacted_node_ids": impacted,
                    "immediate_impacted_node_ids": immediate_impacted,
                    "deferred_impacted_node_ids": deferred_impacted,
                },
            }
        )
        return {
            "requires_replan": True,
            "impacted_node_ids": impacted,
            "touched": True,
        }

    def _consume_deferred_replan_for_current_node(
        self,
        snapshot: dict[str, Any],
        node_id: str,
        gate_id: str,
        event_blueprints: list[dict[str, Any]],
    ) -> dict[str, Any]:
        deferred = snapshot["working_layer"].get("deferred_replan_nodes", [])
        matching = [item for item in deferred if item.get("node_id") == node_id]
        if not matching:
            return {"consumed": False, "impacted_node_ids": []}

        node = self._find_node(snapshot, node_id)
        self._invalidate_node_plan(
            node,
            node_id=node_id,
            gate_id=gate_id,
            source_node_id=matching[0].get("source_node_id", node_id),
            source_gate_id=matching[0].get("source_gate_id", gate_id),
            reason="deferred_scope_shift_applied_after_gate_finish",
            event_blueprints=event_blueprints,
        )
        snapshot["working_layer"]["deferred_replan_nodes"] = [
            item for item in deferred if item.get("node_id") != node_id
        ]
        return {"consumed": True, "impacted_node_ids": [node_id]}

    def should_retry(self, status: str, blocker_type: str | None) -> bool:
        if status == "FAIL":
            return True
        if status == "BLOCKED" and blocker_type == "external_dependency":
            return True
        return False

    def _build_finish_task_context(
        self,
        *,
        snapshot: dict[str, Any],
        project_id: str,
        node_id: str,
        attempt_no: int,
        execution_thread_id: str | None = None,
    ) -> dict[str, Any]:
        node = self._find_node(snapshot, node_id)
        transition_type = str(node.get("transition_type", "DEEPEN"))
        task_context = project_finish_task_context(snapshot, node_id, transition_type)
        task_context["project_id"] = project_id
        task_context["attempt_no"] = attempt_no
        task_context["execution_mode"] = "finish_task"
        task_context["node_short_title"] = node.get("short_title", "")
        task_context["node_prompt"] = node.get("prompt", "")
        workspace_root = self.storage.project_workspace_root(
            project_id,
            snapshot=snapshot,
            ensure_exists=True,
        )
        task_context["workspace_root"] = workspace_root
        scope_fence = task_context.get("current_scope_fence", {})
        if isinstance(scope_fence, dict):
            updated_scope_fence = dict(scope_fence)
            updated_scope_fence["allowed_paths"] = [workspace_root] if workspace_root else []
            task_context["current_scope_fence"] = updated_scope_fence
        if execution_thread_id:
            task_context["execution_thread_id"] = execution_thread_id
        return task_context

    def run_finish_task(
        self,
        project_id: str,
        node_id: str,
        *,
        attempt_no: int = 1,
        execution_thread_id: str | None = None,
    ) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        node = self._find_node(snapshot, node_id)
        if node.get("is_superseded"):
            raise ValueError(f"Node {node_id} is superseded")
        if node.get("status") == "locked":
            raise ValueError(f"Node {node_id} is locked")
        if node.get("status") == "closed":
            raise ValueError(f"Node {node_id} is closed")

        task_context = self._build_finish_task_context(
            snapshot=snapshot,
            project_id=project_id,
            node_id=node_id,
            attempt_no=attempt_no,
            execution_thread_id=execution_thread_id,
        )

        envelope = self.worker_adapter.run_finish_task(task_context)
        validate_envelope(envelope)
        gate_status = str(envelope["status"])
        resolved_execution_thread_id = envelope.get("execution_thread_id")
        if not isinstance(resolved_execution_thread_id, str) or not resolved_execution_thread_id.strip():
            resolved_execution_thread_id = None
        status_action = classify_status(gate_status)
        blocker_type: str | None = None
        blocker_route: dict[str, Any] | None = None

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        updated["tree_state"]["current_node_id"] = node_id
        updated["tree_state"]["current_gate_id"] = None
        assert_node_transition(str(updated_node["status"]), "running")
        updated_node["status"] = "running"

        self._apply_context_delta(updated, envelope.get("context_delta", {}))

        if status_action == "classify_blocker":
            blocker_type = classify_blocker(envelope.get("context_delta", {}))
            blocker_route = route_blocker(blocker_type, envelope)
            open_question = blocker_route.get("open_question")
            if isinstance(open_question, dict):
                updated["persistent_layer"]["open_questions"].append(open_question)
            if blocker_route.get("message"):
                messages = envelope.setdefault("messages_for_user", [])
                if blocker_route["message"] not in messages:
                    messages.append(blocker_route["message"])

        run_id = new_id("run")
        event_blueprints: list[dict[str, Any]] = [
            {
                "type": "FINISH_TASK_STARTED",
                "node_id": node_id,
                "payload": {
                    "attempt_no": attempt_no,
                    "execution_mode": "finish_task",
                },
            },
            {
                "type": "FINISH_TASK_RECORDED",
                "node_id": node_id,
                "payload": {
                    "status": gate_status,
                    "run_id": run_id,
                    "blocker_type": blocker_type,
                },
            },
            {
                "type": "DELTA_APPLIED",
                "node_id": node_id,
                "payload": {
                    "status_action": status_action,
                    "execution_mode": "finish_task",
                },
            },
        ]
        if blocker_route:
            event_blueprints.append(
                {
                    "type": "BLOCKER_CLASSIFIED",
                    "node_id": node_id,
                    "payload": {
                        "blocker_type": blocker_type,
                        "action_taken": blocker_route.get("action_taken"),
                        "retryable": blocker_route.get("retryable", False),
                        "phase_marker": "blocker_classified",
                    },
                }
            )

        committed_snapshot, committed_events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            event_blueprints,
            use_atomic_tx=True,
        )

        self.storage.append_decisions(
            project_id, envelope.get("context_delta", {}).get("decisions", [])
        )
        self.storage.append_adrs(project_id, envelope.get("context_delta", {}).get("adrs", []))

        summary = self.interpreter.render_gate_summary(
            gate_id="FINISH_TASK",
            status=gate_status,
            snapshot=committed_snapshot,
            audit_tail=committed_events,
        )
        return {
            "run_id": run_id,
            "deduplicated": False,
            "gate_status": gate_status,
            "blocker_type": blocker_type,
            "retryable": self.should_retry(gate_status, blocker_type),
            "requires_replan": False,
            "impacted_node_ids": [],
            "summary": summary,
            "snapshot_version": committed_snapshot["snapshot_version"],
            "last_audit_seq": committed_snapshot["last_audit_seq"],
            "execution_thread_id": resolved_execution_thread_id,
            "messages_for_user": envelope.get("messages_for_user", []),
            "events": committed_events,
        }

    def run_gate(
        self,
        project_id: str,
        node_id: str,
        gate_id: str,
        internal_idempotency_key: str,
        idempotency_key_client: str | None = None,
        attempt_no: int = 1,
        execution_thread_id: str | None = None,
        execution_mode: str = "gate",
    ) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        existing = self._find_internal_dedup_run(
            snapshot, node_id, gate_id, internal_idempotency_key
        )
        if existing:
            return {
                "run_id": existing["run_id"],
                "deduplicated": True,
                "gate_status": existing.get("status"),
                "blocker_type": existing.get("blocker_type"),
                "retryable": self.should_retry(
                    str(existing.get("status", "")), existing.get("blocker_type")
                ),
                "requires_replan": bool(existing.get("requires_replan", False)),
                "impacted_node_ids": list(existing.get("impacted_node_ids", [])),
                "snapshot_version": snapshot["snapshot_version"],
                "last_audit_seq": snapshot["last_audit_seq"],
                "execution_thread_id": None,
                "messages_for_user": [],
                "events": [],
            }

        node = self._find_node(snapshot, node_id)
        if node.get("is_superseded"):
            raise ValueError(f"Node {node_id} is superseded")
        self._assert_leaf_node_for_execution(snapshot, node_id)
        if node.get("status") == "locked":
            raise ValueError(f"Node {node_id} is locked")
        if node.get("status") == "needs_replan":
            raise ValueError(f"Node {node_id} requires plan-gates before gate execution")
        if node.get("status") == "closed":
            raise ValueError(f"Node {node_id} is closed")
        planned_gate_ids = {
            item.get("gate_id")
            for item in node.get("gate_plan", [])
            if isinstance(item, dict) and item.get("gate_id")
        }
        if gate_id not in planned_gate_ids:
            raise ValueError(f"Gate {gate_id} is not in current gate_plan for node {node_id}")

        transition_type = node.get("transition_type", "DEEPEN")
        task_context = project_task_context(snapshot, node_id, gate_id, transition_type)
        task_context["project_id"] = project_id
        task_context["idempotency_key"] = internal_idempotency_key
        task_context["idempotency_key_client"] = idempotency_key_client
        task_context["attempt_no"] = attempt_no
        task_context["execution_mode"] = execution_mode
        task_context["node_short_title"] = node.get("short_title", "")
        task_context["node_prompt"] = node.get("prompt", "")
        workspace_root = self.storage.project_workspace_root(
            project_id,
            snapshot=snapshot,
            ensure_exists=True,
        )
        task_context["workspace_root"] = workspace_root
        scope_fence = task_context.get("current_scope_fence", {})
        if isinstance(scope_fence, dict):
            updated_scope_fence = dict(scope_fence)
            updated_scope_fence["allowed_paths"] = [workspace_root] if workspace_root else []
            task_context["current_scope_fence"] = updated_scope_fence
        if execution_thread_id:
            task_context["execution_thread_id"] = execution_thread_id
        task_context["artifact_targets"] = [
            self.storage.build_gate_artifact_target(
                project_id=project_id,
                node_id=node_id,
                gate_id=gate_id,
                attempt_no=attempt_no,
                filename="demo.txt",
            )
        ]

        envelope = self.worker_adapter.run_gate(task_context)
        validate_envelope(envelope)
        gate_status = str(envelope["status"])
        resolved_execution_thread_id = envelope.get("execution_thread_id")
        if not isinstance(resolved_execution_thread_id, str) or not resolved_execution_thread_id.strip():
            resolved_execution_thread_id = None
        status_action = classify_status(gate_status)
        blocker_type: str | None = None
        blocker_route: dict[str, Any] | None = None

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        updated["tree_state"]["current_node_id"] = node_id
        updated["tree_state"]["current_gate_id"] = gate_id
        assert_node_transition(updated_node["status"], "running")
        updated_node["status"] = "running"

        self._apply_context_delta(updated, envelope.get("context_delta", {}))

        if status_action == "classify_blocker":
            blocker_type = classify_blocker(envelope.get("context_delta", {}))
            blocker_route = route_blocker(blocker_type, envelope)
            open_question = blocker_route.get("open_question")
            if isinstance(open_question, dict):
                updated["persistent_layer"]["open_questions"].append(open_question)
            if blocker_route.get("message"):
                messages = envelope.setdefault("messages_for_user", [])
                if blocker_route["message"] not in messages:
                    messages.append(blocker_route["message"])

        conflict_events: list[dict[str, Any]] = []
        conflict_info = self._detect_and_apply_sibling_conflicts(
            updated,
            source_node_id=node_id,
            source_gate_id=gate_id,
            context_delta=envelope.get("context_delta", {}),
            event_blueprints=conflict_events,
        )

        run_id = new_id("run")
        self._register_gate_run(
            updated,
            run_id=run_id,
            idempotency_key_client=idempotency_key_client or internal_idempotency_key,
            idempotency_key_internal=internal_idempotency_key,
            node_id=node_id,
            gate_id=gate_id,
            status=gate_status,
            attempt_no=attempt_no,
            blocker_type=blocker_type,
            requires_replan=bool(conflict_info.get("requires_replan")),
            impacted_node_ids=list(conflict_info.get("impacted_node_ids", [])),
        )

        deferred_info = self._consume_deferred_replan_for_current_node(
            updated,
            node_id=node_id,
            gate_id=gate_id,
            event_blueprints=conflict_events,
        )
        impacted_node_ids = list(conflict_info.get("impacted_node_ids", []))
        if deferred_info.get("impacted_node_ids"):
            impacted_node_ids.extend(deferred_info["impacted_node_ids"])
        impacted_node_ids = sorted(set(impacted_node_ids))
        requires_replan = bool(conflict_info.get("requires_replan")) or bool(
            deferred_info.get("consumed")
        )
        if conflict_info.get("touched") or deferred_info.get("consumed"):
            self._recompute_sibling_contract_snapshots(updated)

        updated, archive_count = self.storage.apply_gate_run_retention(project_id, updated)

        event_blueprints: list[dict[str, Any]] = [
            {
                "type": "GATE_STARTED",
                "node_id": node_id,
                "gate_id": gate_id,
                "payload": {
                    "idempotency_key_client": idempotency_key_client,
                    "idempotency_key_internal": internal_idempotency_key,
                    "attempt_no": attempt_no,
                },
            },
            {
                "type": "GATE_RECORDED",
                "node_id": node_id,
                "gate_id": gate_id,
                "payload": {
                    "status": gate_status,
                    "run_id": run_id,
                    "blocker_type": blocker_type,
                    "requires_replan": requires_replan,
                    "impacted_node_ids": impacted_node_ids,
                },
            },
            {
                "type": "DELTA_APPLIED",
                "node_id": node_id,
                "gate_id": gate_id,
                "payload": {
                    "status_action": status_action,
                },
            },
        ]
        if blocker_route:
            event_blueprints.append(
                {
                    "type": "BLOCKER_CLASSIFIED",
                    "node_id": node_id,
                    "gate_id": gate_id,
                    "payload": {
                        "blocker_type": blocker_type,
                        "action_taken": blocker_route.get("action_taken"),
                        "retryable": blocker_route.get("retryable", False),
                        "phase_marker": "blocker_classified",
                    },
                }
            )
        event_blueprints.extend(conflict_events)
        if envelope.get("context_delta", {}).get("contract_patch"):
            event_blueprints.append(
                {
                    "type": "CONTRACT_VERSIONED",
                    "node_id": node_id,
                    "gate_id": gate_id,
                    "payload": envelope["context_delta"]["contract_patch"],
                }
            )
        if envelope.get("context_delta", {}).get("decisions"):
            event_blueprints.append(
                {
                    "type": "DECISION_APPENDED",
                    "node_id": node_id,
                    "gate_id": gate_id,
                    "payload": {"count": len(envelope["context_delta"]["decisions"])},
                }
            )
        if archive_count > 0:
            event_blueprints.append(
                {
                    "type": "GATE_RUN_ARCHIVED",
                    "node_id": node_id,
                    "gate_id": gate_id,
                    "payload": {"archived_count": archive_count},
                }
            )

        committed_snapshot, committed_events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            event_blueprints,
            use_atomic_tx=True,
        )

        self.storage.append_decisions(
            project_id, envelope.get("context_delta", {}).get("decisions", [])
        )
        self.storage.append_adrs(project_id, envelope.get("context_delta", {}).get("adrs", []))

        summary = self.interpreter.render_gate_summary(
            gate_id=gate_id,
            status=gate_status,
            snapshot=committed_snapshot,
            audit_tail=committed_events,
        )
        inc("gate_run_total")
        if gate_status == "BLOCKED":
            inc("gate_blocked_total")
        self.logger.info(
            "gate_run_committed",
            extra={
                "project_id": project_id,
                "node_id": node_id,
                "gate_id": gate_id,
                "run_id": run_id,
                "status": gate_status,
                "attempt_no": attempt_no,
                "blocker_type": blocker_type,
                "requires_replan": requires_replan,
            },
        )
        retryable = self.should_retry(gate_status, blocker_type)
        return {
            "run_id": run_id,
            "deduplicated": False,
            "gate_status": gate_status,
            "blocker_type": blocker_type,
            "retryable": retryable,
            "requires_replan": requires_replan,
            "impacted_node_ids": impacted_node_ids,
            "summary": summary,
            "snapshot_version": committed_snapshot["snapshot_version"],
            "last_audit_seq": committed_snapshot["last_audit_seq"],
            "execution_thread_id": resolved_execution_thread_id,
            "messages_for_user": envelope.get("messages_for_user", []),
            "events": committed_events,
        }

    def _register_node_summary(
        self,
        snapshot: dict[str, Any],
        node_id: str,
        *,
        goal_achieved: str | None = None,
        children_summary_refs: list[str] | None = None,
    ) -> dict[str, Any]:
        node = self._find_node(snapshot, node_id)
        summary_id = new_id("ns")
        resolved_goal = goal_achieved
        if not isinstance(resolved_goal, str) or not resolved_goal.strip():
            resolved_goal = node.get("goal_parse", {}).get("what", "")
        node_summary = {
            "summary_id": summary_id,
            "node_id": node_id,
            "parent_id": node.get("parent_id"),
            "node_type": node["type"],
            "status": "closed",
            "goal_achieved": resolved_goal,
            "key_decisions": [
                idx
                for idx, item in enumerate(snapshot["persistent_layer"].get("decisions", []))
                if isinstance(item, dict) and item.get("node_id") == node_id
            ],
            "contract_final": snapshot["persistent_layer"].get("master_contract"),
            "artifacts": [],
            "open_questions_unresolved": [
                q
                for q in snapshot["persistent_layer"].get("open_questions", [])
                if q.get("status", "open") == "open"
            ],
            "assumptions_unverified": [
                a
                for a in snapshot["working_layer"].get("active_assumptions", [])
                if a.get("verified") is False
            ],
            "created_at": utc_now(),
        }
        if children_summary_refs:
            node_summary["children_summary_refs"] = list(children_summary_refs)
        snapshot["persistent_layer"]["node_summaries"].append(node_summary)
        node["node_summary_ref"] = summary_id
        return node_summary

    def _unlock_first_child_if_locked(
        self,
        snapshot: dict[str, Any],
        parent_node_id: str,
        event_blueprints: list[dict[str, Any]],
    ) -> None:
        children = self._active_child_nodes(snapshot, parent_node_id)
        if not children:
            return
        first = children[0]
        if first.get("status") != "locked":
            return
        assert_node_transition("locked", "draft")
        first["status"] = "draft"
        event_blueprints.append(
            {
                "type": "NODE_UNLOCKED",
                "node_id": first.get("id"),
                "payload": {
                    "unlocked_by_node_id": parent_node_id,
                    "reason": "parent_unlocked",
                },
            }
        )

    def _unlock_next_sibling(
        self,
        snapshot: dict[str, Any],
        node_id: str,
        event_blueprints: list[dict[str, Any]],
    ) -> str | None:
        node = self._find_node(snapshot, node_id)
        parent_id = node.get("parent_id")
        if not isinstance(parent_id, str):
            return None
        siblings = self._active_child_nodes(snapshot, parent_id)
        sibling_ids = [item.get("id") for item in siblings if isinstance(item.get("id"), str)]
        if node_id not in sibling_ids:
            return None
        start_index = sibling_ids.index(node_id)
        for next_id in sibling_ids[start_index + 1 :]:
            next_node = self._find_node(snapshot, next_id)
            if next_node.get("status") != "locked":
                continue
            assert_node_transition("locked", "draft")
            next_node["status"] = "draft"
            event_blueprints.append(
                {
                    "type": "NODE_UNLOCKED",
                    "node_id": next_id,
                    "payload": {
                        "unlocked_by_node_id": node_id,
                        "parent_node_id": parent_id,
                        "reason": "predecessor_closed",
                    },
                }
            )
            if next_node.get("type") == "epic":
                self._unlock_first_child_if_locked(snapshot, next_id, event_blueprints)
            return next_id
        return None

    def _find_last_unlocked_node_id(self, event_blueprints: list[dict[str, Any]]) -> str | None:
        for blueprint in reversed(event_blueprints):
            if blueprint.get("type") != "NODE_UNLOCKED":
                continue
            node_id = blueprint.get("node_id")
            if isinstance(node_id, str) and node_id:
                return node_id
        return None

    def _find_first_actionable_descendant(
        self,
        snapshot: dict[str, Any],
        node_id: str,
    ) -> str | None:
        actionable_statuses = {"draft", "planned", "needs_replan"}
        node = self._find_node(snapshot, node_id)
        children = self._active_child_nodes(snapshot, node_id)
        for child in children:
            if str(child.get("status")) not in actionable_statuses:
                continue
            resolved = self._find_first_actionable_descendant(snapshot, str(child.get("id")))
            if resolved is not None:
                return resolved
        if not children and not node.get("is_superseded") and str(node.get("status")) in actionable_statuses:
            return node_id
        return None

    def _auto_close_cascade(
        self,
        snapshot: dict[str, Any],
        start_parent_id: str | None,
        event_blueprints: list[dict[str, Any]],
    ) -> None:
        parent_id = start_parent_id
        while isinstance(parent_id, str):
            parent = self._find_node(snapshot, parent_id)
            if parent.get("id") == "NODE_ROOT":
                return
            active_children = self._active_child_nodes(snapshot, parent_id)
            if not active_children:
                return
            if any(child.get("status") != "closed" for child in active_children):
                return
            if parent.get("status") != "closed":
                assert_node_transition(str(parent.get("status")), "closed")
                parent["status"] = "closed"
                child_summary_refs = [
                    str(child.get("node_summary_ref"))
                    for child in active_children
                    if isinstance(child.get("node_summary_ref"), str)
                ]
                summary = self._register_node_summary(
                    snapshot,
                    parent_id,
                    goal_achieved="Completed: all children finished",
                    children_summary_refs=child_summary_refs,
                )
                event_blueprints.append(
                    {
                        "type": "NODE_AUTO_CLOSED",
                        "node_id": parent_id,
                        "payload": summary,
                    }
                )
                event_blueprints.append(
                    {
                        "type": "NODE_SUMMARY_PROPAGATED",
                        "node_id": parent_id,
                        "payload": {
                            "summary_id": summary["summary_id"],
                            "parent_id": summary.get("parent_id"),
                        },
                    }
                )
            self._unlock_next_sibling(snapshot, parent_id, event_blueprints)
            parent_id = parent.get("parent_id")

    def _restore_running_node_status(
        self,
        project_id: str,
        node_id: str,
        *,
        restore_status: str,
    ) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        node = self._find_node(snapshot, node_id)
        if node.get("status") != "running":
            return snapshot

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        resolved_restore_status = "planned" if restore_status == "draft" else restore_status
        assert_node_transition(str(updated_node.get("status")), resolved_restore_status)
        updated_node["status"] = resolved_restore_status
        committed_snapshot, _ = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            [],
            use_atomic_tx=True,
        )
        return committed_snapshot

    def _reset_running_node_after_finish_failure(
        self,
        project_id: str,
        node_id: str,
        *,
        restore_status: str = "planned",
    ) -> dict[str, Any]:
        return self._restore_running_node_status(
            project_id,
            node_id,
            restore_status=restore_status,
        )

    def _close_node_internal(
        self,
        project_id: str,
        node_id: str,
        *,
        allow_running: bool = False,
        advance_current_to_next: bool = False,
    ) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        node = self._find_node(snapshot, node_id)
        if node.get("is_superseded"):
            raise ValueError(f"Node {node_id} is superseded")
        disallowed_statuses = {"locked", "blocked"}
        if not allow_running:
            disallowed_statuses.add("running")
        if node.get("status") in disallowed_statuses:
            raise ValueError(f"Node {node_id} cannot be closed in status {node.get('status')}")
        active_children = self._active_child_nodes(snapshot, node_id)
        if active_children:
            raise ValueError(f"Node {node_id} has active children and cannot be closed")
        assert_node_transition(str(node.get("status")), "closed")

        updated = copy.deepcopy(snapshot)
        updated_node = self._find_node(updated, node_id)
        updated_node["status"] = "closed"
        updated["tree_state"]["current_node_id"] = node_id
        updated["tree_state"]["current_gate_id"] = None
        node_summary = self._register_node_summary(updated, node_id)
        event_blueprints: list[dict[str, Any]] = [
            {
                "type": "NODE_CLOSED",
                "node_id": node_id,
                "payload": node_summary,
            },
            {
                "type": "NODE_SUMMARY_PROPAGATED",
                "node_id": node_id,
                "payload": {
                    "summary_id": node_summary["summary_id"],
                    "parent_id": node_summary.get("parent_id"),
                },
            },
        ]
        self._unlock_next_sibling(updated, node_id, event_blueprints)
        self._auto_close_cascade(updated, updated_node.get("parent_id"), event_blueprints)
        next_node_id: str | None = None
        if advance_current_to_next:
            unlocked_node_id = self._find_last_unlocked_node_id(event_blueprints)
            if unlocked_node_id is not None:
                next_node_id = self._find_first_actionable_descendant(updated, unlocked_node_id)
            if next_node_id is not None:
                updated["tree_state"]["current_node_id"] = next_node_id
        self._normalize_or_rebuild_node_naming(updated)
        self._recompute_sibling_contract_snapshots(updated)

        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            event_blueprints,
            use_atomic_tx=True,
        )
        version_record, version_events, refreshed_snapshot = self._record_version(
            project_id=project_id,
            snapshot=committed_snapshot,
            trigger="close_node",
            trigger_node_id=node_id,
        )
        return {
            "node_summary": node_summary,
            "next_node_id": next_node_id,
            "version_id": version_record.get("version_id"),
            "snapshot": refreshed_snapshot,
            "events": events + version_events,
        }

    def _reconcile_enable_chain(
        self,
        snapshot: dict[str, Any],
    ) -> list[dict[str, Any]]:
        changes: list[dict[str, Any]] = []
        node_by_id = self._node_index(snapshot)
        for parent in snapshot["tree_state"].get("node_registry", []):
            if not isinstance(parent, dict):
                continue
            active_children = self._active_child_nodes(snapshot, str(parent.get("id")))
            if not active_children:
                continue
            closed_prefix_ended = False
            first_non_closed_seen = False
            for child in active_children:
                node_id = str(child.get("id"))
                current_status = str(child.get("status"))
                if current_status == "running":
                    closed_prefix_ended = True
                    first_non_closed_seen = True
                    continue
                if not closed_prefix_ended:
                    if current_status == "closed":
                        continue
                    closed_prefix_ended = True
                    first_non_closed_seen = True
                    if current_status != "draft":
                        child["status"] = "draft"
                        changes.append(
                            {
                                "node_id": node_id,
                                "previous_status": current_status,
                                "new_status": "draft",
                                "reason": "first_non_closed_must_be_draft",
                            }
                        )
                    continue
                if not first_non_closed_seen:
                    first_non_closed_seen = True
                    continue
                if current_status == "locked":
                    continue
                reason = (
                    "closed_gap_after_non_closed"
                    if current_status == "closed"
                    else "non_closed_after_first_non_closed"
                )
                child["status"] = "locked"
                changes.append(
                    {
                        "node_id": node_id,
                        "previous_status": current_status,
                        "new_status": "locked",
                        "reason": reason,
                    }
                )
        # Ensure every parent with active children has one actionable first node.
        for parent in snapshot["tree_state"].get("node_registry", []):
            if not isinstance(parent, dict):
                continue
            active_children = self._active_child_nodes(snapshot, str(parent.get("id")))
            if not active_children:
                continue
            if any(str(item.get("status")) == "closed" for item in active_children):
                continue
            first = active_children[0]
            first_status = str(first.get("status"))
            if first_status == "running":
                continue
            if first_status != "draft":
                first["status"] = "draft"
                changes.append(
                    {
                        "node_id": str(first.get("id")),
                        "previous_status": first_status,
                        "new_status": "draft",
                        "reason": "first_child_unlocked_after_reconcile",
                    }
                )
            for sibling in active_children[1:]:
                sibling_status = str(sibling.get("status"))
                if sibling_status in {"locked", "closed", "running"}:
                    continue
                sibling["status"] = "locked"
                changes.append(
                    {
                        "node_id": str(sibling.get("id")),
                        "previous_status": sibling_status,
                        "new_status": "locked",
                        "reason": "sibling_locked_after_reconcile",
                    }
                )
        # Keep node_by_id referenced to satisfy typing expectations.
        _ = node_by_id
        return changes

    def close_node(self, project_id: str, node_id: str) -> dict[str, Any]:
        return self._close_node_internal(project_id, node_id)

    def reset_project(self, project_id: str) -> dict[str, Any]:
        snapshot = self.storage.load_snapshot(project_id)
        project = snapshot.get("project", {})
        persistent = snapshot.get("persistent_layer", {})
        root_prompt = str(
            persistent.get("root_prompt", persistent.get("original_intent", ""))
        ).strip()
        original_intent = root_prompt
        root_context = persistent.get("root_context", {})
        if not isinstance(root_context, dict):
            root_context = {}
        why = str(project.get("why", ""))
        workspace_root = self.storage.project_workspace_root(
            project_id,
            snapshot=snapshot,
            ensure_exists=True,
        )
        workspace_base_root = self.storage.project_workspace_base_root(
            project_id,
            snapshot=snapshot,
        )

        root_node = {
            "id": "NODE_ROOT",
            "type": "task",
            "status": "draft",
            "parent_id": None,
            "children_ids": [],
            "transition_type": "DEEPEN",
            "planning_mode": None,
            "depth": 0,
            "prompt": root_prompt,
            "goal_parse": {"what": root_prompt, "why": why},
            "references": [],
            "gate_plan": [],
            "node_summary_ref": None,
            "is_superseded": False,
            "superseded_by": None,
            "split_revision": 1,
            "split_metadata": None,
            "hierarchical_number": "",
            "short_title": "Root",
        }

        updated = copy.deepcopy(snapshot)
        updated["persistent_layer"] = {
            "original_intent": original_intent,
            "root_prompt": root_prompt,
            "root_context": root_context,
            "master_contract": None,
            "decisions": [],
            "adrs": [],
            "open_questions": [],
            "node_summaries": [],
        }
        updated["working_layer"] = {
            "recent_facts": [],
            "active_assumptions": [],
            "current_scope_fence": {
                "allowed_paths": [workspace_root] if workspace_root else [],
                "forbidden_paths": [],
            },
            "sibling_contract_snapshots": [],
            "pending_plan_reconfirmations": [],
            "deferred_replan_nodes": [],
        }
        if isinstance(updated.get("project"), dict):
            updated["project"]["workspace_root"] = workspace_root
            if workspace_base_root:
                updated["project"]["workspace_base_root"] = workspace_base_root
        updated["tree_state"] = {
            "node_registry": [root_node],
            "current_node_id": "NODE_ROOT",
            "current_gate_id": None,
        }
        updated["gate_runs"] = []
        self._normalize_or_rebuild_node_naming(updated)
        self._recompute_sibling_contract_snapshots(updated)
        self.storage.clear_project_runtime_state(project_id)

        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            [
                {
                    "type": "DELTA_APPLIED",
                    "actor": "user",
                    "payload": {"reset_project": True},
                }
            ],
            use_atomic_tx=True,
        )
        version_record, version_events, refreshed_snapshot = self._record_version(
            project_id=project_id,
            snapshot=committed_snapshot,
            trigger="reset_project",
            trigger_node_id="NODE_ROOT",
        )
        return {
            "project_id": project_id,
            "version_id": version_record.get("version_id"),
            "snapshot_version": refreshed_snapshot["snapshot_version"],
            "last_audit_seq": refreshed_snapshot["last_audit_seq"],
            "events": events + version_events,
        }

    def rollback(self, project_id: str, target_gate_id: str) -> dict[str, Any]:
        restored = self.storage.restore_checkpoint(project_id, target_gate_id)
        checkpoint_snapshot_version = int(restored.get("snapshot_version", 0))
        updated = copy.deepcopy(restored)

        filtered_gate_runs: list[dict[str, Any]] = []
        for run in updated.get("gate_runs", []):
            run_version = int(
                run.get(
                    "snapshot_version_at_creation",
                    run.get("snapshot_version", 0) or 0,
                )
            )
            if run_version <= checkpoint_snapshot_version:
                filtered_gate_runs.append(run)
        updated["gate_runs"] = filtered_gate_runs

        pending = updated["working_layer"].get("pending_plan_reconfirmations", [])
        updated["working_layer"]["pending_plan_reconfirmations"] = [
            item
            for item in pending
            if int(item.get("source_snapshot_version", 0)) <= checkpoint_snapshot_version
        ]
        deferred = updated["working_layer"].get("deferred_replan_nodes", [])
        updated["working_layer"]["deferred_replan_nodes"] = [
            item
            for item in deferred
            if int(item.get("source_snapshot_version", 0))
            <= checkpoint_snapshot_version
        ]

        updated["tree_state"]["current_gate_id"] = target_gate_id
        for node in updated["tree_state"]["node_registry"]:
            if node.get("status") == "closed":
                continue
            if node.get("status") == "running":
                node["status"] = "planned" if node.get("gate_plan") else "draft"
        if any(node.get("status") == "running" for node in updated["tree_state"]["node_registry"]):
            raise ValueError("No node should remain in running status after rollback")

        reconcile_changes = self._reconcile_enable_chain(updated)

        self._normalize_or_rebuild_node_naming(updated)
        self._recompute_sibling_contract_snapshots(updated)
        committed_snapshot, events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            [
                {
                    "type": "DELTA_APPLIED",
                    "actor": "user",
                    "payload": {
                        "rollback_to_gate": target_gate_id,
                        "checkpoint_snapshot_version": checkpoint_snapshot_version,
                        "reconcile_changes_count": len(reconcile_changes),
                    },
                }
            ],
            use_atomic_tx=True,
        )
        version_record, version_events, refreshed_snapshot = self._record_version(
            project_id=project_id,
            snapshot=committed_snapshot,
            trigger="gate_rollback",
            trigger_node_id=updated["tree_state"].get("current_node_id"),
            extra={"gate_id": target_gate_id},
        )
        inc("rollback_total")
        return {
            "target_gate_id": target_gate_id,
            "version_id": version_record.get("version_id"),
            "snapshot_version": refreshed_snapshot["snapshot_version"],
            "last_audit_seq": refreshed_snapshot["last_audit_seq"],
            "reconcile_changes_count": len(reconcile_changes),
            "events": events + version_events,
        }

    def list_versions(self, project_id: str) -> dict[str, Any]:
        return self.storage.list_versions(project_id)

    def get_version_snapshot(self, project_id: str, version_id: str) -> dict[str, Any]:
        return self.storage.load_version_snapshot(project_id, version_id)

    def restore_version(self, project_id: str, version_id: str) -> dict[str, Any]:
        current_snapshot = self.storage.load_snapshot(project_id)
        if any(
            str(node.get("status")) == "running"
            for node in current_snapshot.get("tree_state", {}).get("node_registry", [])
            if isinstance(node, dict)
        ):
            raise ValueError("Cannot restore version while a node is running")

        version_index = self.storage.list_versions(project_id)
        active_version_id = str(version_index.get("active_version_id") or "")
        if version_id == active_version_id:
            return {
                "restored_from_version_id": version_id,
                "new_active_version_id": active_version_id,
                "parent_version_id": active_version_id,
                "snapshot_version": current_snapshot.get("snapshot_version"),
                "reconcile_changes_count": 0,
                "events": [],
                "snapshot": current_snapshot,
            }

        restored_snapshot = self.storage.load_version_snapshot(project_id, version_id)
        updated = copy.deepcopy(restored_snapshot)
        reconcile_changes = self._reconcile_enable_chain(updated)
        self._normalize_or_rebuild_node_naming(updated)
        self._recompute_sibling_contract_snapshots(updated)

        committed_snapshot, committed_events = self.storage.commit_snapshot_with_events(
            project_id,
            updated,
            [
                {
                    "type": "DELTA_APPLIED",
                    "actor": "user",
                    "payload": {
                        "restore_version_id": version_id,
                        "reconcile_changes_count": len(reconcile_changes),
                    },
                }
            ],
            use_atomic_tx=True,
        )
        version_record, version_events, _ = self._record_version(
            project_id=project_id,
            snapshot=committed_snapshot,
            trigger="rollback_restore",
            trigger_node_id=updated.get("tree_state", {}).get("current_node_id"),
            parent_version_id=version_id,
            extra={"source_version_id": version_id},
        )
        restored_events = self.storage.append_raw_marker_events(
            project_id,
            [
                {
                    "type": "VERSION_RESTORED",
                    "node_id": updated.get("tree_state", {}).get("current_node_id"),
                    "payload": {
                        "restored_from_version_id": version_id,
                        "new_active_version_id": version_record.get("version_id"),
                        "reconcile_applied": True,
                        "reconcile_changes": reconcile_changes,
                    },
                }
            ],
        )
        refreshed_snapshot = self.storage.load_snapshot(project_id)
        return {
            "restored_from_version_id": version_id,
            "new_active_version_id": version_record.get("version_id"),
            "parent_version_id": version_id,
            "snapshot_version": refreshed_snapshot.get("snapshot_version"),
            "reconcile_changes_count": len(reconcile_changes),
            "events": committed_events + version_events + restored_events,
            "snapshot": refreshed_snapshot,
        }
