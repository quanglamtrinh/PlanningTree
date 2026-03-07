from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock

from backend.codex_app_client import CodexTransportError
from backend.codex_planner import CodexPlanner


class CodexPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = MagicMock()
        self.planner = CodexPlanner(timeout_sec=10, codex_client=self.client)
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

    def test_valid_json_returns_real_plan(self) -> None:
        payload = {
            "gate_plan": [{"gate_id": "GATE_01", "title": "Custom", "status": "planned"}],
            "planning_warnings": [],
        }
        self.client.send_prompt.return_value = {"stdout": json.dumps(payload), "thread_id": "t1"}
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["planning_source"], "real")
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertEqual(result["gate_plan"][0]["status"], "planned")

    def test_parse_failure_maps_to_fallback_parse_error(self) -> None:
        self.client.send_prompt.return_value = {"stdout": "not-json", "thread_id": "t2"}
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_parse_error")

    def test_transport_error_maps_to_fallback_exec_error(self) -> None:
        self.client.send_prompt.side_effect = CodexTransportError("rpc failed", "rpc_error")
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_exec_error")

    def test_schema_invalid_maps_to_fallback_schema_error(self) -> None:
        self.client.send_prompt.return_value = {"stdout": json.dumps({"wrong_key": []}), "thread_id": "t3"}
        result = self.planner.plan(self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["planning_source"], "fallback_schema_error")

    def test_multi_gate_is_truncated(self) -> None:
        payload = {
            "gate_plan": [
                {"gate_id": "GATE_A", "title": "Gate A", "status": "planned"},
                {"gate_id": "GATE_B", "title": "Gate B", "status": "planned"},
            ],
            "planning_warnings": [],
        }
        self.client.send_prompt.return_value = {"stdout": json.dumps(payload), "thread_id": "t4"}
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(len(result["gate_plan"]), 1)
        self.assertIn("real_plan_truncated_to_one_gate", result["planning_warnings"])

    def test_custom_gate_id_is_normalized(self) -> None:
        payload = {
            "gate_plan": [{"gate_id": "custom_gate", "title": "Custom", "status": "planned"}],
            "planning_warnings": [],
        }
        self.client.send_prompt.return_value = {"stdout": json.dumps(payload), "thread_id": "t5"}
        result = self.planner.plan(self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["gate_plan"][0]["gate_id"], "GATE_01")
        self.assertIn("real_plan_gate_id_normalized", result["planning_warnings"])


if __name__ == "__main__":
    unittest.main()
