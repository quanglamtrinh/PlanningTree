from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.main import create_app


class ApiIntegrationTests(unittest.TestCase):
    def test_happy_path_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            os.environ["PLANNINGTREE_DATA_ROOT"] = data_dir
            os.environ["PLANNINGTREE_WORKER_MODE"] = "deterministic_stub"
            os.environ["PLANNINGTREE_INTERPRETER_MODE"] = "stub"

            app = create_app()
            client = TestClient(app)

            create_project = client.post(
                "/v1/projects",
                json={
                    "name": "API Flow",
                    "workspace_root": str(Path(ws_dir).resolve()),
                    "original_intent": "create -> plan -> run",
                    "why": "integration test",
                },
            )
            self.assertEqual(create_project.status_code, 200)
            project_id = create_project.json()["project_id"]

            create_node = client.post(
                f"/v1/projects/{project_id}/nodes",
                json={
                    "parent_id": "NODE_ROOT",
                    "node_type": "task",
                    "goal_parse": {"what": "Gate"},
                    "transition_type": "DEEPEN",
                    "planning_mode": "finish",
                },
            )
            self.assertEqual(create_node.status_code, 200)
            node_id = create_node.json()["node_id"]

            plan = client.post(f"/v1/projects/{project_id}/nodes/{node_id}/plan-gates", json={})
            self.assertEqual(plan.status_code, 200)
            self.assertIn("planning_source", plan.json())
            self.assertIn("planning_warnings", plan.json())
            self.assertTrue(isinstance(plan.json()["planning_warnings"], list))
            gate_id = plan.json()["gate_plan"][0]["gate_id"]

            run = client.post(
                f"/v1/projects/{project_id}/nodes/{node_id}/gates/{gate_id}/run",
                headers={"Idempotency-Key": "api-idem-1"},
            )
            self.assertEqual(run.status_code, 200)
            self.assertEqual(run.json()["gate_status"], "PASS")
            run_snapshot_version = int(run.json()["snapshot_version"])

            dedup = client.post(
                f"/v1/projects/{project_id}/nodes/{node_id}/gates/{gate_id}/run",
                headers={"Idempotency-Key": "api-idem-1"},
            )
            self.assertEqual(dedup.status_code, 200)
            self.assertTrue(dedup.json()["deduplicated"])

            rollback = client.post(
                f"/v1/projects/{project_id}/actions/rollback",
                json={"target_gate_id": gate_id},
            )
            self.assertEqual(rollback.status_code, 200)
            self.assertGreater(int(rollback.json()["snapshot_version"]), run_snapshot_version)

            runtime_dir = (
                Path(data_dir)
                / "users"
                / "local"
                / "projects"
                / project_id
                / "checkpoints"
                / "runtime"
            )
            self.assertTrue(list(runtime_dir.glob("runtime_*.json")))

            lock_owner = "lock-test-owner"
            acquired, _, _ = app.state.runner.lock_manager.acquire(
                project_id, lock_owner, running_gate_id=gate_id
            )
            self.assertTrue(acquired)
            conflict = client.post(
                f"/v1/projects/{project_id}/nodes/{node_id}/gates/{gate_id}/run",
                headers={"Idempotency-Key": "api-idem-conflict"},
            )
            self.assertEqual(conflict.status_code, 409)
            self.assertIn("running_gate_id", conflict.json()["detail"])
            self.assertIn("reason", conflict.json()["detail"])
            app.state.runner.lock_manager.release(project_id, lock_owner)

            metrics = client.get("/v1/metrics")
            self.assertEqual(metrics.status_code, 200)
            payload = metrics.json()
            self.assertGreaterEqual(int(payload.get("gate_run_total", 0)), 1)
            self.assertGreaterEqual(int(payload.get("rollback_total", 0)), 1)

            forced = app.state.storage.load_snapshot(project_id)
            forced_updated = copy.deepcopy(forced)
            for node in forced_updated["tree_state"]["node_registry"]:
                if node.get("id") == node_id:
                    node["status"] = "needs_replan"
                    node["gate_plan"] = []
            app.state.storage.commit_snapshot_with_events(
                project_id,
                forced_updated,
                [{"type": "DELTA_APPLIED", "payload": {"forced_status": "needs_replan"}}],
                use_atomic_tx=True,
            )
            needs_replan_run = client.post(
                f"/v1/projects/{project_id}/nodes/{node_id}/gates/{gate_id}/run",
                headers={"Idempotency-Key": "api-idem-needs-replan"},
            )
            self.assertEqual(needs_replan_run.status_code, 400)

            reset = client.post(f"/v1/projects/{project_id}/actions/reset", json={})
            self.assertEqual(reset.status_code, 200)

            snapshot = client.get(f"/v1/projects/{project_id}/snapshot")
            self.assertEqual(snapshot.status_code, 200)
            snapshot_payload = snapshot.json()
            self.assertEqual(snapshot_payload["tree_state"]["current_gate_id"], None)
            self.assertEqual(snapshot_payload["tree_state"]["current_node_id"], "NODE_ROOT")
            self.assertEqual(len(snapshot_payload["tree_state"]["node_registry"]), 1)
            self.assertEqual(snapshot_payload["tree_state"]["node_registry"][0]["id"], "NODE_ROOT")

    def test_plan_gates_forces_deterministic_when_stub_mode_with_real_plan_source(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            os.environ["PLANNINGTREE_DATA_ROOT"] = data_dir
            os.environ["PLANNINGTREE_WORKER_MODE"] = "deterministic_stub"
            os.environ["PLANNINGTREE_PLAN_SOURCE"] = "real"
            os.environ["PLANNINGTREE_INTERPRETER_MODE"] = "stub"

            app = create_app()
            client = TestClient(app)

            project_id = client.post(
                "/v1/projects",
                json={
                    "name": "Plan Source Override",
                    "workspace_root": str(Path(ws_dir).resolve()),
                    "original_intent": "create -> plan",
                    "why": "integration test",
                },
            ).json()["project_id"]

            node_id = client.post(
                f"/v1/projects/{project_id}/nodes",
                json={
                    "parent_id": "NODE_ROOT",
                    "node_type": "task",
                    "goal_parse": {"what": "Gate"},
                    "transition_type": "DEEPEN",
                    "planning_mode": "finish",
                },
            ).json()["node_id"]

            plan = client.post(f"/v1/projects/{project_id}/nodes/{node_id}/plan-gates", json={})
            self.assertEqual(plan.status_code, 200)
            payload = plan.json()
            self.assertEqual(payload["planning_source"], "deterministic_config")
            self.assertIn("plan_source_real_overridden_by_stub_mode", payload["planning_warnings"])
            self.assertEqual(payload["gate_plan"][0]["gate_id"], "GATE_01")

    def test_split_and_update_node_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            os.environ["PLANNINGTREE_DATA_ROOT"] = data_dir
            os.environ["PLANNINGTREE_WORKER_MODE"] = "deterministic_stub"
            os.environ["PLANNINGTREE_SPLIT_SOURCE"] = "deterministic"
            os.environ["PLANNINGTREE_INTERPRETER_MODE"] = "stub"

            app = create_app()
            client = TestClient(app)

            project_id = client.post(
                "/v1/projects",
                json={
                    "name": "Split Flow",
                    "workspace_root": str(Path(ws_dir).resolve()),
                    "root_prompt": "Build checkout system",
                    "root_context": {"why": "prove creation-first"},
                },
            ).json()["project_id"]

            update_root = client.patch(
                f"/v1/projects/{project_id}/nodes/NODE_ROOT",
                json={"prompt": "Build checkout system with payment and receipt"},
            )
            self.assertEqual(update_root.status_code, 200)

            split = client.post(
                f"/v1/projects/{project_id}/nodes/NODE_ROOT/split",
                json={"mode": "walking_skeleton"},
            )
            self.assertEqual(split.status_code, 200)
            split_payload = split.json()
            self.assertIn("created_node_ids", split_payload)
            self.assertIn("superseded_node_ids", split_payload)
            self.assertIn("split_source", split_payload)
            self.assertTrue(split_payload["created_node_ids"])

            snapshot_after_split = client.get(f"/v1/projects/{project_id}/snapshot").json()
            node_by_id = {
                item["id"]: item
                for item in snapshot_after_split["tree_state"]["node_registry"]
                if isinstance(item, dict) and item.get("id")
            }
            created_nodes = [
                node_by_id[node_id]
                for node_id in split_payload["created_node_ids"]
                if node_id in node_by_id
            ]
            epic_nodes = [item for item in created_nodes if item.get("type") == "epic"]
            phase_nodes = [item for item in created_nodes if item.get("type") == "phase"]
            self.assertTrue(epic_nodes)
            self.assertEqual(len(epic_nodes), 2)
            self.assertEqual(len(phase_nodes), 6)

            epic_node = epic_nodes[0]
            epic_identity = (epic_node.get("split_metadata") or {}).get("ws_identity", {})
            self.assertTrue(epic_identity.get("epic_id"))
            self.assertIsNone(epic_identity.get("phase"))
            epic_ids = {
                (item.get("split_metadata") or {}).get("ws_identity", {}).get("epic_id")
                for item in epic_nodes
            }

            phases_found = set()
            for phase_node in phase_nodes:
                ws_identity = (phase_node.get("split_metadata") or {}).get("ws_identity", {})
                self.assertIn(ws_identity.get("epic_id"), epic_ids)
                self.assertIn(ws_identity.get("phase"), {"A", "B", "C"})
                phases_found.add(ws_identity.get("phase"))
            self.assertEqual(phases_found, {"A", "B", "C"})

            phase_a = next(
                node
                for node in phase_nodes
                if (node.get("split_metadata") or {}).get("ws_identity", {}).get("phase") == "A"
                and (node.get("split_metadata") or {}).get("ws_identity", {}).get("epic_id")
                == epic_identity.get("epic_id")
            )
            phase_b = next(
                node
                for node in phase_nodes
                if (node.get("split_metadata") or {}).get("ws_identity", {}).get("phase") == "B"
                and (node.get("split_metadata") or {}).get("ws_identity", {}).get("epic_id")
                == epic_identity.get("epic_id")
            )

            phase_a_update = client.patch(
                f"/v1/projects/{project_id}/nodes/{phase_a['id']}",
                json={"prompt": "Updated Phase A prompt"},
            )
            self.assertEqual(phase_a_update.status_code, 200)
            snapshot_after_edit = client.get(f"/v1/projects/{project_id}/snapshot").json()
            edited_phase_a = next(
                node
                for node in snapshot_after_edit["tree_state"]["node_registry"]
                if node.get("id") == phase_a["id"]
            )
            self.assertEqual(
                (edited_phase_a.get("split_metadata") or {}).get("ws_identity", {}).get("phase"),
                "A",
            )

            close_phase_a = client.post(f"/v1/projects/{project_id}/nodes/{phase_a['id']}/close", json={})
            self.assertEqual(close_phase_a.status_code, 200)

            legacy_snapshot = app.state.storage.load_snapshot(project_id)
            legacy_updated = copy.deepcopy(legacy_snapshot)
            for node in legacy_updated["tree_state"]["node_registry"]:
                if node.get("id") in {epic_node["id"], phase_a["id"]}:
                    node["split_metadata"] = None
            app.state.storage.commit_snapshot_with_events(
                project_id,
                legacy_updated,
                [{"type": "DELTA_APPLIED", "payload": {"legacy_ws_identity_simulated": True}}],
                use_atomic_tx=True,
            )
            reconstructed_snapshot = app.state.storage.load_snapshot(project_id)
            prior_phase_summaries = app.state.runner.orchestrator._build_prior_phase_summaries(
                reconstructed_snapshot,
                phase_b["id"],
            )
            self.assertIsInstance(prior_phase_summaries, list)

            blocked_resplit = client.post(
                f"/v1/projects/{project_id}/nodes/NODE_ROOT/split",
                json={"mode": "slice"},
            )
            self.assertEqual(blocked_resplit.status_code, 400)
            self.assertIn("Re-split requires confirmation", blocked_resplit.json()["detail"])

            confirmed_resplit = client.post(
                f"/v1/projects/{project_id}/nodes/NODE_ROOT/split",
                json={"mode": "slice", "confirmed": True},
            )
            self.assertEqual(confirmed_resplit.status_code, 200)


if __name__ == "__main__":
    unittest.main()
