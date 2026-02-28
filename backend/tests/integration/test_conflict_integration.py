from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import ConflictError, Orchestrator
from backend.storage import Storage


class SlowPassWorker:
    def __init__(self) -> None:
        self.started = threading.Event()

    def run(self, task_context: dict) -> dict:
        self.started.set()
        time.sleep(0.2)
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://slow/pass",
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


class ConflictIntegrationTests(unittest.TestCase):
    def test_parallel_gate_run_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            worker = SlowPassWorker()
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker, interpreter)
            lock_manager = LockManager(storage.project_root, stale_timeout_seconds=60)
            runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)

            project_id = runner.create_project(
                name="Conflict",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="conflict test",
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

            first_result: dict = {}

            def _first_run() -> None:
                first_result.update(
                    runner.run_gate(project_id, node_id, gate_id, "parallel-key-1").payload
                )

            thread = threading.Thread(target=_first_run)
            thread.start()
            self.assertTrue(worker.started.wait(timeout=1.0))

            with self.assertRaises(ConflictError):
                runner.run_gate(project_id, node_id, gate_id, "parallel-key-2")

            thread.join(timeout=2)
            self.assertEqual(first_result.get("gate_status"), "PASS")


if __name__ == "__main__":
    unittest.main()
