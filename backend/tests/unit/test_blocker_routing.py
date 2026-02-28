from __future__ import annotations

import unittest

from backend.envelope_handlers import route_blocker


class BlockerRoutingTests(unittest.TestCase):
    def test_scope_violation_requires_user_decision(self) -> None:
        route = route_blocker("scope_violation", {"messages_for_user": []})
        self.assertFalse(route["retryable"])
        self.assertEqual(route["action_taken"], "needs_user_scope_decision")

    def test_external_dependency_is_retryable(self) -> None:
        route = route_blocker("external_dependency", {"messages_for_user": []})
        self.assertTrue(route["retryable"])
        self.assertEqual(route["action_taken"], "retry_external_dependency")

    def test_ambiguity_creates_open_question(self) -> None:
        route = route_blocker("ambiguity", {"messages_for_user": ["Need clarification"]})
        self.assertFalse(route["retryable"])
        self.assertIsNotNone(route["open_question"])
        self.assertEqual(route["open_question"]["status"], "open")

    def test_unknown_blocker_routes_to_needs_user(self) -> None:
        route = route_blocker("unknown", {"messages_for_user": []})
        self.assertFalse(route["retryable"])
        self.assertEqual(route["action_taken"], "needs_user_unknown_blocker")
        self.assertIsNone(route["open_question"])


if __name__ == "__main__":
    unittest.main()
