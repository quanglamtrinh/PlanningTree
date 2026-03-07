from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.tests.support.codex_test_utils import fake_codex_cmd


class VersionHistoryIntegrationTests(unittest.TestCase):
    def test_version_history_and_restore_branching(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            os.environ["PLANNINGTREE_DATA_ROOT"] = data_dir
            os.environ["PLANNINGTREE_CODEX_CMD"] = fake_codex_cmd()
            os.environ["PLANNINGTREE_INTERPRETER_MODE"] = "stub"
            for key in [
                "PLANNINGTREE_WORKER_MODE",
                "PLANNINGTREE_SPLIT_SOURCE",
                "PLANNINGTREE_PLAN_SOURCE",
                "PLANNINGTREE_NODE_TITLE_SOURCE",
                "PLANNINGTREE_CODEX_TRANSPORT",
            ]:
                os.environ.pop(key, None)
            app = create_app()
            client = TestClient(app)

            project_id = client.post(
                "/v1/projects",
                json={
                    "name": "Versions",
                    "workspace_root": str(Path(ws_dir).resolve()),
                    "root_prompt": "Build checkout flow",
                    "root_context": {"why": "versioning test"},
                },
            ).json()["project_id"]

            versions_before = client.get(f"/v1/projects/{project_id}/versions")
            self.assertEqual(versions_before.status_code, 200)
            payload_before = versions_before.json()
            self.assertEqual(payload_before["active_version_id"], "v_0")
            self.assertEqual(len(payload_before["versions"]), 1)
            self.assertEqual(payload_before["versions"][0]["trigger"], "project_created")

            split = client.post(
                f"/v1/projects/{project_id}/nodes/NODE_ROOT/split",
                json={"mode": "slice"},
            )
            self.assertEqual(split.status_code, 200)

            versions_after_split = client.get(f"/v1/projects/{project_id}/versions")
            payload_after_split = versions_after_split.json()
            self.assertEqual(len(payload_after_split["versions"]), 2)
            active_after_split = payload_after_split["active_version_id"]
            self.assertNotEqual(active_after_split, "v_0")
            split_version = next(
                item for item in payload_after_split["versions"] if item["version_id"] == active_after_split
            )
            self.assertEqual(split_version["parent_version_id"], "v_0")
            self.assertEqual(split_version["trigger"], "split_node")

            restore_noop = client.post(
                f"/v1/projects/{project_id}/versions/{active_after_split}/restore",
                json={},
            )
            self.assertEqual(restore_noop.status_code, 200)
            self.assertEqual(restore_noop.json()["new_active_version_id"], active_after_split)

            restore_to_v0 = client.post(
                f"/v1/projects/{project_id}/versions/v_0/restore",
                json={},
            )
            self.assertEqual(restore_to_v0.status_code, 200)
            restore_payload = restore_to_v0.json()
            self.assertEqual(restore_payload["restored_from_version_id"], "v_0")
            self.assertGreaterEqual(int(restore_payload["reconcile_changes_count"]), 0)

            versions_after_restore = client.get(f"/v1/projects/{project_id}/versions")
            payload_after_restore = versions_after_restore.json()
            self.assertEqual(len(payload_after_restore["versions"]), 3)
            new_active = payload_after_restore["active_version_id"]
            self.assertEqual(new_active, restore_payload["new_active_version_id"])
            restored_record = next(
                item for item in payload_after_restore["versions"] if item["version_id"] == new_active
            )
            self.assertEqual(restored_record["trigger"], "rollback_restore")
            self.assertEqual(restored_record["parent_version_id"], "v_0")

            preview_snapshot = client.get(
                f"/v1/projects/{project_id}/versions/v_0/snapshot"
            )
            self.assertEqual(preview_snapshot.status_code, 200)
            self.assertEqual(preview_snapshot.json()["tree_state"]["current_node_id"], "NODE_ROOT")


if __name__ == "__main__":
    unittest.main()
