from __future__ import annotations

import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from backend.codex_app_client import (
    CodexAppClient,
    CodexTransportError,
    CodexTransportNotFound,
    CodexTransportTimeout,
    StdioTransport,
)
from backend.codex_worker import CodexAppWorker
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


def _finish_task_context(workspace_root: str = "/tmp/workspace") -> dict:
    context = _task_context()
    context.update(
        {
            "execution_mode": "finish_task",
            "node_short_title": "Implement user login",
            "node_prompt": "Add a login endpoint that returns a JWT token.",
            "workspace_root": workspace_root,
        }
    )
    return context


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
        self.assertEqual(envelope.get("execution_thread_id"), "t1")
        self.assertIn("latency_ms", envelope.get("metrics", {}))
        self.mock_client.send_prompt.assert_called_once()

    def test_forwards_execution_thread_id_to_client(self) -> None:
        payload = _valid_envelope_payload()
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t2",
        }
        task_context = _task_context()
        task_context["execution_thread_id"] = "thread_in"

        envelope = self.worker.run(task_context)

        self.assertEqual(envelope.get("execution_thread_id"), "t2")
        _, kwargs = self.mock_client.send_prompt.call_args
        self.assertEqual(kwargs.get("thread_id"), "thread_in")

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
        self.mock_client.send_prompt.side_effect = CodexTransportTimeout("timed out")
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
        self.mock_client.send_prompt.side_effect = CodexTransportNotFound("not available")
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
        self.mock_client.send_prompt.side_effect = CodexTransportError("something went wrong")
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

    def test_finish_task_uses_natural_prompt(self) -> None:
        payload = _valid_envelope_payload()
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t4",
        }
        with tempfile.TemporaryDirectory() as workspace_dir, patch.object(
            self.worker,
            "_build_finish_task_prompt",
            return_value="finish prompt",
        ) as finish_prompt_mock, patch.object(
            self.worker,
            "_build_run_gate_prompt",
            side_effect=AssertionError("gate prompt should not be used in finish_task mode"),
        ):
            envelope = self.worker.run(_finish_task_context(workspace_dir))

        self.assertEqual(envelope["status"], "PASS")
        finish_prompt_mock.assert_called_once()
        self.mock_client.send_prompt.assert_called_once_with(
            "finish prompt",
            timeout_sec=120,
            thread_id=None,
            cwd=workspace_dir,
        )

    def test_finish_task_prompt_includes_title_description_and_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as workspace_dir:
            prompt = self.worker._build_finish_task_prompt(_finish_task_context(workspace_dir))
            self.assertIn("Task: Implement user login", prompt)
            self.assertIn("Add a login endpoint that returns a JWT token.", prompt)
            self.assertIn(f"Workspace: {workspace_dir}", prompt)

    def test_finish_task_plain_text_returns_pass(self) -> None:
        self.mock_client.send_prompt.return_value = {
            "stdout": "Implemented the login flow and updated tests.",
            "thread_id": "finish_thread",
        }
        with tempfile.TemporaryDirectory() as workspace_dir:
            envelope = self.worker.run(_finish_task_context(workspace_dir))

        self.assertEqual(envelope["status"], "PASS")
        self.assertEqual(envelope.get("execution_thread_id"), "finish_thread")
        self.assertTrue(envelope["artifacts"][0]["ref"].startswith("codex://finish/rw_"))
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(
                item.get("codex_output_preview", "").startswith("Implemented the login flow")
                for item in facts
                if isinstance(item, dict)
            )
        )

    def test_finish_task_json_output_still_parsed(self) -> None:
        payload = _valid_envelope_payload()
        payload["artifacts"][0]["ref"] = "stub://finish/json"
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "finish_json",
        }
        with tempfile.TemporaryDirectory() as workspace_dir:
            envelope = self.worker.run(_finish_task_context(workspace_dir))

        self.assertEqual(envelope["status"], "PASS")
        self.assertEqual(envelope["artifacts"][0]["ref"], "stub://finish/json")
        self.assertEqual(envelope.get("execution_thread_id"), "finish_json")

    def test_finish_task_invalid_workspace_blocks_before_client_call(self) -> None:
        envelope = self.worker.run(_finish_task_context("/definitely/missing/workspace"))

        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(
                item.get("worker_error_code") == "invalid_workspace_root"
                for item in facts
                if isinstance(item, dict)
            )
        )
        self.mock_client.send_prompt.assert_not_called()

    def test_gate_mode_still_uses_gate_prompt(self) -> None:
        payload = _valid_envelope_payload()
        self.mock_client.send_prompt.return_value = {
            "stdout": json.dumps(payload),
            "thread_id": "t5",
        }
        with patch.object(
            self.worker,
            "_build_run_gate_prompt",
            return_value="gate prompt",
        ) as gate_prompt_mock, patch.object(
            self.worker,
            "_build_finish_task_prompt",
            side_effect=AssertionError("finish prompt should not be used in gate mode"),
        ):
            envelope = self.worker.run(_task_context())

        self.assertEqual(envelope["status"], "PASS")
        gate_prompt_mock.assert_called_once()
        self.mock_client.send_prompt.assert_called_once_with(
            "gate prompt",
            timeout_sec=120,
            thread_id=None,
            cwd=None,
        )


class WorkerAdapterWithClientTests(unittest.TestCase):
    def _mock_client(self) -> MagicMock:
        client = MagicMock()
        client.is_alive.return_value = True
        return client

    def test_creates_codex_app_worker_when_client_present(self) -> None:
        client = self._mock_client()
        adapter = WorkerAdapter(codex_client=client)
        self.assertIsInstance(adapter.codex_worker, CodexAppWorker)

    def test_worker_override_is_preferred(self) -> None:
        override = MagicMock()
        adapter = WorkerAdapter(codex_client=self._mock_client(), worker_override=override)
        self.assertIs(adapter._worker(), override)

    def test_run_split_via_client_success_path(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {
            "stdout": '{"result": "ok"}',
            "thread_id": "t1",
        }
        adapter = WorkerAdapter(codex_client=mock_client)
        result = adapter._run_split_codex_call("some prompt", stage="split_generation")
        self.assertTrue(result["ok"])
        self.assertEqual(result["returncode"], 0)
        mock_client.send_prompt.assert_called_once()

    def test_run_split_via_client_timeout_returns_fallback_timeout(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.side_effect = CodexTransportTimeout("timed out")
        adapter = WorkerAdapter(codex_client=mock_client)
        result = adapter._run_split_codex_call("prompt", stage="split_generation")
        self.assertFalse(result["ok"])
        self.assertEqual(result["split_source"], "fallback_timeout")
        mock_client.restart.assert_called_once()

    def test_run_split_via_client_error_returns_fallback_error(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.side_effect = CodexTransportError("rpc fail", "rpc_error")
        adapter = WorkerAdapter(codex_client=mock_client)
        result = adapter._run_split_codex_call("prompt", stage="drift_evaluation")
        self.assertFalse(result["ok"])
        self.assertEqual(result["split_source"], "fallback_error")
        mock_client.restart.assert_called_once()

    def test_run_split_via_client_forwards_thread_id(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {"stdout": "{}", "thread_id": "t42"}
        adapter = WorkerAdapter(codex_client=mock_client)
        adapter._run_split_codex_call("some prompt", stage="split_generation", thread_id="t42")
        _, kwargs = mock_client.send_prompt.call_args
        self.assertEqual(kwargs.get("thread_id"), "t42")

    def test_run_split_via_client_returns_thread_id(self) -> None:
        mock_client = MagicMock()
        mock_client.send_prompt.return_value = {"stdout": "{}", "thread_id": "t99"}
        adapter = WorkerAdapter(codex_client=mock_client)
        result = adapter._run_split_codex_call("prompt", stage="split_generation")
        self.assertTrue(result["ok"])
        self.assertEqual(result.get("thread_id"), "t99")

    def test_missing_client_raises_for_real_worker(self) -> None:
        adapter = WorkerAdapter()
        with self.assertRaises(RuntimeError):
            adapter._worker()

    def test_split_worker_status_describes_split_stack(self) -> None:
        mock_client = MagicMock()
        mock_client.status.return_value = {
            "client_class": "CodexAppClient",
            "transport_class": "StdioTransport",
            "client_started": True,
            "client_alive": True,
        }
        mock_client.probe.return_value = {
            "ok": True,
            "thread_id": "thread_probe",
            "stdout_preview": "OK",
        }
        adapter = WorkerAdapter(codex_client=mock_client)

        status = adapter.split_worker_status(probe=True)

        self.assertEqual(status["worker_class"], "WorkerAdapter")
        self.assertEqual(status["planner_class"], "RealSplitPlanner")
        self.assertEqual(status["client_class"], "CodexAppClient")
        self.assertEqual(status["transport_class"], "StdioTransport")
        self.assertTrue(status["client_alive"])
        self.assertTrue(status["probe_ok"])
        self.assertEqual(status["probe_thread_id"], "thread_probe")
        mock_client.probe.assert_called_once()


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
        client.stop()
        transport.stop.assert_called_once()

    def test_stop_before_start_is_safe(self) -> None:
        transport = MagicMock()
        client = CodexAppClient(transport)
        client.stop()
        transport.stop.assert_not_called()

    def test_restart_cycles_transport(self) -> None:
        transport = MagicMock()
        transport.is_alive.return_value = True
        client = CodexAppClient(transport)
        client.start()

        client.restart()

        self.assertEqual(transport.start.call_count, 2)
        transport.stop.assert_called_once()

    def test_probe_uses_send_prompt_and_returns_preview(self) -> None:
        transport = MagicMock()
        transport.is_alive.return_value = True
        transport.send_prompt.return_value = {
            "stdout": "OK from fake server",
            "thread_id": "probe_thread",
        }
        client = CodexAppClient(transport)

        result = client.probe(timeout_sec=7, cwd="C:/tmp/project")

        self.assertTrue(result["ok"])
        self.assertEqual(result["thread_id"], "probe_thread")
        self.assertEqual(result["stdout_preview"], "OK from fake server")
        transport.start.assert_called_once()
        transport.send_prompt.assert_called_once_with(
            "Reply with the exact text OK.",
            thread_id=None,
            timeout_sec=7,
            cwd="C:/tmp/project",
        )


class StdioTransportInitTests(unittest.TestCase):
    def test_missing_binary_raises_not_found(self) -> None:
        transport = StdioTransport(codex_cmd="definitely_nonexistent_binary_xyz_abc")
        with self.assertRaises(CodexTransportNotFound):
            transport.start()

    def test_python_script_command_uses_sys_executable(self) -> None:
        transport = StdioTransport(codex_cmd="C:/tmp/fake_codex.py")
        args = transport._command_args()
        self.assertEqual(args[0], __import__("sys").executable)
        self.assertEqual(args[1:], ["C:/tmp/fake_codex.py", "app-server"])

    def test_send_prompt_forwards_cwd_to_thread_start_and_turn_start(self) -> None:
        transport = StdioTransport(codex_cmd="codex")
        process = MagicMock()
        process.poll.return_value = None
        transport._process = process
        recorded_calls: list[tuple[str, dict[str, object]]] = []

        def fake_rpc(method: str, params: dict[str, object], timeout: int = 30) -> dict[str, object]:
            recorded_calls.append((method, params))
            if method == "initialize":
                return {}
            if method == "thread/start":
                return {"thread": {"id": "thread_1"}}
            if method == "turn/start":
                return {"turn": {"id": "turn_1"}}
            raise AssertionError(f"unexpected method: {method}")

        with patch.object(transport, "_rpc", side_effect=fake_rpc), patch.object(
            transport,
            "_wait_for_turn_output",
            return_value="ok",
        ):
            response = transport.send_prompt("hello", cwd="C:/tmp/project")

        self.assertEqual(response["stdout"], "ok")
        self.assertEqual(response["thread_id"], "thread_1")
        self.assertEqual(recorded_calls[1][0], "thread/start")
        self.assertEqual(recorded_calls[1][1].get("cwd"), "C:/tmp/project")
        self.assertEqual(recorded_calls[2][0], "turn/start")
        self.assertEqual(recorded_calls[2][1].get("cwd"), "C:/tmp/project")

    def test_send_prompt_forwards_cwd_to_thread_resume_and_turn_start(self) -> None:
        transport = StdioTransport(codex_cmd="codex")
        process = MagicMock()
        process.poll.return_value = None
        transport._process = process
        recorded_calls: list[tuple[str, dict[str, object]]] = []

        def fake_rpc(method: str, params: dict[str, object], timeout: int = 30) -> dict[str, object]:
            recorded_calls.append((method, params))
            if method == "initialize":
                return {}
            if method == "thread/resume":
                return {"thread": {"id": "thread_existing"}}
            if method == "turn/start":
                return {"turn": {"id": "turn_1"}}
            raise AssertionError(f"unexpected method: {method}")

        with patch.object(transport, "_rpc", side_effect=fake_rpc), patch.object(
            transport,
            "_wait_for_turn_output",
            return_value="ok",
        ):
            response = transport.send_prompt(
                "hello",
                thread_id="thread_existing",
                cwd="C:/tmp/project",
            )

        self.assertEqual(response["stdout"], "ok")
        self.assertEqual(response["thread_id"], "thread_existing")
        self.assertEqual(recorded_calls[1][0], "thread/resume")
        self.assertEqual(recorded_calls[1][1].get("cwd"), "C:/tmp/project")
        self.assertEqual(recorded_calls[2][0], "turn/start")
        self.assertEqual(recorded_calls[2][1].get("cwd"), "C:/tmp/project")


if __name__ == "__main__":
    unittest.main()
