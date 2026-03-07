from __future__ import annotations

import json
import unittest

from backend.split_planner import RealSplitPlanner


class RealSplitPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.planner = RealSplitPlanner(codex_cmd="codex", timeout_sec=10)
        self.task_context = {
            "root_prompt": "Build checkout",
            "root_intent": "Ship safe checkout flow",
            "current_node_prompt": "Build e-commerce checkout flow",
            "node_id": "NODE_123",
            "tree_depth": 2,
            "existing_children_count": 0,
            "parent_chain_prompts": ["Implement order state", "Implement payment intent"],
            "parent_chain_depth": 2,
            "parent_chain_truncated": False,
            "prior_node_summaries_compact": [],
            "prior_phase_summaries": [],
        }

    def test_ws_generation_prompt_has_guidance_and_limits(self) -> None:
        prompt = self.planner.build_generation_prompt(
            mode="walking_skeleton",
            task_context=self.task_context,
            strictness="standard",
        )
        self.assertIn("WALKING SKELETON", prompt)
        self.assertIn("Epics must be within 1..3", prompt)
        self.assertIn("Phases per epic must be within 2..5", prompt)
        self.assertIn('"parent_chain_prompts"', prompt)

    def test_slice_generation_prompt_has_guidance_and_limits(self) -> None:
        prompt = self.planner.build_generation_prompt(
            mode="slice",
            task_context=self.task_context,
            strictness="standard",
        )
        self.assertIn("SLICE mode", prompt)
        self.assertIn("Subtasks must be within 2..10", prompt)
        self.assertIn('"current_node_prompt"', prompt)

    def test_attempt_1_has_no_retry_feedback(self) -> None:
        prompt = self.planner.build_generation_prompt(
            mode="walking_skeleton",
            task_context=self.task_context,
            strictness="standard",
        )
        self.assertNotIn("Prior feedback", prompt)

    def test_attempt_2_includes_retry_feedback(self) -> None:
        prompt = self.planner.build_generation_prompt(
            mode="slice",
            task_context=self.task_context,
            strictness="guided",
            retry_feedback={
                "failed_criteria": ["no_overlap"],
                "reasons": ["Subtasks duplicated payment adapter work"],
                "offending_items": ["Subtask 2", "Subtask 3"],
            },
        )
        self.assertIn("guided retry", prompt)
        self.assertIn("Prior feedback", prompt)
        self.assertIn("no_overlap", prompt)

    def test_attempt_3_includes_strict_constraints(self) -> None:
        ws_prompt = self.planner.build_generation_prompt(
            mode="walking_skeleton",
            task_context=self.task_context,
            strictness="strict",
            retry_feedback={"failed_criteria": ["epic_scope_separation"]},
        )
        self.assertIn("strict retry", ws_prompt)
        self.assertIn("strict subset of parent scope", ws_prompt)
        self.assertIn("epics must not overlap", ws_prompt)

        slice_prompt = self.planner.build_generation_prompt(
            mode="slice",
            task_context=self.task_context,
            strictness="strict",
            retry_feedback={"failed_criteria": ["no_overlap"]},
        )
        self.assertIn("subtasks must not duplicate work", slice_prompt)

    def test_drift_judge_prompt_ws_contains_common_and_ws_criteria(self) -> None:
        prompt = self.planner.build_drift_evaluation_prompt(
            mode="walking_skeleton",
            task_context=self.task_context,
            split_payload={"epics": []},
        )
        self.assertIn("scope_containment", prompt)
        self.assertIn("root_relevance", prompt)
        self.assertIn("no_phantom_concepts", prompt)
        self.assertIn("epic_scope_separation", prompt)
        self.assertIn("phase_lifecycle_coherence", prompt)

    def test_drift_judge_prompt_slice_contains_common_and_slice_criteria(self) -> None:
        prompt = self.planner.build_drift_evaluation_prompt(
            mode="slice",
            task_context=self.task_context,
            split_payload={"subtasks": []},
        )
        self.assertIn("scope_containment", prompt)
        self.assertIn("root_relevance", prompt)
        self.assertIn("no_phantom_concepts", prompt)
        self.assertIn("sequential_logic", prompt)
        self.assertIn("no_overlap", prompt)
        self.assertIn("coverage", prompt)

    def test_parse_generation_ws_supports_legacy_map(self) -> None:
        payload = {
            "simplified_scope": "Drop non-critical hardening.",
            "epics": [{"epic_id": "WS-01", "title": "Checkout", "prompt": "Checkout journey"}],
            "phases_per_epic": {
                "WS-01": {
                    "A": {"prompt": "Fake flow", "definition_of_done": "stub pass"},
                    "B": {"prompt": "Real flow", "definition_of_done": "real wiring"},
                }
            },
            "what_this_proves": "End-to-end flow works.",
            "explicitly_not_in_skeleton": ["perf tuning"],
        }
        parsed = self.planner.parse_generation_response("walking_skeleton", json.dumps(payload))
        self.assertIsInstance(parsed, dict)
        epics = parsed.get("epics", [])
        self.assertEqual(epics[0]["epic_id"], "WS-01")
        self.assertEqual(len(epics[0]["phases"]), 2)

    def test_parse_generation_ws_supports_phase_list(self) -> None:
        payload = {
            "simplified_scope": "scope",
            "epics": [
                {
                    "epic_id": "WS-01",
                    "title": "Checkout",
                    "prompt": "Checkout journey",
                    "phases": [
                        {"prompt": "Phase one", "definition_of_done": "done one"},
                        {"prompt": "Phase two", "definition_of_done": "done two"},
                    ],
                }
            ],
        }
        parsed = self.planner.parse_generation_response("walking_skeleton", json.dumps(payload))
        self.assertIsInstance(parsed, dict)
        self.assertEqual(len(parsed["epics"][0]["phases"]), 2)

    def test_parse_invalid_returns_none(self) -> None:
        parsed_generation = self.planner.parse_generation_response("slice", "not-json")
        parsed_judge = self.planner.parse_drift_evaluation_response("not-json")
        self.assertIsNone(parsed_generation)
        self.assertIsNone(parsed_judge)

    def test_parse_drift_coerces_string_boolean_and_scalar_lists(self) -> None:
        payload = {
            "is_drift": "false",
            "failed_criteria": "no_overlap",
            "reasons": "Looks fine overall",
            "offending_items": "",
        }
        parsed = self.planner.parse_drift_evaluation_response(json.dumps(payload))
        self.assertIsInstance(parsed, dict)
        self.assertFalse(parsed["is_drift"])
        self.assertEqual(parsed["failed_criteria"], ["no_overlap"])
        self.assertEqual(parsed["reasons"], ["Looks fine overall"])
        self.assertEqual(parsed["offending_items"], [])

    def test_parse_drift_rejects_unknown_boolean_literal(self) -> None:
        payload = {
            "is_drift": "maybe",
            "failed_criteria": [],
            "reasons": [],
            "offending_items": [],
        }
        parsed = self.planner.parse_drift_evaluation_response(json.dumps(payload))
        self.assertIsNone(parsed)

    def test_validate_drift_schema_rejects_missing_is_drift(self) -> None:
        invalid = {
            "failed_criteria": [],
            "reasons": [],
            "offending_items": [],
        }
        self.assertFalse(self.planner.validate_drift_evaluation_schema(invalid))

    def test_validate_drift_schema_accepts_complete_payload(self) -> None:
        valid = {
            "is_drift": False,
            "failed_criteria": [],
            "reasons": [],
            "offending_items": [],
        }
        self.assertTrue(self.planner.validate_drift_evaluation_schema(valid))


if __name__ == "__main__":
    unittest.main()
