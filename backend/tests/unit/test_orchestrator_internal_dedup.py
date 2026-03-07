from __future__ import annotations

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


class OrchestratorInternalDedupTests(unittest.TestCase):
    def test_same_internal_key_deduplicates(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, PassWorker(), interpreter)

            project_id = orchestrator.create_project(
                name="OrchestratorDedup",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="run one gate",
                why="verify internal dedup",
            )
            node_id = orchestrator.create_node(
                project_id=project_id,
                parent_id="NODE_ROOT",
                node_type="task",
                goal_parse={"what": "Run gate"},
                transition_type="DEEPEN",
                planning_mode="finish",
            )["node_id"]
            gate_id = orchestrator.plan_gates(project_id, node_id)["gate_plan"][0]["gate_id"]

            first = orchestrator.run_gate(
                project_id=project_id,
                node_id=node_id,
                gate_id=gate_id,
                internal_idempotency_key="internal-key-1",
                idempotency_key_client="client-key-1",
                attempt_no=1,
            )
            second = orchestrator.run_gate(
                project_id=project_id,
                node_id=node_id,
                gate_id=gate_id,
                internal_idempotency_key="internal-key-1",
                idempotency_key_client="client-key-1",
                attempt_no=1,
            )

            self.assertFalse(first["deduplicated"])
            self.assertTrue(second["deduplicated"])
            self.assertEqual(first["run_id"], second["run_id"])


if __name__ == "__main__":
    unittest.main()
