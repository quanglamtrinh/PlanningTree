from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage
from backend.worker_adapter import WorkerAdapter


class EndToEndFlowTests(unittest.TestCase):
    def test_project_node_plan_run_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            lock_manager = LockManager(storage.project_root)
            worker = WorkerAdapter(mode="deterministic_stub")
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker, interpreter)
            runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)

            project_id = runner.create_project(
                name="Demo",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="Build minimal flow",
                why="validate workflow",
            ).payload["project_id"]

            created = runner.create_node(
                project_id=project_id,
                parent_id="NODE_ROOT",
                node_type="task",
                goal_parse={"what": "Implement gate run"},
                transition_type="DEEPEN",
                planning_mode="finish",
            ).payload
            node_id = created["node_id"]
            gate_plan = runner.plan_gates(project_id, node_id).payload["gate_plan"]
            gate_id = gate_plan[0]["gate_id"]

            run_result = runner.run_gate(
                project_id=project_id,
                node_id=node_id,
                gate_id=gate_id,
                idempotency_key="idem-1",
            ).payload
            self.assertFalse(run_result["deduplicated"])
            self.assertEqual(run_result["gate_status"], "PASS")
            run_snapshot_version = int(run_result["snapshot_version"])

            dedup_result = runner.run_gate(
                project_id=project_id,
                node_id=node_id,
                gate_id=gate_id,
                idempotency_key="idem-1",
            ).payload
            self.assertTrue(dedup_result["deduplicated"])

            checkpoint = (
                Path(data_dir)
                / "users"
                / "local"
                / "projects"
                / project_id
                / "checkpoints"
                / "state"
            )
            files = list(checkpoint.glob(f"gate_{gate_id}_*.json"))
            self.assertTrue(files)

            rollback_result = runner.rollback(project_id, gate_id).payload
            self.assertEqual(rollback_result["target_gate_id"], gate_id)
            self.assertGreater(int(rollback_result["snapshot_version"]), run_snapshot_version)
            snapshot_after_rollback = runner.get_snapshot(project_id).payload
            rollback_node = next(
                node for node in snapshot_after_rollback["tree_state"]["node_registry"] if node["id"] == node_id
            )
            self.assertTrue(isinstance(rollback_node.get("gate_plan"), list))
            self.assertTrue(rollback_node["gate_plan"])
            first_gate = rollback_node["gate_plan"][0]
            self.assertIn("gate_id", first_gate)
            self.assertIn("title", first_gate)
            self.assertIn("status", first_gate)


if __name__ == "__main__":
    unittest.main()
