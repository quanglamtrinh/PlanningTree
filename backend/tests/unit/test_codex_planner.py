from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch

from backend.codex_planner import RealCodexPlanner


class RealCodexPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = RealCodexPlanner(codex_cmd="codex", timeout_sec=10)
        self.task_context = {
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

    @patch("backend.codex_planner.subprocess.run")
    def test_valid_json_returns_real_plan(self, run_mock) -> None:
        payload = {
            "gate_plan": [{"gate_id": "GATE_01", "title": "Custom", "status": "planned"}],
            "planning_warnings": [],
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["planning_source"], "real")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertEqual(result["gate_plan"][0]["status"], "planned")

    @patch("backend.codex_planner.subprocess.run")
    def test_parse_failure_maps_to_fallback_parse_error(self, run_mock) -> None:
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout="not-json",
            stderr="",
        )
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_parse_error")

    @patch("backend.codex_planner.subprocess.run")
    def test_timeout_maps_to_fallback_exec_error(self, run_mock) -> None:
        run_mock.side_effect = subprocess.TimeoutExpired(cmd="codex", timeout=10)
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_exec_error")

    @patch("backend.codex_planner.subprocess.run")
    def test_file_not_found_maps_to_fallback_exec_error(self, run_mock) -> None:
        run_mock.side_effect = FileNotFoundError("codex missing")
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_exec_error")

    @patch("backend.codex_planner.subprocess.run")
    def test_nonzero_without_json_maps_to_fallback_exec_error(self, run_mock) -> None:
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=2,
            stdout="",
            stderr="failed",
        )
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_exec_error")

    @patch("backend.codex_planner.subprocess.run")
    def test_schema_invalid_maps_to_fallback_schema_error(self, run_mock) -> None:
        payload = {"wrong_key": []}
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_schema_error")

    @patch("backend.codex_planner.subprocess.run")
    def test_nonzero_with_valid_json_keeps_real_source(self, run_mock) -> None:
        payload = {
            "gate_plan": [{"gate_id": "GATE_01", "title": "Custom", "status": "planned"}],
            "planning_warnings": [],
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=5,
            stdout=json.dumps(payload),
            stderr="partial",
        )
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["planning_source"], "real")
        self.assertIn("real_planner_nonzero_exit_5", result["planning_warnings"])

    @patch("backend.codex_planner.subprocess.run")
    def test_multi_gate_is_truncated(self, run_mock) -> None:
        payload = {
            "gate_plan": [
                {"gate_id": "GATE_A", "title": "Gate A", "status": "planned"},
                {"gate_id": "GATE_B", "title": "Gate B", "status": "planned"},
            ],
            "planning_warnings": [],
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["gate_plan"]), 1)
        self.assertIn("real_plan_truncated_to_one_gate", result["planning_warnings"])

    @patch("backend.codex_planner.subprocess.run")
    def test_custom_gate_id_is_normalized(self, run_mock) -> None:
        payload = {
            "gate_plan": [{"gate_id": "custom_gate", "title": "Custom", "status": "planned"}],
            "planning_warnings": [],
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertIn("real_plan_gate_id_normalized", result["planning_warnings"])


if __name__ == "__main__":
    unittest.main()

