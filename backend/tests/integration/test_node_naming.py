from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.tests.support.codex_test_utils import fake_codex_cmd


class NodeNamingIntegrationTests(unittest.TestCase):
    def _setup_client(self) -> tuple[TestClient, str, Any]:
        data_dir = tempfile.TemporaryDirectory()
        ws_dir = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir.cleanup)
        self.addCleanup(ws_dir.cleanup)
        os.environ["PLANNINGTREE_DATA_ROOT"] = data_dir.name
        os.environ["PLANNINGTREE_CODEX_CMD"] = fake_codex_cmd()
        os.environ["PLANNINGTREE_INTERPRETER_MODE"] = "stub"
        for key in [
            "PLANNINGTREE_WORKER_MODE",
            "PLANNINGTREE_SPLIT_SOURCE",
            "PLANNINGTREE_NODE_TITLE_SOURCE",
            "PLANNINGTREE_PLAN_SOURCE",
            "PLANNINGTREE_CODEX_TRANSPORT",
        ]:
            os.environ.pop(key, None)
        app = create_app()
        client = TestClient(app)
        project_id = client.post(
            "/v1/projects",
            json={
                "name": "Naming",
                "workspace_root": str(Path(ws_dir.name).resolve()),
                "root_prompt": "Build checkout and refunds",
                "root_context": {},
            },
        ).json()["project_id"]
        return client, project_id, app

    def test_manual_create_node_assigns_sequential_numbers(self) -> None:
        client, project_id, app = self._setup_client()
        create_1 = client.post(
            f"/v1/projects/{project_id}/nodes",
            json={
                "parent_id": "NODE_ROOT",
                "node_type": "task",
                "goal_parse": {"what": "Implement API contract"},
                "transition_type": "DEEPEN",
                "planning_mode": None,
            },
        )
        self.assertEqual(create_1.status_code, 200)
        create_2 = client.post(
            f"/v1/projects/{project_id}/nodes",
            json={
                "parent_id": "NODE_ROOT",
                "node_type": "task",
                "goal_parse": {"what": "Implement UI flow"},
                "transition_type": "DEEPEN",
                "planning_mode": None,
            },
        )
        self.assertEqual(create_2.status_code, 200)

        snapshot = client.get(f"/v1/projects/{project_id}/snapshot").json()
        nodes = {node["id"]: node for node in snapshot["tree_state"]["node_registry"]}
        first = nodes[create_1.json()["node_id"]]
        second = nodes[create_2.json()["node_id"]]
        self.assertEqual(first.get("hierarchical_number"), "1")
        self.assertEqual(second.get("hierarchical_number"), "2")
        self.assertTrue(first.get("short_title"))
        self.assertTrue(second.get("short_title"))
        full_path = app.state.runner.orchestrator.compute_full_path(snapshot, second["id"])
        self.assertIn("Root > Task 2 ·", full_path)

    def test_ws_split_assigns_epic_and_phase_numbers(self) -> None:
        client, project_id, _ = self._setup_client()
        split = client.post(
            f"/v1/projects/{project_id}/nodes/NODE_ROOT/split",
            json={"mode": "walking_skeleton"},
        )
        self.assertEqual(split.status_code, 200)
        snapshot = client.get(f"/v1/projects/{project_id}/snapshot").json()
        created = set(split.json()["created_node_ids"])
        created_nodes = [n for n in snapshot["tree_state"]["node_registry"] if n["id"] in created]
        epics = [node for node in created_nodes if node.get("type") == "epic"]
        phases = [node for node in created_nodes if node.get("type") == "phase"]
        self.assertEqual({epic.get("hierarchical_number") for epic in epics}, {"1", "2"})
        self.assertEqual(
            {node.get("hierarchical_number") for node in phases},
            {"1.A", "1.B", "1.C", "2.A", "2.B", "2.C"},
        )

    def test_nested_slice_and_resplit_keep_numbering_scheme(self) -> None:
        client, project_id, app = self._setup_client()
        root_split = client.post(
            f"/v1/projects/{project_id}/nodes/NODE_ROOT/split",
            json={"mode": "slice"},
        )
        self.assertEqual(root_split.status_code, 200)
        snapshot = client.get(f"/v1/projects/{project_id}/snapshot").json()
        nodes = {node["id"]: node for node in snapshot["tree_state"]["node_registry"]}
        active_root_children = [
            nodes[node_id]
            for node_id in nodes["NODE_ROOT"]["children_ids"]
            if node_id in nodes and not nodes[node_id].get("is_superseded")
        ]
        self.assertTrue(active_root_children)
        target = active_root_children[0]
        target_number = str(target.get("hierarchical_number"))
        self.assertTrue(target_number)

        nested_split = client.post(
            f"/v1/projects/{project_id}/nodes/{target['id']}/split",
            json={"mode": "slice"},
        )
        self.assertEqual(nested_split.status_code, 200)
        before_resplit = client.get(f"/v1/projects/{project_id}/snapshot").json()
        before_nodes = {node["id"]: node for node in before_resplit["tree_state"]["node_registry"]}
        before_active_ids = [
            child_id
            for child_id in before_nodes[target["id"]]["children_ids"]
            if child_id in before_nodes and not before_nodes[child_id].get("is_superseded")
        ]
        before_numbers = [before_nodes[node_id].get("hierarchical_number") for node_id in before_active_ids]
        self.assertTrue(all(str(num).startswith(f"{target_number}.") for num in before_numbers))

        resplit = client.post(
            f"/v1/projects/{project_id}/nodes/{target['id']}/split",
            json={"mode": "slice", "confirmed": True},
        )
        self.assertEqual(resplit.status_code, 200)
        after = client.get(f"/v1/projects/{project_id}/snapshot").json()
        after_nodes = {node["id"]: node for node in after["tree_state"]["node_registry"]}
        superseded_numbers = [
            after_nodes[node_id].get("hierarchical_number")
            for node_id in before_active_ids
            if after_nodes[node_id].get("is_superseded")
        ]
        self.assertEqual(superseded_numbers, before_numbers)

        new_active_ids = [
            child_id
            for child_id in after_nodes[target["id"]]["children_ids"]
            if child_id in after_nodes and not after_nodes[child_id].get("is_superseded")
        ]
        new_numbers = [after_nodes[node_id].get("hierarchical_number") for node_id in new_active_ids]
        self.assertEqual(new_numbers, before_numbers)
        if new_active_ids:
            path = app.state.runner.orchestrator.compute_full_path(after, new_active_ids[0])
            self.assertIn("Root > Slice", path)


if __name__ == "__main__":
    unittest.main()
