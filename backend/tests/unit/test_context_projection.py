from __future__ import annotations

import unittest

from backend.context_projection import (
    is_path_allowed,
    project_planning_context,
    project_task_context,
)


class ContextProjectionTests(unittest.TestCase):
    def _snapshot(self) -> dict:
        return {
            "persistent_layer": {
                "original_intent": "build workflow",
                "decisions": [
                    {"id": "d1", "node_id": "NODE_A"},
                    {"id": "d2", "node_id": "NODE_B"},
                    {"id": "d3", "relevant_node_ids": ["NODE_B", "NODE_C"]},
                ],
                "open_questions": [{"id": "q1", "status": "open"}],
                "node_summaries": [
                    {
                        "summary_id": "ns_a",
                        "node_id": "NODE_A",
                        "status": "closed",
                        "goal_achieved": "A done",
                    }
                ],
            },
            "working_layer": {
                "recent_facts": [
                    {"node_id": "NODE_A", "fact": "a"},
                    {"node_id": "NODE_B", "fact": "b"},
                ],
                "active_assumptions": [{"id": "a1"}],
                "current_scope_fence": {
                    "allowed_paths": ["C:/repo"],
                    "forbidden_paths": ["C:/repo/secret"],
                },
            },
            "tree_state": {
                "node_registry": [
                    {
                        "id": "NODE_ROOT",
                        "children_ids": ["NODE_A", "NODE_B"],
                        "goal_parse": {"what": "Root"},
                    },
                    {
                        "id": "NODE_A",
                        "parent_id": "NODE_ROOT",
                        "goal_parse": {"what": "A"},
                        "status": "closed",
                        "node_summary_ref": "ns_a",
                        "references": ["C:/repo/docs/a.md"],
                    },
                    {
                        "id": "NODE_B",
                        "parent_id": "NODE_ROOT",
                        "goal_parse": {"what": "B"},
                        "status": "draft",
                        "references": ["C:/repo/docs/b.md", "external://spec"],
                    },
                ]
            },
        }

    def test_deepen_keeps_prior_context(self) -> None:
        ctx = project_task_context(self._snapshot(), "NODE_A", "GATE_01", "DEEPEN")
        self.assertEqual(len(ctx["recent_facts"]), 2)
        self.assertEqual(len(ctx["relevant_decisions"]), 1)
        self.assertEqual(ctx["prior_node_summaries"], [])
        self.assertEqual(ctx["mode"], "run_gate")
        self.assertEqual(ctx["gate_id"], "GATE_01")

    def test_new_scope_filters_sibling_data(self) -> None:
        ctx = project_task_context(self._snapshot(), "NODE_B", "GATE_01", "NEW_SCOPE")
        self.assertEqual(len(ctx["recent_facts"]), 1)
        self.assertEqual(ctx["recent_facts"][0]["node_id"], "NODE_B")
        self.assertEqual(len(ctx["prior_node_summaries"]), 1)
        self.assertEqual(ctx["prior_node_summaries"][0]["summary_id"], "ns_a")
        self.assertEqual({item["id"] for item in ctx["relevant_decisions"]}, {"d2", "d3"})

    def test_new_scope_uses_synthetic_summary_when_ref_missing(self) -> None:
        snapshot = self._snapshot()
        for node in snapshot["tree_state"]["node_registry"]:
            if node.get("id") == "NODE_A":
                node["node_summary_ref"] = None
        ctx = project_task_context(snapshot, "NODE_B", "GATE_01", "NEW_SCOPE")
        self.assertEqual(len(ctx["prior_node_summaries"]), 1)
        self.assertTrue(ctx["prior_node_summaries"][0]["is_synthetic"])

    def test_scope_fence(self) -> None:
        fence = {"allowed_paths": ["C:/repo"], "forbidden_paths": ["C:/repo/secret"]}
        self.assertTrue(is_path_allowed("C:/repo/app/main.py", fence))
        self.assertFalse(is_path_allowed("C:/repo/secret/key.txt", fence))
        self.assertFalse(is_path_allowed("D:/elsewhere/file.txt", fence))

    def test_project_planning_context_shape(self) -> None:
        ctx = project_planning_context(self._snapshot(), "NODE_B", "NEW_SCOPE")
        self.assertEqual(ctx["mode"], "plan_gates")
        self.assertIsNone(ctx["gate_id"])
        self.assertEqual(ctx["node_id"], "NODE_B")
        self.assertEqual(ctx["transition_type"], "NEW_SCOPE")
        self.assertTrue(isinstance(ctx["prior_node_summaries"], list))

    def test_run_context_shape(self) -> None:
        ctx = project_task_context(self._snapshot(), "NODE_B", "GATE_01", "DEEPEN")
        self.assertEqual(ctx["mode"], "run_gate")
        self.assertEqual(ctx["gate_id"], "GATE_01")

    def test_references_are_pass_through(self) -> None:
        ctx = project_task_context(self._snapshot(), "NODE_B", "GATE_01", "DEEPEN")
        self.assertEqual(ctx["references"], ["C:/repo/docs/b.md", "external://spec"])

    def test_new_scope_prior_summaries_follow_children_order(self) -> None:
        snapshot = self._snapshot()
        snapshot["tree_state"]["node_registry"][0]["children_ids"] = [
            "NODE_A",
            "NODE_C",
            "NODE_B",
        ]
        snapshot["tree_state"]["node_registry"].append(
            {
                "id": "NODE_C",
                "parent_id": "NODE_ROOT",
                "goal_parse": {"what": "C"},
                "status": "closed",
                "node_summary_ref": "ns_c",
                "references": [],
            }
        )
        snapshot["persistent_layer"]["node_summaries"].append(
            {
                "summary_id": "ns_c",
                "node_id": "NODE_C",
                "status": "closed",
                "goal_achieved": "C done",
            }
        )
        ctx = project_task_context(snapshot, "NODE_B", "GATE_01", "NEW_SCOPE")
        self.assertEqual(
            [item["summary_id"] for item in ctx["prior_node_summaries"]],
            ["ns_a", "ns_c"],
        )


if __name__ == "__main__":
    unittest.main()
