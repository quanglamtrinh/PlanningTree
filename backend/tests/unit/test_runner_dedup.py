from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage


class CountingPassWorker:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://counting/pass",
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


class ThreadPassWorker(CountingPassWorker):
    def run(self, task_context: dict) -> dict:
        envelope = super().run(task_context)
        envelope["execution_thread_id"] = "thread_runner"
        return envelope


class RunnerDedupTests(unittest.TestCase):
    def test_same_client_key_is_deduplicated(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            worker = CountingPassWorker()
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker, interpreter)
            lock_manager = LockManager(storage.project_root)
            runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)

            project_id = runner.create_project(
                name="RunnerDedup",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="run one gate",
                why="verify client dedup",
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

            first = runner.run_gate(project_id, node_id, gate_id, "client-key-1").payload
            second = runner.run_gate(project_id, node_id, gate_id, "client-key-1").payload

            self.assertFalse(first["deduplicated"])
            self.assertTrue(second["deduplicated"])
            self.assertEqual(worker.calls, 1)

    def test_run_gate_returns_execution_thread_id_when_worker_provides_it(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            worker = ThreadPassWorker()
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker, interpreter)
            lock_manager = LockManager(storage.project_root)
            runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)

            project_id = runner.create_project(
                name="RunnerThread",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="run one gate",
                why="verify execution thread id",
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

            result = runner.run_gate(project_id, node_id, gate_id, "client-key-thread").payload

            self.assertEqual(result["execution_thread_id"], "thread_runner")


if __name__ == "__main__":
    unittest.main()
