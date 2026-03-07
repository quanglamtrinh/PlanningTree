from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.storage import Storage


def _legacy_snapshot(project_id: str, name: str, workspace_root: str) -> dict[str, object]:
    return {
        "schema_version": "1",
        "snapshot_version": 1,
        "last_audit_seq": 0,
        "project": {
            "id": project_id,
            "name": name,
            "workspace_root": workspace_root,
            "created_at": "2026-03-01T00:00:00+00:00",
            "why": "",
        },
        "persistent_layer": {
            "original_intent": name,
            "root_prompt": name,
            "root_context": {},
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
                "allowed_paths": [workspace_root],
                "forbidden_paths": [],
            },
            "sibling_contract_snapshots": [],
            "pending_plan_reconfirmations": [],
            "deferred_replan_nodes": [],
        },
        "tree_state": {
            "node_registry": [
                {
                    "id": "NODE_ROOT",
                    "type": "task",
                    "status": "draft",
                    "parent_id": None,
                    "children_ids": [],
                    "transition_type": "DEEPEN",
                    "planning_mode": None,
                    "depth": 0,
                    "prompt": name,
                    "goal_parse": {"what": name, "why": ""},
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
            ],
            "current_node_id": "NODE_ROOT",
            "current_gate_id": None,
        },
        "gate_runs": [],
        "updated_at": "2026-03-01T00:00:00+00:00",
    }


class ProjectFolderNamingTests(unittest.TestCase):
    def test_create_project_uses_slugged_folder_name_and_project_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            base_workspace_root = str(Path(ws_dir).resolve())
            project_id = storage.create_project(
                name="Snake game",
                workspace_root=base_workspace_root,
                original_intent="Build Snake",
                why="demo",
            )

            project_root = storage.project_root(project_id)
            self.assertEqual(project_root.name, "snake-game")
            expected_project_workspace = str((Path(base_workspace_root) / "snake-game").resolve())
            self.assertEqual(storage.project_workspace_root(project_id), expected_project_workspace)
            self.assertTrue(Path(expected_project_workspace).is_dir())

            snapshot = storage.load_snapshot(project_id)
            self.assertEqual(snapshot["project"]["workspace_root"], expected_project_workspace)
            self.assertEqual(snapshot["project"]["workspace_base_root"], base_workspace_root)
            self.assertEqual(
                snapshot["working_layer"]["current_scope_fence"]["allowed_paths"],
                [expected_project_workspace],
            )

            meta = json.loads((project_root / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["folder_name"], "snake-game")
            self.assertEqual(meta["project_id"], project_id)
            self.assertEqual(meta["workspace_root"], base_workspace_root)
            self.assertEqual(meta["project_workspace_root"], expected_project_workspace)

    def test_create_project_deduplicates_folder_names(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            first_id = storage.create_project(
                name="Snake game",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="Build Snake",
                why="demo",
            )
            second_id = storage.create_project(
                name="Snake game",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="Build Snake again",
                why="demo",
            )

            self.assertEqual(storage.project_root(first_id).name, "snake-game")
            self.assertEqual(storage.project_root(second_id).name, "snake-game-2")

    def test_create_project_does_not_double_nest_when_workspace_matches_project_slug(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            direct_workspace = Path(ws_dir) / "snake-game"
            direct_workspace.mkdir(parents=True, exist_ok=True)
            storage = Storage(data_root=data_dir)

            project_id = storage.create_project(
                name="Snake game",
                workspace_root=str(direct_workspace.resolve()),
                original_intent="Build Snake",
                why="demo",
            )

            self.assertEqual(
                storage.project_workspace_root(project_id),
                str(direct_workspace.resolve()),
            )

    def test_storage_init_renames_legacy_project_folder_from_name(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            workspace_root = str(Path(ws_dir).resolve())
            projects_root = Path(data_dir) / "users" / "local" / "projects"
            legacy_root = projects_root / "proj_legacy123"
            legacy_root.mkdir(parents=True, exist_ok=True)
            snapshot = _legacy_snapshot("proj_legacy123", "Snake game", workspace_root)
            (legacy_root / "state.json").write_text(
                json.dumps(snapshot, ensure_ascii=True, indent=2),
                encoding="utf-8",
            )
            (legacy_root / "meta.json").write_text(
                json.dumps(
                    {
                        "project_id": "proj_legacy123",
                        "name": "Snake game",
                        "workspace_root": workspace_root,
                        "created_at": "2026-03-01T00:00:00+00:00",
                        "schema_version": "1",
                    },
                    ensure_ascii=True,
                    indent=2,
                ),
                encoding="utf-8",
            )

            storage = Storage(data_root=data_dir)

            renamed_root = storage.project_root("proj_legacy123")
            self.assertEqual(renamed_root.name, "snake-game")
            self.assertFalse(legacy_root.exists())
            self.assertTrue((renamed_root / "state.json").exists())

            projects = storage.list_projects()
            self.assertEqual(projects[0]["folder_name"], "snake-game")


if __name__ == "__main__":
    unittest.main()
