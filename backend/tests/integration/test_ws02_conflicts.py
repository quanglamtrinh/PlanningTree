from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.langgraph_runner import EventBroker, LangGraphRunner
from backend.lock_manager import LockManager
from backend.orchestrator import Orchestrator
from backend.storage import Storage


class ScopeShiftWorker:
    def __init__(self, scope_shift_node_ids: set[str]) -> None:
        self.scope_shift_node_ids = scope_shift_node_ids

    def run(self, task_context: dict) -> dict:
        node_id = task_context.get("node_id")
        is_scope_shift = node_id in self.scope_shift_node_ids
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": f"stub://ws02/{node_id}",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "contract_patch": {
                    "patch_type": "scope_shift" if is_scope_shift else "clarification",
                    "details": "scope shift change" if is_scope_shift else "no change",
                },
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


class BreakingWithoutImpactsWorker:
    def __init__(self, breaking_node_ids: set[str]) -> None:
        self.breaking_node_ids = breaking_node_ids

    def run(self, task_context: dict) -> dict:
        node_id = task_context.get("node_id")
        is_breaking = node_id in self.breaking_node_ids
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": f"stub://ws02-breaking/{node_id}",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "contract_patch": {
                    "patch_type": "breaking" if is_breaking else "clarification",
                    "details": "breaking change without explicit impacts"
                    if is_breaking
                    else "no change",
                },
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


class Ws02ConflictIntegrationTests(unittest.TestCase):
    def _setup_runner_with_worker(
        self, worker
    ) -> tuple[LangGraphRunner, Storage, str, list[str], dict[str, str], object]:
        data_dir = tempfile.TemporaryDirectory()
        ws_dir = tempfile.TemporaryDirectory()
        self.addCleanup(data_dir.cleanup)
        self.addCleanup(ws_dir.cleanup)

        storage = Storage(data_root=data_dir.name)
        interpreter = Interpreter(mode="stub")
        orchestrator = Orchestrator(storage, worker, interpreter)
        lock_manager = LockManager(storage.project_root)
        runner = LangGraphRunner(orchestrator, storage, EventBroker(), lock_manager)
        runner.RETRY_BACKOFF_SECONDS = [0, 0, 0]

        project_id = runner.create_project(
            name="WS02",
            workspace_root=str(Path(ws_dir.name).resolve()),
            original_intent="ws02",
            why="integration",
        ).payload["project_id"]

        node_ids: list[str] = []
        gate_ids: dict[str, str] = {}
        for _ in range(3):
            node_id = runner.create_node(
                project_id=project_id,
                parent_id="NODE_ROOT",
                node_type="task",
                goal_parse={"what": "WS02 node"},
                transition_type="NEW_SCOPE",
                planning_mode="slice",
            ).payload["node_id"]
            node_ids.append(node_id)
            gate_ids[node_id] = runner.plan_gates(project_id, node_id).payload["gate_plan"][0]["gate_id"]

        return runner, storage, project_id, node_ids, gate_ids, worker

    def _setup_runner(
        self, source_count: int = 1
    ) -> tuple[LangGraphRunner, Storage, str, list[str], dict[str, str], ScopeShiftWorker]:
        worker = ScopeShiftWorker(scope_shift_node_ids=set())
        runner, storage, project_id, node_ids, gate_ids, _ = self._setup_runner_with_worker(worker)
        worker.scope_shift_node_ids = set(node_ids[:source_count])
        return runner, storage, project_id, node_ids, gate_ids, worker

    def _node_status(self, snapshot: dict, node_id: str) -> str:
        for node in snapshot["tree_state"]["node_registry"]:
            if node["id"] == node_id:
                return str(node.get("status"))
        raise AssertionError(f"Node {node_id} not found")

    def _node_gate_plan(self, snapshot: dict, node_id: str) -> list[dict]:
        for node in snapshot["tree_state"]["node_registry"]:
            if node["id"] == node_id:
                return list(node.get("gate_plan", []))
        raise AssertionError(f"Node {node_id} not found")

    def test_scope_shift_invalidates_and_plan_gates_resolves(self) -> None:
        runner, _, project_id, node_ids, gate_ids, _ = self._setup_runner(source_count=1)
        source_node = node_ids[0]
        impacted_node = node_ids[1]
        _ = runner.close_node(project_id, node_ids[2]).payload

        run_result = runner.run_gate(
            project_id, source_node, gate_ids[source_node], "ws02-scope-1"
        ).payload
        self.assertTrue(run_result["requires_replan"])
        self.assertIn(impacted_node, run_result["impacted_node_ids"])

        snapshot_after_run = runner.get_snapshot(project_id).payload
        self.assertEqual(self._node_status(snapshot_after_run, impacted_node), "needs_replan")
        self.assertEqual(self._node_gate_plan(snapshot_after_run, impacted_node), [])
        pending = snapshot_after_run["working_layer"]["pending_plan_reconfirmations"]
        self.assertTrue(pending)

        with self.assertRaises(ValueError):
            runner.run_gate(
                project_id, impacted_node, gate_ids[impacted_node], "ws02-needs-replan-run"
            )

        plan_result = runner.plan_gates(project_id, impacted_node).payload
        self.assertTrue(plan_result["resolved_reconfirmation_ids"])
        snapshot_after_plan = runner.get_snapshot(project_id).payload
        self.assertEqual(self._node_status(snapshot_after_plan, impacted_node), "planned")

    def test_partial_replan_does_not_resolve_until_all_impacted(self) -> None:
        runner, _, project_id, node_ids, gate_ids, _ = self._setup_runner(source_count=1)
        source_node = node_ids[0]
        impacted_one = node_ids[1]
        impacted_two = node_ids[2]

        _ = runner.run_gate(project_id, source_node, gate_ids[source_node], "ws02-scope-2").payload
        first_plan = runner.plan_gates(project_id, impacted_one).payload
        self.assertEqual(first_plan["resolved_reconfirmation_ids"], [])

        second_plan = runner.plan_gates(project_id, impacted_two).payload
        self.assertTrue(second_plan["resolved_reconfirmation_ids"])

    def test_deferred_replan_consumed_after_running_node_finishes(self) -> None:
        runner, storage, project_id, node_ids, gate_ids, _ = self._setup_runner(source_count=1)
        source_node = node_ids[0]
        running_impacted = node_ids[1]

        snapshot = storage.load_snapshot(project_id)
        updated = copy.deepcopy(snapshot)
        for node in updated["tree_state"]["node_registry"]:
            if node["id"] == running_impacted:
                node["status"] = "running"
                break
        storage.commit_snapshot_with_events(
            project_id,
            updated,
            [{"type": "DELTA_APPLIED", "payload": {"manual_status": "running"}}],
            use_atomic_tx=True,
        )

        _ = runner.run_gate(project_id, source_node, gate_ids[source_node], "ws02-scope-3").payload
        after_source = runner.get_snapshot(project_id).payload
        self.assertEqual(self._node_status(after_source, running_impacted), "running")
        self.assertTrue(
            any(
                item.get("node_id") == running_impacted
                for item in after_source["working_layer"]["deferred_replan_nodes"]
            )
        )

        _ = runner.run_gate(
            project_id,
            running_impacted,
            gate_ids[running_impacted],
            "ws02-running-finish",
        ).payload
        after_running_finishes = runner.get_snapshot(project_id).payload
        self.assertEqual(
            self._node_status(after_running_finishes, running_impacted), "needs_replan"
        )
        self.assertEqual(self._node_gate_plan(after_running_finishes, running_impacted), [])
        self.assertFalse(
            any(
                item.get("node_id") == running_impacted
                for item in after_running_finishes["working_layer"]["deferred_replan_nodes"]
            )
        )

    def test_scope_shift_then_rollback_clears_reconfirmations(self) -> None:
        runner, _, project_id, node_ids, gate_ids, _ = self._setup_runner(source_count=1)
        source_node = node_ids[0]
        impacted_node = node_ids[1]

        run_result = runner.run_gate(
            project_id, source_node, gate_ids[source_node], "ws02-scope-4"
        ).payload
        self.assertTrue(run_result["requires_replan"])

        snapshot_after_run = runner.get_snapshot(project_id).payload
        self.assertTrue(snapshot_after_run["working_layer"]["pending_plan_reconfirmations"])
        self.assertEqual(self._node_status(snapshot_after_run, impacted_node), "needs_replan")

        _ = runner.rollback(project_id, gate_ids[source_node]).payload
        snapshot_after_rollback = runner.get_snapshot(project_id).payload
        self.assertEqual(
            snapshot_after_rollback["working_layer"]["pending_plan_reconfirmations"], []
        )
        self.assertEqual(
            snapshot_after_rollback["working_layer"]["deferred_replan_nodes"], []
        )
        self.assertIn(
            self._node_status(snapshot_after_rollback, impacted_node),
            {"planned", "locked"},
        )

    def test_breaking_without_explicit_impacts_uses_fallback(self) -> None:
        worker = BreakingWithoutImpactsWorker(breaking_node_ids=set())
        runner, _, project_id, node_ids, gate_ids, _ = self._setup_runner_with_worker(worker)
        source_node = node_ids[0]
        worker.breaking_node_ids = {source_node}

        result = runner.run_gate(
            project_id, source_node, gate_ids[source_node], "ws02-breaking-fallback-1"
        ).payload
        self.assertTrue(result["requires_replan"])
        # Breaking fallback should impact open siblings with existing plans.
        self.assertIn(node_ids[1], result["impacted_node_ids"])
        self.assertIn(node_ids[2], result["impacted_node_ids"])

    def test_deferred_entries_include_source_snapshot_version_and_rollback_cleans(self) -> None:
        runner, storage, project_id, node_ids, gate_ids, _ = self._setup_runner(source_count=1)
        source_node = node_ids[0]
        running_impacted = node_ids[1]

        snapshot = storage.load_snapshot(project_id)
        updated = copy.deepcopy(snapshot)
        for node in updated["tree_state"]["node_registry"]:
            if node["id"] == running_impacted:
                node["status"] = "running"
                break
        storage.commit_snapshot_with_events(
            project_id,
            updated,
            [{"type": "DELTA_APPLIED", "payload": {"manual_status": "running"}}],
            use_atomic_tx=True,
        )

        _ = runner.run_gate(project_id, source_node, gate_ids[source_node], "ws02-scope-5").payload
        after_source = runner.get_snapshot(project_id).payload
        deferred = after_source["working_layer"]["deferred_replan_nodes"]
        self.assertTrue(deferred)
        self.assertTrue(all("source_snapshot_version" in item for item in deferred))
        self.assertTrue(all(int(item["source_snapshot_version"]) > 0 for item in deferred))

        _ = runner.rollback(project_id, gate_ids[source_node]).payload
        after_rollback = runner.get_snapshot(project_id).payload
        self.assertEqual(after_rollback["working_layer"]["deferred_replan_nodes"], [])


if __name__ == "__main__":
    unittest.main()
