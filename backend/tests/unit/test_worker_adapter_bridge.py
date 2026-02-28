from __future__ import annotations

import unittest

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


class SplitPlannerSuccess:
    def plan(self, mode: str, task_context: dict) -> dict:
        if mode == "walking_skeleton":
            return {
                "ok": True,
                "split_source": "real",
                "split_result": {
                    "simplified_scope": "scope",
                    "epics": [{"epic_id": "WS-01", "title": "Epic", "prompt": "Epic prompt"}],
                    "phases_per_epic": {
                        "WS-01": {
                            "A": {"prompt": "A prompt", "definition_of_done": "A dod"},
                            "B": {"prompt": "B prompt", "definition_of_done": "B dod"},
                            "C": {"prompt": "C prompt", "definition_of_done": "C dod"},
                        }
                    },
                    "what_this_proves": "proof",
                    "explicitly_not_in_skeleton": [],
                },
                "split_warnings": [],
            }
        return {
            "ok": True,
            "split_source": "real",
            "split_result": {
                "subtasks": [
                    {
                        "order": 1,
                        "prompt": "Subtask 1",
                        "risk_reason": "risk",
                        "what_unblocks": "next",
                    }
                ],
                "what_this_slice_enables": "enable",
            },
            "split_warnings": [],
        }


class SplitPlannerTimeout:
    def plan(self, mode: str, task_context: dict) -> dict:
        return {
            "ok": False,
            "split_source": "fallback_timeout",
            "split_warnings": [
                {
                    "code": "fallback_timeout",
                    "message": "timed out",
                    "recoverable": True,
                    "action_hint": "retry_real_split",
                }
            ],
        }


class SplitPlannerWithValidHardening:
    def plan(self, mode: str, task_context: dict) -> dict:
        return {
            "ok": True,
            "split_source": "real",
            "split_result": {
                "simplified_scope": "scope",
                "epics": [{"epic_id": "WS-01", "title": "Epic", "prompt": "Epic prompt"}],
                "phases_per_epic": {
                    "WS-01": {
                        "A": {"prompt": "A prompt", "definition_of_done": "A dod"},
                        "B": {"prompt": "B prompt", "definition_of_done": "B dod"},
                        "C": {
                            "prompt": "C prompt",
                            "definition_of_done": "C dod",
                            "hardening": ["retry/backoff"],
                        },
                    }
                },
                "what_this_proves": "proof",
                "explicitly_not_in_skeleton": [],
            },
            "split_warnings": [],
        }


class SplitPlannerWithInvalidHardening:
    def plan(self, mode: str, task_context: dict) -> dict:
        return {
            "ok": True,
            "split_source": "real",
            "split_result": {
                "simplified_scope": "scope",
                "epics": [{"epic_id": "WS-01", "title": "Epic", "prompt": "Epic prompt"}],
                "phases_per_epic": {
                    "WS-01": {
                        "A": {"prompt": "A prompt", "definition_of_done": "A dod"},
                        "B": {"prompt": "B prompt", "definition_of_done": "B dod"},
                        "C": {
                            "prompt": "C prompt",
                            "definition_of_done": "C dod",
                            "hardening": ["invalid_hardening_item"],
                        },
                    }
                },
                "what_this_proves": "proof",
                "explicitly_not_in_skeleton": [],
            },
            "split_warnings": [],
        }


class WorkerAdapterBridgeTests(unittest.TestCase):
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

    def test_split_uses_real_planner_when_enabled(self) -> None:
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=SplitPlannerSuccess(),
        )
        result = adapter.split_node(
            {
                "split_mode": "walking_skeleton",
                "current_node_prompt": "Build checkout",
            }
        )
        self.assertEqual(result["split_source"], "real")
        self.assertTrue(result["split_result"]["epics"])

    def test_split_falls_back_to_deterministic_on_timeout(self) -> None:
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=SplitPlannerTimeout(),
        )
        result = adapter.split_node(
            {
                "split_mode": "slice",
                "current_node_prompt": "Build checkout",
            }
        )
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

    def test_split_accepts_phase_c_hardening_subset(self) -> None:
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=SplitPlannerWithValidHardening(),
        )
        result = adapter.split_node(
            {
                "split_mode": "walking_skeleton",
                "current_node_prompt": "Build checkout",
            }
        )
        self.assertEqual(result["split_source"], "real")
        phases = result["split_result"]["phases_per_epic"]["WS-01"]
        self.assertEqual(phases["C"]["hardening"], ["retry/backoff"])

    def test_split_rejects_invalid_phase_c_hardening_item(self) -> None:
        adapter = WorkerAdapter(
            mode="real_codex_cli",
            split_source="real",
            split_planner_override=SplitPlannerWithInvalidHardening(),
        )
        result = adapter.split_node(
            {
                "split_mode": "walking_skeleton",
                "current_node_prompt": "Build checkout",
            }
        )
        self.assertEqual(result["split_source"], "fallback_schema")


if __name__ == "__main__":
    unittest.main()
