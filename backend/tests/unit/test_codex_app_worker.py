from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock, patch

from backend.codex_app_client import (
    CodexAppClient,
    CodexTransportError,
    CodexTransportNotFound,
    CodexTransportTimeout,
    StdioTransport,
)
from backend.codex_planner import RealCodexPlanner
from backend.codex_worker import CodexAppWorker, DeterministicStubWorker, RealCodexCliWorker
from backend.node_title_planner import NodeTitlePlanner
from backend.worker_adapter import WorkerAdapter


def _valid_envelope_payload() -> dict:
    return {
        "status": "PASS",
        "messages_for_user": [],
        "artifacts": [
            {
                "type": "summary",
                "ref": "stub://ok",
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


def _task_context() -> dict:
    return {
        "project_id": "proj_test",
        "node_id": "NODE_A",
        "gate_id": "GATE_01",
        "attempt_no": 1,
        "node_goal_parse": {"what": "Implement gate", "why": "test"},
        "current_scope_fence": {"allowed_paths": [], "forbidden_paths": []},
        "artifact_targets": [],
    }


def _plan_context() -> dict:
    return {
        "mode": "plan_gates",
        "node_id": "NODE_A",
        "transition_type": "DEEPEN",
        "original_intent": "Create task -> plan -> run",
        "node_goal_parse": {"what": "Implement current task slice"},
        "current_scope_fence": {"allowed_paths": [], "forbidden_paths": []},
        "relevant_decisions": [],
        "blocking_open_questions": [],
        "active_assumptions": [],
        "references": [],
        "recent_facts": [],
        "prior_node_summaries": [],
    }


# ---------------------------------------------------------------------------
# CodexAppWorker tests
# ---------------------------------------------------------------------------


class CodexAppWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_client = MagicMock()
        self.worker = CodexAppWorker(client=self.mock_client)

    def test_valid_json_returns_pass_envelope(self) -> None:
        payload = _valid_envelope_payload()
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t1",
        }
        envelope = self.worker.run(_task_context())
        self.assertEqual(envelope["status"], "PASS")
        self.assertIn("latency_ms", envelope.get("metrics", {}))
        self.mock_client.send_prompt.assert_called_once()

    def test_invalid_json_maps_to_blocked(self) -> None:
        self.mock_client.send_prompt.return_value = {
            "stdout": "not json at all",
            "thread_id": "t2",
        }
        envelope = self.worker.run(_task_context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(
                item.get("worker_error_code") == "invalid_json_output"
                for item in facts
                if isinstance(item, dict)
            )
        )

    def test_timeout_maps_to_blocked_external_dependency(self) -> None:
        self.mock_client.send_prompt.side_effect = CodexTransportTimeout(
            "timed out"
        )
        envelope = self.worker.run(_task_context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(
                item.get("blocker_type") == "external_dependency"
                for item in facts
                if isinstance(item, dict)
            )
        )

    def test_not_found_maps_to_blocked_unknown(self) -> None:
        self.mock_client.send_prompt.side_effect = CodexTransportNotFound(
            "not available"
        )
        envelope = self.worker.run(_task_context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(
                item.get("blocker_type") == "unknown"
                for item in facts
                if isinstance(item, dict)
            )
        )

    def test_transport_error_maps_to_blocked_unknown(self) -> None:
        self.mock_client.send_prompt.side_effect = CodexTransportError(
            "something went wrong"
        )
        envelope = self.worker.run(_task_context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(
                item.get("worker_error_code") == "codex_app_server_error"
                for item in facts
                if isinstance(item, dict)
            )
        )

    def test_invalid_envelope_schema_falls_back_to_blocked(self) -> None:
        payload = {"status": "INVALID_STATUS", "artifacts": [], "context_delta": {}}
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t3",
        }
        envelope = self.worker.run(_task_context())
        self.assertEqual(envelope["status"], "BLOCKED")


# ---------------------------------------------------------------------------
# RealCodexPlanner with codex_client tests
# ---------------------------------------------------------------------------


class RealCodexPlannerWithClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mock_client = MagicMock()
        self.planner = RealCodexPlanner(
            codex_cmd="codex",
            timeout_sec=10,
            codex_client=self.mock_client,
        )
        self.task_context = _plan_context()

    def test_routes_through_client_on_success(self) -> None:
        payload = {
            "gate_plan": [
                {"gate_id": "GATE_01", "title": "Custom", "status": "planned"}
            ],
            "planning_warnings": [],
        }
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t1",
        }
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["planning_source"], "real")
        self.mock_client.send_prompt.assert_called_once()

    def test_transport_error_maps_to_fallback(self) -> None:
        self.mock_client.send_prompt.side_effect = CodexTransportError(
            "connection lost"
        )
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_exec_error")

    def test_client_invalid_json_maps_to_fallback_parse_error(self) -> None:
        self.mock_client.send_prompt.return_value = {
            "stdout": "not json",
            "thread_id": "t2",
        }
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_parse_error")


# ---------------------------------------------------------------------------
# NodeTitlePlanner with codex_client tests
# ---------------------------------------------------------------------------


class NodeTitlePlannerWithClientTests(unittest.TestCase):
    def _items(self) -> list[dict]:
        return [
            {"node_key": "n1", "node_prompt": "Build the API", "node_type": "task"},
            {"node_key": "n2", "node_prompt": "Write the tests", "node_type": "task"},
        ]

    def test_titles_returned_via_client(self) -> None:
        mock_client = MagicMock()
        payload = {"titles": {"n1": "Build API", "n2": "Write Tests"}}
        mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t1",
        }
        planner = NodeTitlePlanner(source="real", codex_client=mock_client)
        result = planner.generate_titles(self._items())
        self.assertEqual(result["n1"], "Build API")
        self.assertEqual(result["n2"], "Write Tests")
        mock_client.send_prompt.assert_called_once()

    def test_transport_error_falls_back_to_deterministic(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.side_effect = CodexTransportError("fail", "api_error")
        planner = NodeTitlePlanner(source="real", codex_client=mock_client)
        result = planner.generate_titles(self._items())
        # Deterministic fallback — both keys must be present
        self.assertIn("n1", result)
        self.assertIn("n2", result)

    def test_invalid_json_falls_back_to_deterministic(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {"stdout": "garbage", "thread_id": "t1"}
        planner = NodeTitlePlanner(source="real", codex_client=mock_client)
        result = planner.generate_titles(self._items())
        self.assertIn("n1", result)
        self.assertIn("n2", result)

    def test_deterministic_source_skips_client(self) -> None:
        mock_client = MagicMock()
        planner = NodeTitlePlanner(source="deterministic", codex_client=mock_client)
        result = planner.generate_titles(self._items())
        mock_client.send_prompt.assert_not_called()
        self.assertIn("n1", result)

    def test_empty_items_returns_empty_dict(self) -> None:
        mock_client = MagicMock()
        planner = NodeTitlePlanner(source="real", codex_client=mock_client)
        result = planner.generate_titles([])
        self.assertEqual(result, {})
        mock_client.send_prompt.assert_not_called()


# ---------------------------------------------------------------------------
# WorkerAdapter with codex_client mode selection
# ---------------------------------------------------------------------------


class WorkerAdapterWithClientTests(unittest.TestCase):
    def _mock_client(self) -> MagicMock:
        client = MagicMock()
        client.is_alive.return_value = True
        return client

    def test_codex_app_mode_creates_codex_app_worker(self) -> None:
        client = self._mock_client()
        adapter = WorkerAdapter(mode="codex_app", codex_client=client)
        self.assertIsInstance(adapter.real_worker, CodexAppWorker)

    def test_codex_app_server_alias_creates_codex_app_worker(self) -> None:
        client = self._mock_client()
        adapter = WorkerAdapter(mode="codex_app_server", codex_client=client)
        self.assertIsInstance(adapter.real_worker, CodexAppWorker)

    def test_real_codex_cli_without_client_creates_cli_worker(self) -> None:
        adapter = WorkerAdapter(mode="real_codex_cli", codex_client=None)
        self.assertIsInstance(adapter.real_worker, RealCodexCliWorker)

    def test_deterministic_stub_mode_ignores_client(self) -> None:
        client = self._mock_client()
        adapter = WorkerAdapter(mode="deterministic_stub", codex_client=client)
        self.assertIsInstance(adapter.stub_worker, DeterministicStubWorker)
        worker = adapter._worker()
        self.assertIsInstance(worker, DeterministicStubWorker)

    def test_run_split_via_client_success_path(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {
            "stdout": '{"result": "ok"}',
            "thread_id": "t1",
        }
        adapter = WorkerAdapter(mode="codex_app", codex_client=mock_client)
        result = adapter._run_split_codex_call("some prompt", stage="split_generation")
        self.assertTrue(result["ok"])
        self.assertEqual(result["returncode"], 0)
        mock_client.send_prompt.assert_called_once()

    def test_run_split_via_client_timeout_returns_fallback_timeout(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.side_effect = CodexTransportTimeout("timed out")
        adapter = WorkerAdapter(mode="codex_app", codex_client=mock_client)
        result = adapter._run_split_codex_call("prompt", stage="split_generation")
        self.assertFalse(result["ok"])
        self.assertEqual(result["split_source"], "fallback_timeout")

    def test_run_split_via_client_error_returns_fallback_error(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.side_effect = CodexTransportError("rpc fail", "rpc_error")
        adapter = WorkerAdapter(mode="codex_app", codex_client=mock_client)
        result = adapter._run_split_codex_call("prompt", stage="drift_evaluation")
        self.assertFalse(result["ok"])
        self.assertEqual(result["split_source"], "fallback_error")

    def test_planner_receives_client(self) -> None:
        mock_client = MagicMock()
        adapter = WorkerAdapter(mode="real_codex_cli", codex_client=mock_client)
        self.assertIs(adapter.real_planner._client, mock_client)

    def test_run_split_via_client_forwards_thread_id(self) -> None:
        """_run_split_codex_call passes thread_id kwarg to send_prompt."""
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {"stdout": "{}", "thread_id": "t42"}
        adapter = WorkerAdapter(mode="codex_app", codex_client=mock_client)
        adapter._run_split_codex_call("some prompt", stage="split_generation", thread_id="t42")
        mock_client.send_prompt.assert_called_once()
        _, kwargs = mock_client.send_prompt.call_args
        self.assertEqual(kwargs.get("thread_id"), "t42")

    def test_run_split_via_client_returns_thread_id(self) -> None:
        """_run_split_codex_call return dict contains thread_id from response."""
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {"stdout": "{}", "thread_id": "t99"}
        adapter = WorkerAdapter(mode="codex_app", codex_client=mock_client)
        result = adapter._run_split_codex_call("prompt", stage="split_generation")
        self.assertTrue(result["ok"])
        self.assertEqual(result.get("thread_id"), "t99")


# ---------------------------------------------------------------------------
# CodexAppClient lifecycle
# ---------------------------------------------------------------------------


class CodexAppClientLifecycleTests(unittest.TestCase):
    def test_start_delegates_to_transport(self) -> None:
        transport = MagicMock()
        transport.is_alive.return_value = True
        client = CodexAppClient(transport)
        client.start()
        transport.start.assert_called_once()
        self.assertTrue(client.is_alive())

    def test_stop_delegates_to_transport(self) -> None:
        transport = MagicMock()
        transport.is_alive.return_value = True
        client = CodexAppClient(transport)
        client.start()
        client.stop()
        transport.stop.assert_called_once()
        self.assertFalse(client.is_alive())

    def test_send_prompt_auto_starts_if_not_started(self) -> None:
        transport = MagicMock()
        transport.is_alive.return_value = True
        transport.send_prompt.return_value = {"stdout": "{}", "thread_id": "t1"}
        client = CodexAppClient(transport)
        client.send_prompt("hello")
        transport.start.assert_called_once()

    def test_double_stop_is_safe(self) -> None:
        transport = MagicMock()
        transport.is_alive.return_value = True
        client = CodexAppClient(transport)
        client.start()
        client.stop()
        client.stop()  # should not raise
        transport.stop.assert_called_once()

    def test_stop_before_start_is_safe(self) -> None:
        transport = MagicMock()
        client = CodexAppClient(transport)
        client.stop()  # never started
        transport.stop.assert_not_called()


# ---------------------------------------------------------------------------
# StdioTransport: binary not found
# ---------------------------------------------------------------------------


class StdioTransportInitTests(unittest.TestCase):
    def test_raises_not_found_when_binary_missing(self) -> None:
        transport = StdioTransport(codex_cmd="definitely_nonexistent_binary_xyz_abc")
        with self.assertRaises(CodexTransportNotFound):
            transport.start()

    def test_is_alive_false_before_start(self) -> None:
        transport = StdioTransport()
        self.assertFalse(transport.is_alive())

    def test_stop_when_not_started_is_safe(self) -> None:
        transport = StdioTransport()
        transport.stop()  # should not raise


if __name__ == "__main__":
    unittest.main()
