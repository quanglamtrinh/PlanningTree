from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage


def _pass_envelope() -> dict:
    return {
        "status": "PASS",
        "messages_for_user": [],
        "artifacts": [
            {
                "type": "summary",
                "ref": "stub://finish/pass",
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


class PassWorker:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def run(self, task_context: dict) -> dict:
        self.prompts.append(str(task_context.get("node_goal_parse", {}).get("what", "")))
        return _pass_envelope()


class AmbiguityBlockedWorker:
    def run(self, task_context: dict) -> dict:
        return {
            "status": "BLOCKED",
            "messages_for_user": ["Need clarification"],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://finish/blocked",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [{"blocker_type": "ambiguity"}],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


class ThreadAwareFlakyWorker:
    def __init__(self) -> None:
        self.thread_ids: list[str | None] = []
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        incoming_thread_id = task_context.get("execution_thread_id")
        self.thread_ids.append(
            incoming_thread_id if isinstance(incoming_thread_id, str) else None
        )
        envelope = _pass_envelope()
        envelope["execution_thread_id"] = "thread_1"
        if self.calls == 1:
            envelope["status"] = "FAIL"
            envelope["messages_for_user"] = ["Transient failure"]
            envelope["artifacts"][0]["ref"] = "stub://finish/fail"
        return envelope


class FinishFlowTests(unittest.TestCase):
    def _setup_runner(self, worker) -> tuple[LangGraphRunner, Storage, str, str]:
        data_dir = tempfile.TemporaryDirectory()
        ws_dir = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir.cleanup)
        self.addCleanup(ws_dir.cleanup)

        storage = Storage(data_root=data_dir.name)
        interpreter = Interpreter(mode="stub")
        orchestrator = Orchestrator(storage, worker, interpreter)
        lock_manager = LockManager(storage.project_root)
        runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)
        runner.RETRY_BACKOFF_SECONDS = [0, 0, 0]

        project_id = runner.create_project(
            name="FinishFlow",
            workspace_root=str(Path(ws_dir.name).resolve()),
            original_intent="finish flow",
            why="unit test",
        ).payload["project_id"]
        node_id = runner.create_node(
            project_id=project_id,
            parent_id="NODE_ROOT",
            node_type="task",
            goal_parse={"what": "Finish node"},
            transition_type="DEEPEN",
            planning_mode="finish",
        ).payload["node_id"]
        return runner, storage, project_id, node_id

    def test_finish_executes_directly_without_gate_planning_or_gate_runs(self) -> None:
        worker = PassWorker()
        runner, _, project_id, node_id = self._setup_runner(worker)
        runner.plan_gates(project_id, node_id)

        with patch.object(
            runner.orchestrator,
            "plan_gates",
            side_effect=AssertionError("plan_gates should not be called"),
        ), patch.object(
            runner.orchestrator,
            "run_gate",
            side_effect=AssertionError("run_gate should not be called"),
        ), patch.object(
            runner,
            "_run_gate_with_retries_locked",
            side_effect=AssertionError("_run_gate_with_retries_locked should not be called"),
        ):
            result = runner.finish_node(project_id, node_id).payload

        self.assertFalse(result["planned_now"])
        self.assertEqual(result["planning_source"], "direct_finish")
        self.assertIsNone(result["gate_id"])
        self.assertTrue(result["closed"])
        self.assertEqual(result["final_node_status"], "closed")

    def test_finish_prompt_override_persists_before_execution(self) -> None:
        worker = PassWorker()
        runner, _, project_id, node_id = self._setup_runner(worker)
        runner.plan_gates(project_id, node_id)

        result = runner.finish_node(project_id, node_id, prompt_override="Updated prompt").payload

        self.assertTrue(result["closed"])
        self.assertEqual(worker.prompts[-1], "Updated prompt")

    def test_finish_non_pass_resets_running_to_planned_without_creating_version(self) -> None:
        runner, _, project_id, node_id = self._setup_runner(AmbiguityBlockedWorker())
        runner.plan_gates(project_id, node_id)
        versions_before = runner.list_versions(project_id).payload

        result = runner.finish_node(project_id, node_id).payload
        snapshot = runner.get_snapshot(project_id).payload
        node = next(item for item in snapshot["tree_state"]["node_registry"] if item["id"] == node_id)
        versions_after = runner.list_versions(project_id).payload

        self.assertFalse(result["closed"])
        self.assertEqual(result["gate_status"], "BLOCKED")
        self.assertEqual(result["final_node_status"], "planned")
        self.assertEqual(node["status"], "planned")
        self.assertEqual(len(versions_after["versions"]), len(versions_before["versions"]))

    def test_finish_executes_non_leaf_without_auto_closing(self) -> None:
        runner, _, project_id, parent_node_id = self._setup_runner(PassWorker())
        child_node_id = runner.create_node(
            project_id=project_id,
            parent_id=parent_node_id,
            node_type="task",
            goal_parse={"what": "Child leaf"},
            transition_type="DEEPEN",
            planning_mode="finish",
        ).payload["node_id"]

        result = runner.finish_node(project_id, parent_node_id).payload
        final_snapshot = runner.get_snapshot(project_id).payload
        node_by_id = {
            item["id"]: item
            for item in final_snapshot["tree_state"]["node_registry"]
            if isinstance(item, dict) and item.get("id")
        }

        self.assertFalse(result["closed"])
        self.assertIsNone(result["version_id"])
        self.assertEqual(result["gate_status"], "PASS")
        self.assertEqual(result["final_node_status"], "planned")
        self.assertEqual(node_by_id[parent_node_id]["status"], "planned")
        self.assertEqual(node_by_id[child_node_id]["status"], "draft")
        self.assertTrue(
            any("active children" in message for message in result["messages_for_user"])
        )

    def test_finish_reuses_execution_thread_id_across_retries(self) -> None:
        worker = ThreadAwareFlakyWorker()
        runner, _, project_id, node_id = self._setup_runner(worker)
        runner.plan_gates(project_id, node_id)

        result = runner.finish_node(project_id, node_id).payload

        self.assertTrue(result["closed"])
        self.assertEqual(result["gate_status"], "PASS")
        self.assertEqual(result["execution_thread_id"], "thread_1")
        self.assertEqual(worker.thread_ids, [None, "thread_1"])


if __name__ == "__main__":
    unittest.main()
