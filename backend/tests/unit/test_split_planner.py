from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch

from backend.split_planner import RealSplitPlanner


class RealSplitPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = RealSplitPlanner(codex_cmd="codex", timeout_sec=10)
        self.task_context = {
            "root_prompt": "Build checkout",
            "current_node_prompt": "Build e-commerce checkout flow",
            "tree_depth": 0,
            "existing_children_count": 0,
            "prior_node_summaries_compact": [],
            "prior_phase_summaries": [
                {
                    "node_id": "NODE_PHASE_A",
                    "epic_id": "WS-01",
                    "phase": "A",
                    "goal_achieved": "Established fake flow",
                    "surfaces_proved": ["entry", "state"],
                }
            ],
        }

    @patch("backend.split_planner.subprocess.run")
    def test_ws_valid_json_returns_real_source(self, run_mock) -> None:
        payload = {
            "simplified_scope": "Drop non-critical hardening.",
            "epics": [{"epic_id": "WS-01", "title": "Checkout", "prompt": "Checkout journey"}],
            "phases_per_epic": {
                "WS-01": {
                    "A": {"prompt": "Fake flow", "definition_of_done": "stub pass"},
                    "B": {"prompt": "Real flow", "definition_of_done": "real wiring"},
                    "C": {"prompt": "Harden flow", "definition_of_done": "error paths"},
                }
            },
            "what_this_proves": "End-to-end flow works.",
            "explicitly_not_in_skeleton": ["perf tuning"],
        }
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        result = self.planner.plan("walking_skeleton", self.task_context)
        self.assertTrue(result["ok"])
        self.assertEqual(result["split_source"], "real")
        self.assertIn("split_result", result)

    @patch("backend.split_planner.subprocess.run")
    def test_timeout_maps_to_fallback_timeout(self, run_mock) -> None:
        run_mock.side_effect = subprocess.TimeoutExpired(cmd="codex", timeout=10)
        result = self.planner.plan("slice", self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["split_source"], "fallback_timeout")

    @patch("backend.split_planner.subprocess.run")
    def test_parse_error_maps_to_fallback_parse(self, run_mock) -> None:
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout="not-json",
            stderr="",
        )
        result = self.planner.plan("slice", self.task_context)
        self.assertFalse(result["ok"])
        self.assertEqual(result["split_source"], "fallback_parse")

    @patch("backend.split_planner.subprocess.run")
    def test_ws_prompt_includes_prior_phase_summaries(self, run_mock) -> None:
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(
                {
                    "simplified_scope": "scope",
                    "epics": [{"epic_id": "WS-01", "title": "Checkout", "prompt": "Checkout journey"}],
                    "phases_per_epic": {
                        "WS-01": {
                            "A": {"prompt": "Fake flow", "definition_of_done": "stub pass"},
                            "B": {"prompt": "Real flow", "definition_of_done": "real wiring"},
                            "C": {"prompt": "Harden flow", "definition_of_done": "error paths"},
                        }
                    },
                    "what_this_proves": "proof",
                    "explicitly_not_in_skeleton": [],
                }
            ),
            stderr="",
        )
        self.planner.plan("walking_skeleton", self.task_context)
        called_args = run_mock.call_args.args[0]
        prompt = called_args[2]
        self.assertIn('"prior_phase_summaries"', prompt)
        self.assertIn('"epic_id": "WS-01"', prompt)
        self.assertIn('"node_id": "NODE_PHASE_A"', prompt)


if __name__ == "__main__":
    unittest.main()
