from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage


class CaptureWorker:
    def __init__(self) -> None:
        self.last_task_context: dict | None = None

    def run(self, task_context: dict) -> dict:
        self.last_task_context = dict(task_context)
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://capture/pass",
                    "version": "v1",
                    "quality": "stub",
                }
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


class B2ContextInjectionIntegrationTests(unittest.TestCase):
    def test_orchestrator_injects_artifact_targets_for_run_gate(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            worker = CaptureWorker()
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker, interpreter)
            lock_manager = LockManager(storage.project_root)
            runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)

            project_id = runner.create_project(
                name="B2Context",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="Inject run context",
                why="integration",
            ).payload["project_id"]
            node_id = runner.create_node(
                project_id=project_id,
                parent_id="NODE_ROOT",
                node_type="task",
                goal_parse={"what": "Run gate"},
                transition_type="DEEPEN",
                planning_mode="finish",
            ).payload["node_id"]
            gate_id = runner.plan_gates(project_id, node_id).payload["gate_plan"][0]["gate_id"]

            run_result = runner.run_gate(
                project_id=project_id,
                node_id=node_id,
                gate_id=gate_id,
                idempotency_key="b2-context-1",
            ).payload
            self.assertEqual(run_result["gate_status"], "PASS")

            self.assertIsNotNone(worker.last_task_context)
            task_context = worker.last_task_context or {}
            self.assertEqual(task_context.get("mode"), "run_gate")
            self.assertEqual(task_context.get("project_id"), project_id)
            self.assertEqual(task_context.get("gate_id"), gate_id)
            self.assertEqual(task_context.get("attempt_no"), 1)
            self.assertEqual(task_context.get("transition_type"), "DEEPEN")
            scope_fence = task_context.get("current_scope_fence", {})
            self.assertTrue(isinstance(scope_fence, dict))
            self.assertIn("allowed_paths", scope_fence)
            self.assertIn("forbidden_paths", scope_fence)
            targets = task_context.get("artifact_targets", [])
            self.assertTrue(isinstance(targets, list))
            self.assertEqual(len(targets), 1)
            target = targets[0]
            self.assertEqual(target.get("artifact_id"), "demo_txt")
            self.assertTrue(target.get("required"))
            path_value = str(target.get("path", ""))
            self.assertIn(node_id, path_value)
            self.assertIn(gate_id, path_value)
            self.assertIn("attempt_1", path_value)
            self.assertTrue(path_value.endswith("demo.txt"))


if __name__ == "__main__":
    unittest.main()
