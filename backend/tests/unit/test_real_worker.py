from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.codex_worker import RealCodexCliWorker


def _valid_envelope_payload() -> dict:
    return {
        "status": "PASS",
        "messages_for_user": [],
        "artifacts": [
            {
                "type": "summary",
                "ref": "stub://ok",
                "version": "v1",
                "quality": "stub",
            }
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


class RealCodexCliWorkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.worker = RealCodexCliWorker(codex_cmd="codex")

    def _context(self, artifact_targets: list[dict] | None = None) -> dict:
        return {
            "project_id": "proj_test",
            "node_id": "NODE_A",
            "gate_id": "GATE_01",
            "attempt_no": 1,
            "node_goal_parse": {"what": "Implement gate", "why": "test"},
            "current_scope_fence": {"allowed_paths": [], "forbidden_paths": []},
            "artifact_targets": artifact_targets or [],
        }

    def test_prompt_contains_required_sections(self) -> None:
        prompt = self.worker._build_run_gate_prompt(self._context())
        self.assertIn("Objective:", prompt)
        self.assertIn("Context:", prompt)
        self.assertIn("artifact_targets", prompt)
        self.assertIn("Output contract:", prompt)
        self.assertIn("Output exactly one JSON object", prompt)
        self.assertIn("Do not output markdown", prompt)

    @patch("backend.codex_worker.subprocess.run")
    def test_non_zero_with_valid_json_keeps_status_and_appends_cli_code(self, run_mock) -> None:
        payload = _valid_envelope_payload()
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=1,
            stdout=json.dumps(payload),
            stderr="",
        )
        envelope = self.worker.run(self._context())
        self.assertEqual(envelope["status"], "PASS")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(any(item.get("cli_return_code") == 1 for item in facts if isinstance(item, dict)))

    @patch("backend.codex_worker.subprocess.run")
    def test_status_alias_and_invalid_quality_drop(self, run_mock) -> None:
        payload = _valid_envelope_payload()
        payload["status"] = "SUCCESS"
        payload["artifacts"] = [
            {
                "type": "file",
                "ref": "tmp://artifact",
                "version": "v1",
                "quality": "draft",
            }
        ]
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        envelope = self.worker.run(self._context())
        self.assertEqual(envelope["status"], "PASS")
        self.assertTrue(any(item["quality"] == "stub" for item in envelope["artifacts"]))
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any("dropped_artifact_invalid_quality" in item for item in facts if isinstance(item, dict))
        )

    @patch("backend.codex_worker.subprocess.run")
    def test_invalid_json_maps_to_blocked_ambiguity(self, run_mock) -> None:
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout="not json",
            stderr="",
        )
        envelope = self.worker.run(self._context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(item.get("worker_error_code") == "invalid_json_output" for item in facts if isinstance(item, dict))
        )
        self.assertTrue(
            any(item.get("blocker_type") == "ambiguity" for item in facts if isinstance(item, dict))
        )

    @patch("backend.codex_worker.subprocess.run")
    def test_timeout_maps_to_blocked_external_dependency(self, run_mock) -> None:
        run_mock.side_effect = subprocess.TimeoutExpired(cmd="codex", timeout=120)
        envelope = self.worker.run(self._context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(item.get("blocker_type") == "external_dependency" for item in facts if isinstance(item, dict))
        )

    @patch("backend.codex_worker.subprocess.run")
    def test_cli_not_found_maps_to_blocked_unknown(self, run_mock) -> None:
        run_mock.side_effect = FileNotFoundError("missing codex")
        envelope = self.worker.run(self._context())
        self.assertEqual(envelope["status"], "BLOCKED")
        facts = envelope["context_delta"]["facts"]
        self.assertTrue(
            any(item.get("blocker_type") == "unknown" for item in facts if isinstance(item, dict))
        )

    @patch("backend.codex_worker.subprocess.run")
    def test_artifact_target_list_writes_file_and_attaches_ref(self, run_mock) -> None:
        payload = _valid_envelope_payload()
        payload["artifacts"] = []
        run_mock.return_value = subprocess.CompletedProcess(
            args=["codex", "exec", "x"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            artifact_path = Path(temp_dir) / "artifacts" / "NODE_A" / "GATE_01" / "attempt_1" / "demo.txt"
            envelope = self.worker.run(
                self._context(
                    artifact_targets=[
                        {
                            "artifact_id": "demo_txt",
                            "path": str(artifact_path),
                            "required": True,
                        }
                    ]
                )
            )
            self.assertTrue(artifact_path.exists())
            refs = [item.get("ref") for item in envelope["artifacts"] if isinstance(item, dict)]
            self.assertIn(str(artifact_path.resolve()), refs)


if __name__ == "__main__":
    unittest.main()
