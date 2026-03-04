from __future__ import annotations

import json
import subprocess
import unittest
from unittest.mock import patch

from backend.node_title_planner import NodeTitlePlanner


class NodeTitlePlannerTests(unittest.TestCase):
    def test_deterministic_fallback_phase_labels(self) -> None:
        planner = NodeTitlePlanner(source="deterministic")
        titles = planner.generate_titles(
            [
                {"node_key": "n1", "node_prompt": "anything", "node_type": "phase", "phase_key": "A"},
                {"node_key": "n2", "node_prompt": "anything", "node_type": "phase", "phase_key": "B"},
                {"node_key": "n3", "node_prompt": "anything", "node_type": "phase", "phase_key": "C"},
                {"node_key": "n4", "node_prompt": "anything", "node_type": "phase", "phase_key": "D"},
                {"node_key": "n5", "node_prompt": "anything", "node_type": "phase", "phase_key": "E"},
                {"node_key": "n6", "node_prompt": "anything", "node_type": "phase", "phase_key": "Z"},
            ]
        )
        self.assertEqual(titles["n1"], "Fake/Walk")
        self.assertEqual(titles["n2"], "Real/Connect")
        self.assertEqual(titles["n3"], "Harden")
        self.assertEqual(titles["n4"], "Refinement")
        self.assertEqual(titles["n5"], "Polish")
        self.assertEqual(titles["n6"], "Phase Z")

    @patch("backend.node_title_planner.subprocess.run")
    def test_real_mode_uses_payload_and_sanitizes(self, run_mock) -> None:
        planner = NodeTitlePlanner(source="real", timeout_sec=5)
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(
                {
                    "titles": {
                        "n1": "Build Authentication Flow Quickly",
                    }
                }
            ),
            stderr="",
        )
        titles = planner.generate_titles(
            [{"node_key": "n1", "node_prompt": "Build authentication flow", "node_type": "task"}]
        )
        self.assertEqual(titles["n1"], "Build Authentication Flow Quickly")

    @patch("backend.node_title_planner.subprocess.run")
    def test_real_mode_falls_back_when_exec_fails(self, run_mock) -> None:
        planner = NodeTitlePlanner(source="real", timeout_sec=5)
        run_mock.side_effect = FileNotFoundError("codex not found")
        titles = planner.generate_titles(
            [{"node_key": "n1", "node_prompt": "Build authentication flow with jwt", "node_type": "task"}]
        )
        self.assertEqual(titles["n1"], "Build authentication flow with")


if __name__ == "__main__":
    unittest.main()
