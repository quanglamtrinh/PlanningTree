"""Tests for the LangGraph split flow (split_graph.py) and thread_id plumbing."""
from __future__ import annotations

import json
import unittest
from typing import Any
from unittest.mock import MagicMock, call, patch


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _task_context() -> dict[str, Any]:
    return {
        "mode": "split",
        "split_mode": "slice",
        "project_id": "proj_test",
        "node_id": "NODE_A",
        "current_node_prompt": "Build the auth system",
        "root_prompt": "Full app",
        "root_intent": "Full app",
        "tree_depth": 0,
        "existing_children_count": 0,
        "parent_chain_prompts": [],
        "parent_chain_depth": 0,
        "parent_chain_truncated": False,
        "prior_node_summaries_compact": [],
        "prior_phase_summaries": [],
    }


def _valid_slice_payload() -> dict[str, Any]:
    return {
        "subtasks": [
            {
                "order": 1,
                "prompt": "Implement login endpoint",
                "risk_reason": "Core path",
                "what_unblocks": "Next subtask",
            },
            {
                "order": 2,
                "prompt": "Implement token refresh",
                "risk_reason": "Dependency",
                "what_unblocks": "Completion",
            },
        ],
        "what_this_slice_enables": "Auth system",
    }


def _no_drift_evaluation() -> dict[str, Any]:
    return {
        "is_drift": False,
        "failed_criteria": [],
        "reasons": [],
        "offending_items": [],
        "confidence": "high",
    }


def _drift_evaluation() -> dict[str, Any]:
    return {
        "is_drift": True,
        "failed_criteria": ["scope_creep"],
        "reasons": ["Too many subtasks"],
        "offending_items": [],
        "confidence": "medium",
    }


def _make_adapter(
    *,
    split_planner_override: Any = None,
    codex_client: Any = None,
) -> Any:
    """Build a real WorkerAdapter in real split mode with injectable planner."""
    from backend.worker_adapter import WorkerAdapter

    return WorkerAdapter(
        mode="real_codex_cli",
        split_source="real",
        split_planner_override=split_planner_override,
        codex_client=codex_client,
        checkpointer=None,
    )


def _make_planner(
    *,
    gen_stdout: str | None = None,
    drift_stdout: str | None = None,
    parsed_gen: dict | None = None,
    parsed_drift: dict | None = None,
    valid_drift_schema: bool = True,
) -> MagicMock:
    """Return a mock split planner with controllable outputs."""
    planner = MagicMock()
    planner.build_generation_prompt.return_value = "gen prompt"
    planner.build_drift_evaluation_prompt.return_value = "drift prompt"
    planner.parse_generation_response.return_value = parsed_gen
    planner.parse_drift_evaluation_response.return_value = parsed_drift
    planner.validate_drift_evaluation_schema.return_value = valid_drift_schema
    return planner


# ---------------------------------------------------------------------------
# Test: happy path, no drift
# ---------------------------------------------------------------------------


class TestHappyPathNoDrift(unittest.TestCase):
    def test_happy_path_no_drift(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=_no_drift_evaluation(),
            valid_drift_schema=True,
        )
        adapter = _make_adapter(split_planner_override=planner)

        # Stub out the actual subprocess call
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": json.dumps(payload), "returncode": 0},   # generation
                {"ok": True, "stdout": json.dumps(_no_drift_evaluation()), "returncode": 0},  # drift
            ]
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "real")
        self.assertIn("subtasks", result["split_result"])
        self.assertEqual(len(result["split_warnings"]), 0)
        diagnostics = result["drift_diagnostics"]
        self.assertEqual(diagnostics["total_attempts"], 1)
        self.assertEqual(diagnostics["drift_retry_count"], 0)


# ---------------------------------------------------------------------------
# Test: drift on attempt 1, success on attempt 2
# ---------------------------------------------------------------------------


class TestDriftRetryThenSuccess(unittest.TestCase):
    def test_drift_retry_then_success(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=None,  # overridden per-call below
            valid_drift_schema=True,
        )
        # parse_drift_evaluation_response: first call returns drift, second returns no-drift
        planner.parse_drift_evaluation_response.side_effect = [
            _drift_evaluation(),
            _no_drift_evaluation(),
        ]
        # validate schema always True
        planner.validate_drift_evaluation_schema.return_value = True

        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": "gen1", "returncode": 0},  # generation attempt 1
                {"ok": True, "stdout": "drift1", "returncode": 0},  # drift attempt 1
                {"ok": True, "stdout": "gen2", "returncode": 0},  # generation attempt 2
                {"ok": True, "stdout": "drift2", "returncode": 0},  # drift attempt 2
            ]
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "real")
        diagnostics = result["drift_diagnostics"]
        self.assertEqual(diagnostics["total_attempts"], 2)
        self.assertEqual(diagnostics["drift_retry_count"], 1)
        # A drift-detected warning should have been emitted
        codes = [w["code"] for w in result["split_warnings"]]
        self.assertTrue(any("drift_detected" in c for c in codes))


# ---------------------------------------------------------------------------
# Test: all 3 attempts drift → fallback_drift_exhausted
# ---------------------------------------------------------------------------


class TestDriftExhaustedFallback(unittest.TestCase):
    def test_drift_exhausted_fallback(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(parsed_gen=payload)
        planner.parse_drift_evaluation_response.return_value = _drift_evaluation()
        planner.validate_drift_evaluation_schema.return_value = True

        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            return_value={"ok": True, "stdout": "any", "returncode": 0}
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "fallback_drift_exhausted")
        diagnostics = result["drift_diagnostics"]
        self.assertEqual(diagnostics["total_attempts"], 3)
        self.assertEqual(diagnostics["drift_retry_count"], 2)


# ---------------------------------------------------------------------------
# Test: generation call fails → immediate terminal fallback
# ---------------------------------------------------------------------------


class TestGenerationFailureTerminal(unittest.TestCase):
    def test_generation_failure_terminal(self) -> None:
        planner = _make_planner()
        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            return_value={
                "ok": False,
                "split_source": "fallback_timeout",
                "warning": {
                    "code": "fallback_timeout",
                    "message": "timed out",
                    "recoverable": True,
                    "action_hint": "retry_real_split",
                },
            }
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "fallback_timeout")
        self.assertEqual(result["drift_diagnostics"]["failure_stage"], "generator")
        # Should only call generate once — no retries on hard failure
        self.assertEqual(adapter._run_split_codex_call.call_count, 1)


# ---------------------------------------------------------------------------
# Test: parse returns None → fallback_parse
# ---------------------------------------------------------------------------


class TestParseFailureTerminal(unittest.TestCase):
    def test_parse_failure_terminal(self) -> None:
        planner = _make_planner(parsed_gen=None)  # parse fails
        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            return_value={"ok": True, "stdout": "garbage", "returncode": 0}
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "fallback_parse")
        self.assertEqual(result["drift_diagnostics"]["failure_stage"], "generator")


# ---------------------------------------------------------------------------
# Test: schema validation failure → fallback_schema
# ---------------------------------------------------------------------------


class TestSchemaValidationFailure(unittest.TestCase):
    def test_schema_validation_failure(self) -> None:
        # Return a dict that fails _normalize_split_payload / _validate_mode_limits
        # An empty subtasks list will raise ValueError
        bad_payload = {"subtasks": [], "what_this_slice_enables": ""}
        planner = _make_planner(parsed_gen=bad_payload)
        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            return_value={"ok": True, "stdout": json.dumps(bad_payload), "returncode": 0}
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "fallback_schema")
        self.assertEqual(result["drift_diagnostics"]["failure_stage"], "generator")


# ---------------------------------------------------------------------------
# Test: drift eval call fails → terminal fallback
# ---------------------------------------------------------------------------


class TestDriftEvalFailureTerminal(unittest.TestCase):
    def test_drift_eval_failure_terminal(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(parsed_gen=payload)
        adapter = _make_adapter(split_planner_override=planner)
        # First call (generation) succeeds; second call (drift eval) fails
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": json.dumps(payload), "returncode": 0},
                {
                    "ok": False,
                    "split_source": "fallback_error",
                    "warning": {
                        "code": "fallback_error",
                        "message": "drift call failed",
                        "recoverable": True,
                        "action_hint": "retry_real_split",
                    },
                },
            ]
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        # Drift eval failure → fallback_error or fallback_parse depending on path
        self.assertIn(result["split_source"], {"fallback_error", "fallback_parse"})
        self.assertEqual(adapter._run_split_codex_call.call_count, 2)


# ---------------------------------------------------------------------------
# Test: progress callback receives correct stage sequence
# ---------------------------------------------------------------------------


class TestProgressCallbackStages(unittest.TestCase):
    def test_progress_callback_stages(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=_no_drift_evaluation(),
            valid_drift_schema=True,
        )
        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": json.dumps(payload), "returncode": 0},
                {"ok": True, "stdout": json.dumps(_no_drift_evaluation()), "returncode": 0},
            ]
        )

        stages: list[str] = []

        def _cb(stage: str, attempt: int, strictness: str) -> None:
            stages.append(stage)

        tc = _task_context()
        adapter.split_node(tc, progress_callback=_cb)
        self.assertEqual(stages, ["generation", "parse_validate", "drift_evaluation", "completed"])


# ---------------------------------------------------------------------------
# Test: thread_id flows from first response to all subsequent calls
# ---------------------------------------------------------------------------


class TestThreadIdPropagation(unittest.TestCase):
    def test_thread_id_propagation(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=_no_drift_evaluation(),
            valid_drift_schema=True,
        )
        adapter = _make_adapter(split_planner_override=planner)

        call_thread_ids: list[str | None] = []

        def _mock_call(prompt: str, stage: str, thread_id: str | None = None) -> dict:
            call_thread_ids.append(thread_id)
            if stage == "split_generation":
                return {"ok": True, "stdout": json.dumps(payload), "returncode": 0, "thread_id": "thread-xyz"}
            return {"ok": True, "stdout": json.dumps(_no_drift_evaluation()), "returncode": 0, "thread_id": "thread-xyz"}

        adapter._run_split_codex_call = _mock_call

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "real")
        # First call: no thread_id (fresh)
        self.assertIsNone(call_thread_ids[0])
        # Second call (drift eval): should carry thread_id from first response
        self.assertEqual(call_thread_ids[1], "thread-xyz")


# ---------------------------------------------------------------------------
# Test: checkpointer=None works
# ---------------------------------------------------------------------------


class TestCheckpointerNoneWorks(unittest.TestCase):
    def test_checkpointer_none_works(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=_no_drift_evaluation(),
            valid_drift_schema=True,
        )
        adapter = _make_adapter(split_planner_override=planner)
        adapter._checkpointer = None
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": json.dumps(payload), "returncode": 0},
                {"ok": True, "stdout": json.dumps(_no_drift_evaluation()), "returncode": 0},
            ]
        )

        tc = _task_context()
        result = adapter.split_node(tc)
        self.assertEqual(result["split_source"], "real")


# ---------------------------------------------------------------------------
# Test: progress_callback=None safe
# ---------------------------------------------------------------------------


class TestProgressCallbackNoneSafe(unittest.TestCase):
    def test_progress_callback_none_safe(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=_no_drift_evaluation(),
            valid_drift_schema=True,
        )
        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": json.dumps(payload), "returncode": 0},
                {"ok": True, "stdout": json.dumps(_no_drift_evaluation()), "returncode": 0},
            ]
        )

        tc = _task_context()
        # Should not raise even with no callback
        result = adapter.split_node(tc, progress_callback=None)
        self.assertEqual(result["split_source"], "real")


# ---------------------------------------------------------------------------
# Test: exception in callback doesn't abort split
# ---------------------------------------------------------------------------


class TestProgressExceptionNoAbort(unittest.TestCase):
    def test_progress_exception_no_abort(self) -> None:
        payload = _valid_slice_payload()
        planner = _make_planner(
            parsed_gen=payload,
            parsed_drift=_no_drift_evaluation(),
            valid_drift_schema=True,
        )
        adapter = _make_adapter(split_planner_override=planner)
        adapter._run_split_codex_call = MagicMock(
            side_effect=[
                {"ok": True, "stdout": json.dumps(payload), "returncode": 0},
                {"ok": True, "stdout": json.dumps(_no_drift_evaluation()), "returncode": 0},
            ]
        )

        def _bad_cb(stage: str, attempt: int, strictness: str) -> None:
            raise RuntimeError("callback blew up")

        tc = _task_context()
        result = adapter.split_node(tc, progress_callback=_bad_cb)
        self.assertEqual(result["split_source"], "real")


# ---------------------------------------------------------------------------
# Thread-id plumbing in _run_split_via_client (new tests for test_codex_app_worker.py
# logic included here for convenience, but also extended in that file)
# ---------------------------------------------------------------------------


class TestRunSplitViaClientThreadId(unittest.TestCase):
    def _make_codex_adapter(self) -> Any:
        from backend.worker_adapter import WorkerAdapter

        mock_client = MagicMock()
        return WorkerAdapter(mode="codex_app", codex_client=mock_client), mock_client

    def test_run_split_via_client_forwards_thread_id(self) -> None:
        adapter, mock_client = self._make_codex_adapter()
        mock_client.send_prompt.return_value = {"stdout": "{}", "thread_id": "t42"}
        adapter._run_split_codex_call("some prompt", stage="split_generation", thread_id="t42")
        mock_client.send_prompt.assert_called_once()
        _, kwargs = mock_client.send_prompt.call_args
        self.assertEqual(kwargs.get("thread_id"), "t42")

    def test_run_split_via_client_returns_thread_id(self) -> None:
        adapter, mock_client = self._make_codex_adapter()
        mock_client.send_prompt.return_value = {"stdout": "{}", "thread_id": "t99"}
        result = adapter._run_split_codex_call("prompt", stage="split_generation")
        self.assertTrue(result["ok"])
        self.assertEqual(result.get("thread_id"), "t99")


if __name__ == "__main__":
    unittest.main()
