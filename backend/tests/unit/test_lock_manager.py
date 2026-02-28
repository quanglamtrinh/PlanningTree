from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from backend.lock_manager import LockManager


class LockManagerTests(unittest.TestCase):
    def test_heartbeat_updates_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            projects_root = Path(tmp_dir)
            lock_manager = LockManager(lambda project_id: projects_root / project_id)
            project_id = "proj_lock_1"

            acquired, _, _ = lock_manager.acquire(project_id, "owner_1", "GATE_01")
            self.assertTrue(acquired)

            lock_path = projects_root / project_id / ".gate.lock"
            before = json.loads(lock_path.read_text(encoding="utf-8"))["heartbeat_ts"]
            time.sleep(0.01)
            self.assertTrue(lock_manager.heartbeat(project_id, "owner_1"))
            after = json.loads(lock_path.read_text(encoding="utf-8"))["heartbeat_ts"]
            self.assertGreater(after, before)

            lock_manager.release(project_id, "owner_1")

    def test_stale_lock_reclaim_returns_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            projects_root = Path(tmp_dir)
            lock_manager = LockManager(
                lambda project_id: projects_root / project_id,
                stale_timeout_seconds=0,
            )
            project_id = "proj_lock_2"

            acquired, _, _ = lock_manager.acquire(project_id, "owner_old", "GATE_A")
            self.assertTrue(acquired)
            time.sleep(0.01)

            acquired_new, _, reclaimed_info = lock_manager.acquire(
                project_id, "owner_new", "GATE_B"
            )
            self.assertTrue(acquired_new)
            self.assertIsNotNone(reclaimed_info)
            self.assertEqual(reclaimed_info["previous_owner"], "owner_old")
            self.assertEqual(reclaimed_info["previous_running_gate_id"], "GATE_A")
            self.assertGreaterEqual(float(reclaimed_info["stale_duration_seconds"]), 0.0)

            lock_manager.release(project_id, "owner_new")


if __name__ == "__main__":
    unittest.main()
