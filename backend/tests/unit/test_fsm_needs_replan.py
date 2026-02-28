from __future__ import annotations

import unittest

from backend.fsm import assert_node_transition


class FsmNeedsReplanTests(unittest.TestCase):
    def test_transitions_into_needs_replan_allowed(self) -> None:
        for status in ["draft", "planned", "running", "blocked"]:
            assert_node_transition(status, "needs_replan")

    def test_needs_replan_transitions_out(self) -> None:
        assert_node_transition("needs_replan", "planned")
        assert_node_transition("needs_replan", "closed")

    def test_closed_to_needs_replan_disallowed(self) -> None:
        with self.assertRaises(ValueError):
            assert_node_transition("closed", "needs_replan")


if __name__ == "__main__":
    unittest.main()
