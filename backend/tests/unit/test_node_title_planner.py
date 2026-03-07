from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock

from backend.codex_app_client import CodexTransportError
from backend.node_title_planner import NodeTitlePlanner


class NodeTitlePlannerTests(unittest.TestCase):
    def test_phase_label_fallbacks(self) -> None:
        planner = NodeTitlePlanner()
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

    def test_client_output_is_used_and_sanitized(self) -> None:
        client = MagicMock()
        client.send_prompt.return_value = {
            "stdout": json.dumps({"titles": {"n1": "Build Authentication Flow Quickly"}}),
            "thread_id": "t1",
        }
        planner = NodeTitlePlanner(timeout_sec=5, codex_client=client)
        titles = planner.generate_titles(
            [{"node_key": "n1", "node_prompt": "Build authentication flow", "node_type": "task"}]
        )
        self.assertEqual(titles["n1"], "Build Authentication Flow Quickly")
        client.send_prompt.assert_called_once()

    def test_transport_error_falls_back_to_heuristic(self) -> None:
        client = MagicMock()
        client.send_prompt.side_effect = CodexTransportError("rpc failed", "rpc_error")
        planner = NodeTitlePlanner(timeout_sec=5, codex_client=client)
        titles = planner.generate_titles(
            [{"node_key": "n1", "node_prompt": "Build authentication flow with jwt", "node_type": "task"}]
        )
        self.assertEqual(titles["n1"], "Build authentication flow with")

    def test_missing_client_uses_heuristic(self) -> None:
        planner = NodeTitlePlanner(timeout_sec=5)
        titles = planner.generate_titles(
            [{"node_key": "n1", "node_prompt": "Build authentication flow with jwt", "node_type": "task"}]
        )
        self.assertEqual(titles["n1"], "Build authentication flow with")


if __name__ == "__main__":
    unittest.main()
