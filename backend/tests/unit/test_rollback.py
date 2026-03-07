from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.orchestrator import Orchestrator
from backend.storage import Storage


class PassWorker:
    def run(self, task_context: dict) -> dict:
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {"type": "summary", "ref": "stub://pass", "version": "v1", "quality": "stub"}
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


class RollbackTests(unittest.TestCase):
    def test_rollback_filters_old_gate_runs_and_clears_running_status(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, PassWorker(), interpreter)

            project_id = orchestrator.create_project(
                name="Rollback",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="rollback",
                why="test",
            )

            checkpoint_snapshot = storage.load_snapshot(project_id)
            checkpoint_snapshot["snapshot_version"] = 5
            checkpoint_snapshot["tree_state"]["current_gate_id"] = "GATE_01"
            checkpoint_snapshot["tree_state"]["node_registry"][0]["status"] = "running"
            checkpoint_snapshot["tree_state"]["node_registry"][0]["gate_plan"] = [
                {"gate_id": "GATE_01", "status": "planned"}
            ]
            checkpoint_snapshot["gate_runs"] = [
                {
                    "run_id": "run_keep",
                    "idempotency_key": "old_1",
                    "node_id": "NODE_ROOT",
                    "gate_id": "GATE_01",
                    "status": "PASS",
                    "snapshot_version": 1,
                },
                {
                    "run_id": "run_drop",
                    "idempotency_key": "old_2",
                    "node_id": "NODE_ROOT",
                    "gate_id": "GATE_01",
                    "status": "PASS",
                    "snapshot_version": 99,
                },
            ]

            checkpoint_path = (
                storage.project_root(project_id)
                / "checkpoints"
                / "state"
                / "gate_GATE_01_5.json"
            )
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            checkpoint_path.write_text(
                json.dumps(checkpoint_snapshot, ensure_ascii=True, indent=2),
                encoding="utf-8",
            )

            result = orchestrator.rollback(project_id, "GATE_01")
            self.assertEqual(result["target_gate_id"], "GATE_01")

            latest = storage.load_snapshot(project_id)
            run_ids = {item["run_id"] for item in latest.get("gate_runs", [])}
            self.assertIn("run_keep", run_ids)
            self.assertNotIn("run_drop", run_ids)
            self.assertEqual(latest["tree_state"]["current_gate_id"], "GATE_01")
            self.assertFalse(
                any(
                    node.get("status") == "running"
                    for node in latest["tree_state"]["node_registry"]
                )
            )


if __name__ == "__main__":
    unittest.main()
