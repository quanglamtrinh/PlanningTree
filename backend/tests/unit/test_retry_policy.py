from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from backend.interpreter import Interpreter
from backend.orchestrator import Orchestrator
from backend.storage import Storage
from backend.worker_adapter import WorkerAdapter


class RetryPolicyTests(unittest.TestCase):
    def test_should_retry_matrix(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, tempfile.TemporaryDirectory() as ws_dir:
            storage = Storage(data_root=data_dir)
            worker = WorkerAdapter(mode="deterministic_stub")
            interpreter = Interpreter(mode="stub")
            orchestrator = Orchestrator(storage, worker, interpreter)
            _ = storage.create_project(
                name="RetryPolicy",
                workspace_root=str(Path(ws_dir).resolve()),
                original_intent="x",
                why="y",
            )

            self.assertTrue(orchestrator.should_retry("FAIL", None))
            self.assertTrue(orchestrator.should_retry("BLOCKED", "external_dependency"))
            self.assertFalse(orchestrator.should_retry("BLOCKED", "ambiguity"))
            self.assertFalse(orchestrator.should_retry("BLOCKED", "scope_violation"))
            self.assertFalse(orchestrator.should_retry("PASS", None))


if __name__ == "__main__":
    unittest.main()
