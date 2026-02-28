from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.storage import Storage


class StorageRetentionTests(unittest.TestCase):
    def test_gate_run_retention_archives_old_completed_runs(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            project_id = storage.create_project(
                name="Retention",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="x",
                why="y",
            )
            snapshot = storage.load_snapshot(project_id)
            snapshot["gate_runs"] = [
                {
                    "run_id": f"run_{i}",
                    "idempotency_key": f"idem_{i}",
                    "node_id": "NODE_1",
                    "gate_id": "GATE_1",
                    "status": "PASS",
                    "created_at": f"2026-01-01T00:00:{i:02d}Z",
                    "updated_at": f"2026-01-01T00:00:{i:02d}Z",
                }
                for i in range(105)
            ]
            updated, archived_count = storage.apply_gate_run_retention(project_id, snapshot)
            self.assertEqual(archived_count, 5)
            self.assertEqual(len(updated["gate_runs"]), 100)


if __name__ == "__main__":
    unittest.main()

