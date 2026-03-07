from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.orchestrator import Orchestrator
from backend.storage import Storage


class PassWorker:
    def run(self, task_context: dict) -> dict:
        return {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {"type": "summary", "ref": "stub://pass", "version": "v1", "quality": "stub"}
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }


def _split_payload_with_phases(phase_keys: list[str], diagnostics: dict[str, object]) -> dict[str, object]:
    phases = {
        key: {
            "prompt": f"Phase {key} prompt",
            "definition_of_done": f"DoD {key}",
        }
        for key in phase_keys
    }
    return {
        "split_source": "real",
        "split_result": {
            "simplified_scope": "scope",
            "epics": [{"epic_id": "WS-01", "title": "Epic 1", "prompt": "Epic 1 prompt"}],
            "phases_per_epic": {"WS-01": phases},
            "what_this_proves": "proof",
            "explicitly_not_in_skeleton": [],
        },
        "split_warnings": [],
        "drift_diagnostics": diagnostics,
    }


class OrchestratorWs05Tests(unittest.TestCase):
    def _new_orchestrator(self) -> tuple[Orchestrator, str, tempfile.TemporaryDirectory]:
        data_dir = tempfile.TemporaryDirectory()
        storage = Storage(data_root=data_dir.name)
        interpreter = Interpreter(mode="stub")
        orchestrator = Orchestrator(storage, PassWorker(), interpreter)
        project_id = orchestrator.create_project(
            name="ws05",
            workspace_root=str(Path(data_dir.name).resolve()),
            root_prompt="Build system",
            root_context={},
        )
        return orchestrator, project_id, data_dir

    def test_build_parent_chain_prompts_excludes_root_and_truncates(self) -> None:
        orchestrator, _, data_dir = self._new_orchestrator()
        self.addCleanup(data_dir.cleanup)
        snapshot = {
            "tree_state": {
                "node_registry": [
                    {"id": "NODE_ROOT", "parent_id": None, "prompt": "root"},
                    {"id": "N1", "parent_id": "NODE_ROOT", "prompt": "p1"},
                    {"id": "N2", "parent_id": "N1", "prompt": "p2"},
                    {"id": "N3", "parent_id": "N2", "prompt": "p3"},
                    {"id": "N4", "parent_id": "N3", "prompt": "p4"},
                    {"id": "N5", "parent_id": "N4", "prompt": "p5"},
                    {"id": "N6", "parent_id": "N5", "prompt": "p6"},
                    {"id": "N7", "parent_id": "N6", "prompt": "p7"},
                    {"id": "N8", "parent_id": "N7", "prompt": "p8"},
                ]
            }
        }
        chain, depth, truncated = orchestrator._build_parent_chain_prompts(snapshot, "N8")
        self.assertEqual(depth, 7)
        self.assertTrue(truncated)
        self.assertEqual(chain[0], "p1")
        self.assertEqual(chain[-1], "p7")
        self.assertEqual(len(chain), 6)

    def test_ws_dynamic_phases_and_drift_diagnostics_overwrite(self) -> None:
        orchestrator, project_id, data_dir = self._new_orchestrator()
        self.addCleanup(data_dir.cleanup)

        first_diagnostics = {
            "total_attempts": 2,
            "drift_retry_count": 1,
            "last_failed_criteria": ["scope_containment"],
            "last_drift_reasons": ["reason-1"],
            "parent_chain_depth": 0,
            "parent_chain_truncated": False,
            "failure_stage": None,
        }
        second_diagnostics = {
            "total_attempts": 1,
            "drift_retry_count": 0,
            "last_failed_criteria": [],
            "last_drift_reasons": [],
            "parent_chain_depth": 0,
            "parent_chain_truncated": False,
            "failure_stage": None,
        }
        payloads = [
            _split_payload_with_phases(["A", "B", "C", "D", "E"], first_diagnostics),
            _split_payload_with_phases(["A", "B"], second_diagnostics),
        ]

        def _fake_split_node(task_context: dict[str, object], progress_callback: object = None) -> dict[str, object]:
            return payloads.pop(0)

        orchestrator.worker_adapter.split_node = _fake_split_node  # type: ignore[method-assign]

        first_split = orchestrator.split_node(project_id, "NODE_ROOT", "walking_skeleton")
        self.assertTrue(first_split["created_node_ids"])
        first_snapshot = orchestrator.get_snapshot(project_id)
        node_by_id = {
            node["id"]: node
            for node in first_snapshot["tree_state"]["node_registry"]
            if isinstance(node, dict) and node.get("id")
        }
        created_phase_nodes = [
            node_by_id[node_id]
            for node_id in first_split["created_node_ids"]
            if node_id in node_by_id and node_by_id[node_id].get("type") == "phase"
        ]
        created_keys = {
            (node.get("split_metadata") or {}).get("ws_identity", {}).get("phase")
            for node in created_phase_nodes
        }
        self.assertEqual(created_keys, {"A", "B", "C", "D", "E"})
        root_split_metadata = (node_by_id["NODE_ROOT"].get("split_metadata") or {})
        self.assertEqual(root_split_metadata.get("drift_diagnostics"), first_diagnostics)

        orchestrator.split_node(project_id, "NODE_ROOT", "walking_skeleton", confirmed=True)
        second_snapshot = orchestrator.get_snapshot(project_id)
        second_root = next(
            node
            for node in second_snapshot["tree_state"]["node_registry"]
            if node.get("id") == "NODE_ROOT"
        )
        second_metadata = second_root.get("split_metadata") or {}
        self.assertEqual(second_metadata.get("drift_diagnostics"), second_diagnostics)


if __name__ == "__main__":
    unittest.main()
