from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.migrations import NewerSchemaVersionError
from backend.storage import Storage


class MigrationTests(unittest.TestCase):
    def test_migration_failure_restores_and_emits_markers(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            project_id = storage.create_project(
                name="MigrationFail",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="x",
                why="y",
            )
            state_path = (
                Path(data_dir) / "users" / "local" / "projects" / project_id / "state.json"
            )
            snapshot = json.loads(state_path.read_text(encoding="utf-8"))
            snapshot["schema_version"] = "0"
            state_path.write_text(
                json.dumps(snapshot, ensure_ascii=True, indent=2), encoding="utf-8"
            )

            loaded = storage.load_snapshot(project_id)
            self.assertEqual(loaded["schema_version"], "0")

            backup_path = (
                Path(data_dir)
                / "users"
                / "local"
                / "projects"
                / project_id
                / "state.pre_migration.v0.bak.json"
            )
            self.assertTrue(backup_path.exists())

            events = storage.iter_audit_since(project_id, 0)
            event_types = [event.get("type") for event in events]
            self.assertIn("MIGRATION_FAILED", event_types)
            self.assertIn("MIGRATION_RESTORED", event_types)

    def test_newer_schema_raises_explicit_error(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            project_id = storage.create_project(
                name="MigrationNewer",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="x",
                why="y",
            )
            state_path = (
                Path(data_dir) / "users" / "local" / "projects" / project_id / "state.json"
            )
            snapshot = json.loads(state_path.read_text(encoding="utf-8"))
            snapshot["schema_version"] = "999"
            state_path.write_text(
                json.dumps(snapshot, ensure_ascii=True, indent=2), encoding="utf-8"
            )

            with self.assertRaises(NewerSchemaVersionError):
                storage.load_snapshot(project_id)

            with self.assertRaises(RuntimeError):
                storage.ensure_supported_schema_versions()


if __name__ == "__main__":
    unittest.main()
