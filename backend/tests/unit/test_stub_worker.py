from __future__ import annotations

import unittest

from backend.codex_worker import DeterministicStubWorker


class DeterministicStubWorkerTests(unittest.TestCase):
    def test_same_input_produces_same_output(self) -> None:
        worker = DeterministicStubWorker()
        context = {
            "node_goal_parse": {"what": "Implement gate"},
            "node_id": "NODE_1",
            "gate_id": "GATE_1",
        }
        first = worker.run(context)
        second = worker.run(context)
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(first, second)

    def test_simulation_scope_shift_includes_impacted_node_ids(self) -> None:
        worker = DeterministicStubWorker()
        context = {
            "node_goal_parse": {
                "what": "Simulate scope shift",
                "simulation_patch_type": "scope_shift",
                "simulation_impacted_node_ids": ["NODE_B", "NODE_C"],
            },
            "node_id": "NODE_A",
            "gate_id": "GATE_1",
        }
        envelope = worker.run(context)
        patch = envelope["context_delta"]["contract_patch"]
        self.assertEqual(patch["patch_type"], "scope_shift")
        self.assertEqual(patch["impacted_node_ids"], ["NODE_B", "NODE_C"])

    def test_simulation_breaking_without_impacted_uses_patch_only(self) -> None:
        worker = DeterministicStubWorker()
        context = {
            "node_goal_parse": {
                "what": "Simulate breaking patch",
                "simulation_patch_type": "breaking",
            },
            "node_id": "NODE_A",
            "gate_id": "GATE_1",
        }
        envelope = worker.run(context)
        patch = envelope["context_delta"]["contract_patch"]
        self.assertEqual(patch["patch_type"], "breaking")
        self.assertNotIn("impacted_node_ids", patch)


if __name__ == "__main__":
    unittest.main()
