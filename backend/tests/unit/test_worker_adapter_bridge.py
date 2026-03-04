from __future__ import annotations

import subprocess
import unittest
from unittest.mock import patch

from backend.worker_adapter import WorkerAdapter


class RunOnlyWorker:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task_context: dict) -> dict:
        self.calls += 1
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {"type": "summary", "ref": "stub://run-only", "version": "v1", "quality": "stub"}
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


class RunGateWorker:
    def __init__(self) -> None:
        self.run_gate_calls = 0
        self.run_calls = 0

    def run_gate(self, task_context: dict) -> dict:
        self.run_gate_calls += 1
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {"type": "summary", "ref": "stub://run-gate", "version": "v1", "quality": "stub"}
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

    def run(self, task_context: dict) -> dict:
        self.run_calls += 1
        return {}


class PlanningWorker:
    def plan_gates(self, task_context: dict) -> dict:
        return {
            "gate_plan": [
                {"gate_id": "GATE_09", "title": "custom plan", "status": "planned"},
            ],
            "planning_source": "real",
            "planning_warnings": [],
        }

    def run(self, task_context: dict) -> dict:
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {"type": "summary", "ref": "stub://planning", "version": "v1", "quality": "stub"}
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


class PlannerSuccess:
    def plan(self, task_context: dict) -> dict:
        return {
            "ok": True,
            "planning_source": "real",
            "planning_warnings": [],
            "gate_plan": [{"gate_id": "custom_gate", "title": "real title", "status": "queued"}],
        }


class PlannerFailure:
    def plan(self, task_context: dict) -> dict:
        return {
            "ok": False,
            "planning_source": "fallback_parse_error",
            "planning_warnings": ["real_planner_parse_error"],
        }


class SplitPlannerOverride:
    def __init__(
        self,
        generation_payloads: list[dict[str, object] | None],
        judge_payloads: list[dict[str, object] | None],
        *,
        judge_schema_valid: bool = True,
    ) -> None:
        self._generation_payloads = list(generation_payloads)
        self._judge_payloads = list(judge_payloads)
        self.judge_schema_valid = judge_schema_valid

    def build_generation_prompt(
        self,
        mode: str,
        task_context: dict[str, object],
        strictness: str = "standard",
        retry_feedback: dict[str, object] | None = None,
    ) -> str:
        return f"GEN::{mode}::{strictness}"

    def build_drift_evaluation_prompt(
        self,
        mode: str,
        task_context: dict[str, object],
        split_payload: dict[str, object],
    ) -> str:
        return f"JUDGE::{mode}"

    def parse_generation_response(self, mode: str, raw_text: str) -> dict[str, object] | None:
        if not self._generation_payloads:
            return None
        return self._generation_payloads.pop(0)

    def parse_drift_evaluation_response(self, raw_text: str) -> dict[str, object] | None:
        if not self._judge_payloads:
            return None
        return self._judge_payloads.pop(0)

    def validate_drift_evaluation_schema(self, payload: dict[str, object]) -> bool:
        return self.judge_schema_valid and isinstance(payload.get("is_drift"), bool)


def _ws_generation_payload(epic_count: int = 2, phase_count: int = 3) -> dict[str, object]:
    phase_template = [
        {"prompt": "Phase A", "definition_of_done": "A dod"},
        {"prompt": "Phase B", "definition_of_done": "B dod"},
        {"prompt": "Phase C", "definition_of_done": "C dod"},
        {"prompt": "Phase D", "definition_of_done": "D dod"},
        {"prompt": "Phase E", "definition_of_done": "E dod"},
    ]
    epics = []
    for idx in range(1, epic_count + 1):
        epics.append(
            {
                "epic_id": f"WS-{idx:02d}",
                "title": f"Epic {idx}",
                "prompt": f"Epic prompt {idx}",
                "phases": phase_template[:phase_count],
            }
        )
    return {
        "simplified_scope": "scope",
        "epics": epics,
        "what_this_proves": "proof",
        "explicitly_not_in_skeleton": [],
    }


def _slice_generation_payload(subtask_count: int = 2) -> dict[str, object]:
    subtasks = []
    for idx in range(1, subtask_count + 1):
        subtasks.append(
            {
                "order": idx,
                "prompt": f"Subtask {idx}",
                "risk_reason": "risk",
                "what_unblocks": "next",
            }
        )
    return {"subtasks": subtasks, "what_this_slice_enables": "enable"}


class WorkerAdapterBridgeTests(unittest.TestCase):
    def _ok_cli(self) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout="{}",
            stderr="",
        )

    def test_run_gate_falls_back_to_legacy_run(self) -> None:
        worker = RunOnlyWorker()
        adapter = WorkerAdapter(mode="deterministic_stub", worker_override=worker)
        envelope = adapter.run_gate({"node_id": "NODE_1", "gate_id": "GATE_01"})
        self.assertEqual(envelope["status"], "PASS")
        self.assertEqual(worker.calls, 1)

    def test_plan_gates_falls_back_for_legacy_worker(self) -> None:
        worker = RunOnlyWorker()
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            plan_source="real",
            worker_override=worker,
        )
        result = adapter.plan_gates(
            {
                "node_goal_parse": {"what": "Implement bridge"},
                "node_id": "NODE_1",
                "mode": "plan_gates",
            }
        )
        self.assertEqual(result["planning_source"], "legacy_fallback")
        self.assertTrue(result["gate_plan"])
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertEqual(result["gate_plan"][0]["status"], "planned")

    def test_run_gate_prefers_run_gate_when_present(self) -> None:
        worker = RunGateWorker()
        adapter = WorkerAdapter(mode="deterministic_stub", worker_override=worker)
        envelope = adapter.run_gate({"node_id": "NODE_1", "gate_id": "GATE_01"})
        self.assertEqual(envelope["status"], "PASS")
        self.assertEqual(worker.run_gate_calls, 1)
        self.assertEqual(worker.run_calls, 0)

    def test_plan_gates_prefers_worker_method_when_present(self) -> None:
        worker = PlanningWorker()
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            plan_source="real",
            worker_override=worker,
        )
        result = adapter.plan_gates({"node_id": "NODE_1", "mode": "plan_gates"})
        self.assertEqual(result["planning_source"], "real")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")

    def test_plan_source_real_is_overridden_in_stub_mode(self) -> None:
        worker = PlanningWorker()
        adapter = WorkerAdapter(
            mode="deterministic_stub",
            plan_source="real",
            worker_override=worker,
        )
        result = adapter.plan_gates({"node_id": "NODE_1", "mode": "plan_gates"})
        self.assertEqual(result["planning_source"], "deterministic_config")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertIn("plan_source_real_overridden_by_stub_mode", result["planning_warnings"])

    def test_plan_source_deterministic_wins_over_override_capability(self) -> None:
        worker = PlanningWorker()
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            plan_source="deterministic",
            worker_override=worker,
        )
        result = adapter.plan_gates({"node_id": "NODE_1", "mode": "plan_gates"})
        self.assertEqual(result["planning_source"], "deterministic_config")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")

    def test_real_planner_success_is_normalized_to_canonical_gate(self) -> None:
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            plan_source="real",
            planner_override=PlannerSuccess(),
        )
        result = adapter.plan_gates({"node_id": "NODE_1", "mode": "plan_gates"})
        self.assertEqual(result["planning_source"], "real")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertEqual(result["gate_plan"][0]["status"], "planned")
        self.assertIn("real_plan_gate_id_normalized", result["planning_warnings"])
        self.assertIn("real_plan_status_normalized", result["planning_warnings"])

    def test_real_planner_failure_falls_back_with_reason_source(self) -> None:
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            plan_source="real",
            planner_override=PlannerFailure(),
        )
        result = adapter.plan_gates({"node_id": "NODE_1", "mode": "plan_gates"})
        self.assertEqual(result["planning_source"], "fallback_parse_error")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertIn("real_planner_parse_error", result["planning_warnings"])

    @patch("backend.worker_adapter.subprocess.run")
    def test_split_drift_then_pass_on_attempt_2(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_ws_generation_payload(), _ws_generation_payload()],
            judge_payloads=[
                {
                    "is_drift": True,
                    "failed_criteria": ["epic_scope_separation"],
                    "reasons": ["epics overlap on payment adapter"],
                    "offending_items": ["Epic 1", "Epic 2"],
                },
                {
                    "is_drift": False,
                    "failed_criteria": [],
                    "reasons": [],
                    "offending_items": [],
                },
            ],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "walking_skeleton", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "real")
        self.assertIn("drift_diagnostics", result)
        self.assertEqual(result["drift_diagnostics"]["drift_retry_count"], 1)
        warning_codes = [item.get("code") for item in result["split_warnings"] if isinstance(item, dict)]
        self.assertIn("drift_detected_retry_1", warning_codes)

    @patch("backend.worker_adapter.subprocess.run")
    def test_split_drift_exhausted_falls_back(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_ws_generation_payload(), _ws_generation_payload(), _ws_generation_payload()],
            judge_payloads=[
                {"is_drift": True, "failed_criteria": ["scope_containment"], "reasons": ["r1"], "offending_items": ["i1"]},
                {"is_drift": True, "failed_criteria": ["scope_containment"], "reasons": ["r2"], "offending_items": ["i2"]},
                {"is_drift": True, "failed_criteria": ["scope_containment"], "reasons": ["r3"], "offending_items": ["i3"]},
            ],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "walking_skeleton", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_drift_exhausted")
        self.assertEqual(len(result["split_result"]["epics"]), 2)
        warning_codes = [item.get("code") for item in result["split_warnings"] if isinstance(item, dict)]
        self.assertIn("fallback_drift_exhausted", warning_codes)

    @patch("backend.worker_adapter.subprocess.run")
    def test_generator_parse_fail_maps_to_fallback_parse_with_stage_generator(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(generation_payloads=[None], judge_payloads=[])
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "slice", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_parse")
        self.assertEqual(result["drift_diagnostics"]["failure_stage"], "generator")

    @patch("backend.worker_adapter.subprocess.run")
    def test_judge_parse_fail_maps_to_fallback_parse_with_stage_judge(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_slice_generation_payload(2)],
            judge_payloads=[None],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "slice", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_parse")
        self.assertEqual(result["drift_diagnostics"]["failure_stage"], "judge")

    @patch("backend.worker_adapter.subprocess.run")
    def test_ws_generation_4_epics_falls_back_schema(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_ws_generation_payload(epic_count=4, phase_count=2)],
            judge_payloads=[],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "walking_skeleton", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_schema")

    @patch("backend.worker_adapter.subprocess.run")
    def test_ws_generation_1_phase_falls_back_schema(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_ws_generation_payload(epic_count=1, phase_count=1)],
            judge_payloads=[],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "walking_skeleton", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_schema")

    @patch("backend.worker_adapter.subprocess.run")
    def test_slice_generation_11_subtasks_falls_back_schema(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_slice_generation_payload(subtask_count=11)],
            judge_payloads=[],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "slice", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_schema")

    @patch("backend.worker_adapter.subprocess.run")
    def test_ws_phase_list_is_mapped_to_a_to_e(self, run_mock) -> None:
        run_mock.return_value = self._ok_cli()
        split_planner = SplitPlannerOverride(
            generation_payloads=[_ws_generation_payload(epic_count=1, phase_count=5)],
            judge_payloads=[
                {"is_drift": False, "failed_criteria": [], "reasons": [], "offending_items": []}
            ],
        )
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "walking_skeleton", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "real")
        phase_keys = set(result["split_result"]["phases_per_epic"]["WS-01"].keys())
        self.assertEqual(phase_keys, {"A", "B", "C", "D", "E"})

    @patch("backend.worker_adapter.subprocess.run")
    def test_split_timeout_falls_back_to_deterministic(self, run_mock) -> None:
        run_mock.side_effect = subprocess.TimeoutExpired(cmd="codex", timeout=60)
        split_planner = SplitPlannerOverride(generation_payloads=[], judge_payloads=[])
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=split_planner,
        )
        result = adapter.split_node({"split_mode": "slice", "current_node_prompt": "Build checkout"})
        self.assertEqual(result["split_source"], "fallback_timeout")
        self.assertEqual(len(result["split_result"]["subtasks"]), 2)

    def test_deterministic_slice_generates_exactly_two_subtasks(self) -> None:
        adapter = WorkerAdapter(
            mode="deterministic_stub",
            split_source="deterministic",
        )
        result = adapter.split_node(
            {
                "split_mode": "slice",
                "current_node_prompt": "Implement auth flow with UI and API",
            }
        )
        self.assertEqual(result["split_source"], "deterministic_config")
        self.assertEqual(len(result["split_result"]["subtasks"]), 2)
        self.assertEqual(result["split_result"]["subtasks"][0]["order"], 1)
        self.assertEqual(result["split_result"]["subtasks"][1]["order"], 2)


if __name__ == "__main__":
    unittest.main()
