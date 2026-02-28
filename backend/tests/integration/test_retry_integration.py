from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage


class FlakyWorker:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        if self.calls == 1:
            return {
                "status": "FAIL",
                "messages_for_user": ["Transient failure"],
                "artifacts": [
                    {
                        "type": "summary",
                        "ref": "stub://flaky/fail",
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
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://flaky/pass",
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


class AmbiguousWorker:
    def run(self, task_context: dict) -> dict:
        return {
            "status": "BLOCKED",
            "messages_for_user": ["What should happen for edge condition X?"],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://blocked/ambiguity",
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


class ExternalDependencyWorker:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        if self.calls == 1:
            return {
                "status": "BLOCKED",
                "messages_for_user": ["Waiting for external system"],
                "artifacts": [
                    {
                        "type": "summary",
                        "ref": "stub://blocked/external_dependency",
                        "version": "v1",
                        "quality": "stub",
                    }
                ],
                "context_delta": {
                    "decisions": [],
                    "adrs": [],
                    "open_questions": [],
                    "facts": [{"blocker_type": "external_dependency"}],
                    "assumptions": [],
                },
                "metrics": {"latency_ms": 1},
            }
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://blocked/external_dependency/recovered",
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


class ScopeViolationWorker:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        return {
            "status": "BLOCKED",
            "messages_for_user": ["Forbidden path access attempted"],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://blocked/scope_violation",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [{"blocker_type": "scope_violation"}],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


class UnknownBlockerWorker:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        return {
            "status": "BLOCKED",
            "messages_for_user": ["Blocked without classifier hint"],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://blocked/unknown",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [{"note": "no blocker type"}],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


class RetryIntegrationTests(unittest.TestCase):
    def _setup_runner(self, worker) -> tuple[LangGraphRunner, str]:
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
            name="RetryFlow",
            workspace_root=str(Path(ws_dir.name).resolve()),
            original_intent="retry",
            why="integration",
        ).payload["project_id"]
        node_id = runner.create_node(
            project_id=project_id,
            parent_id="NODE_ROOT",
            node_type="task",
            goal_parse={"what": "Retry gate"},
            transition_type="DEEPEN",
            planning_mode="finish",
        ).payload["node_id"]
        gate_id = runner.plan_gates(project_id, node_id).payload["gate_plan"][0]["gate_id"]
        return runner, project_id, node_id, gate_id

    def test_retry_fail_then_pass(self) -> None:
        worker = FlakyWorker()
        runner, project_id, node_id, gate_id = self._setup_runner(worker)
        result = runner.run_gate(project_id, node_id, gate_id, "retry-key-1").payload
        self.assertEqual(result["gate_status"], "PASS")
        self.assertGreaterEqual(worker.calls, 2)
        self.assertTrue(
            any(event.get("type") == "RETRY_ATTEMPT" for event in result.get("events", []))
        )

    def test_blocked_ambiguity_has_no_retry(self) -> None:
        worker = AmbiguousWorker()
        runner, project_id, node_id, gate_id = self._setup_runner(worker)
        result = runner.run_gate(project_id, node_id, gate_id, "amb-key-1").payload
        self.assertEqual(result["gate_status"], "BLOCKED")
        self.assertEqual(result.get("blocker_type"), "ambiguity")
        self.assertFalse(
            any(event.get("type") == "RETRY_ATTEMPT" for event in result.get("events", []))
        )

    def test_blocked_external_dependency_retries_then_passes(self) -> None:
        worker = ExternalDependencyWorker()
        runner, project_id, node_id, gate_id = self._setup_runner(worker)
        result = runner.run_gate(project_id, node_id, gate_id, "ext-key-1").payload
        self.assertEqual(result["gate_status"], "PASS")
        self.assertGreaterEqual(worker.calls, 2)
        self.assertTrue(
            any(event.get("type") == "RETRY_ATTEMPT" for event in result.get("events", []))
        )

    def test_blocked_scope_violation_has_no_retry(self) -> None:
        worker = ScopeViolationWorker()
        runner, project_id, node_id, gate_id = self._setup_runner(worker)
        result = runner.run_gate(project_id, node_id, gate_id, "scope-key-1").payload
        self.assertEqual(result["gate_status"], "BLOCKED")
        self.assertEqual(result.get("blocker_type"), "scope_violation")
        self.assertEqual(worker.calls, 1)
        self.assertFalse(
            any(event.get("type") == "RETRY_ATTEMPT" for event in result.get("events", []))
        )
        self.assertTrue(
            any(event.get("type") == "BLOCKER_CLASSIFIED" for event in result.get("events", []))
        )

    def test_blocked_unknown_has_no_retry(self) -> None:
        worker = UnknownBlockerWorker()
        runner, project_id, node_id, gate_id = self._setup_runner(worker)
        result = runner.run_gate(project_id, node_id, gate_id, "unknown-key-1").payload
        self.assertEqual(result["gate_status"], "BLOCKED")
        self.assertEqual(result.get("blocker_type"), "unknown")
        self.assertEqual(worker.calls, 1)
        self.assertFalse(
            any(event.get("type") == "RETRY_ATTEMPT" for event in result.get("events", []))
        )


if __name__ == "__main__":
    unittest.main()
