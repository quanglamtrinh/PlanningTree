from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage
from backend.worker_adapter import WorkerAdapter


class PlanningCaptureWorker:
    def __init__(self) -> None:
        self.last_planning_context: dict | None = None

    def run(self, task_context: dict) -> dict:
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://planning-capture/run",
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

    def plan_gates(self, task_context: dict) -> dict:
        self.last_planning_context = dict(task_context)
        return {
            "gate_plan": [
                {"gate_id": "GATE_X", "title": "Captured planning path", "status": "queued"}
            ],
            "planning_source": "real",
            "planning_warnings": [],
        }


class B4PlanningContextInjectionIntegrationTests(unittest.TestCase):
    def test_orchestrator_injects_planning_context_for_new_scope(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            worker = PlanningCaptureWorker()
            worker_adapter = WorkerAdapter(
                mode="real_codex_cli",
                plan_source="real",
                worker_override=worker,
            )
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker_adapter, interpreter)
            lock_manager = LockManager(storage.project_root)
            runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)

            project_id = runner.create_project(
                name="B4PlanningContext",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="Inject planning context",
                why="integration",
            ).payload["project_id"]

            sibling_a = runner.create_node(
                project_id=project_id,
                parent_id="NODE_ROOT",
                node_type="task",
                goal_parse={"what": "Sibling A"},
                transition_type="DEEPEN",
                planning_mode="finish",
            ).payload["node_id"]
            runner.close_node(project_id, sibling_a)

            target_node = runner.create_node(
                project_id=project_id,
                parent_id="NODE_ROOT",
                node_type="task",
                goal_parse={"what": "Target B"},
                transition_type="NEW_SCOPE",
                planning_mode="finish",
            ).payload["node_id"]

            snapshot = storage.load_snapshot(project_id)
            updated = copy.deepcopy(snapshot)
            updated["working_layer"]["recent_facts"] = [
                {"node_id": sibling_a, "fact": "from_a"},
                {"node_id": target_node, "fact": "from_b"},
            ]
            storage.commit_snapshot_with_events(
                project_id,
                updated,
                [{"type": "DELTA_APPLIED", "payload": {"seed_recent_facts": True}}],
                use_atomic_tx=True,
            )

            result = runner.plan_gates(project_id, target_node).payload
            self.assertEqual(result["planning_source"], "real")
            self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")

            self.assertIsNotNone(worker.last_planning_context)
            planning_context = worker.last_planning_context or {}
            self.assertEqual(planning_context.get("mode"), "plan_gates")
            self.assertIsNone(planning_context.get("gate_id"))
            self.assertEqual(planning_context.get("node_id"), target_node)
            self.assertEqual(planning_context.get("transition_type"), "NEW_SCOPE")

            recent_facts = planning_context.get("recent_facts", [])
            self.assertEqual(len(recent_facts), 1)
            self.assertEqual(recent_facts[0].get("node_id"), target_node)

            prior_summaries = planning_context.get("prior_node_summaries", [])
            self.assertEqual(len(prior_summaries), 1)
            self.assertEqual(prior_summaries[0].get("node_id"), sibling_a)


if __name__ == "__main__":
    unittest.main()

