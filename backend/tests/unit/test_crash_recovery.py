from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.storage import Storage


class CrashRecoveryTests(unittest.TestCase):
    def test_recovery_double_apply_guard_skips_duplicate_tx_events(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            project_id = storage.create_project(
                name="RecoveryGuard",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="x",
                why="y",
            )
            snapshot = storage.load_snapshot(project_id)
            updated = dict(snapshot)
            committed_snapshot, committed_events = storage.commit_snapshot_with_events(
                project_id,
                updated,
                [{"type": "DELTA_APPLIED", "payload": {"probe": True}}],
                use_atomic_tx=True,
            )
            self.assertTrue(committed_events)

            tx_path = (
                Path(data_dir)
                / "users"
                / "local"
                / "projects"
                / project_id
                / "tx"
                / "pending_duplicate.json"
            )
            tx_payload = {
                "snapshot": committed_snapshot,
                "audit_events": committed_events,
            }
            tx_path.write_text(json.dumps(tx_payload, ensure_ascii=True), encoding="utf-8")

            before_count = len(storage.iter_audit_since(project_id, 0))
            storage.recover_pending_transactions(project_id)
            after_count = len(storage.iter_audit_since(project_id, 0))

            self.assertEqual(before_count, after_count)
            self.assertFalse(tx_path.exists())

    def test_recovery_marker_does_not_bump_snapshot_version(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            project_id = storage.create_project(
                name="RecoveryMarker",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="x",
                why="y",
            )
            state_path = (
                Path(data_dir) / "users" / "local" / "projects" / project_id / "state.json"
            )
            state = json.loads(state_path.read_text(encoding="utf-8"))
            base_version = int(state["snapshot_version"])
            base_seq = int(state["last_audit_seq"])

            tx_snapshot = dict(state)
            tx_snapshot["snapshot_version"] = base_version + 1
            tx_snapshot["last_audit_seq"] = base_seq + 1
            tx_snapshot["updated_at"] = state["updated_at"]

            tx_path = (
                Path(data_dir)
                / "users"
                / "local"
                / "projects"
                / project_id
                / "tx"
                / "pending_recovery.json"
            )
            tx_payload = {
                "snapshot": tx_snapshot,
                "audit_events": [
                    {
                        "seq": base_seq + 1,
                        "event_id": "evt_tx_test",
                        "timestamp": tx_snapshot["updated_at"],
                        "actor": "orchestrator",
                        "type": "DELTA_APPLIED",
                        "payload": {"tx": True},
                        "project_id": project_id,
                        "node_id": None,
                        "gate_id": None,
                    }
                ],
            }
            tx_path.write_text(json.dumps(tx_payload, ensure_ascii=True), encoding="utf-8")

            storage.recover_pending_transactions(project_id)
            recovered = storage.load_snapshot(project_id)
            self.assertEqual(recovered["snapshot_version"], base_version + 1)

            events = storage.iter_audit_since(project_id, 0)
            self.assertIn("RECOVERED_FROM_TX", [event.get("type") for event in events])


if __name__ == "__main__":
    unittest.main()
