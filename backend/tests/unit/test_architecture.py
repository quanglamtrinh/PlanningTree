from __future__ import annotations

import unittest
from pathlib import Path


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_orchestrator_has_no_transport_or_langgraph_imports(self) -> None:
        orchestrator_path = (
            Path(__file__).resolve().parents[2] / "orchestrator.py"
        )
        content = orchestrator_path.read_text(encoding="utf-8").lower()
        self.assertNotIn("import fastapi", content)
        self.assertNotIn("from fastapi", content)
        self.assertNotIn("langgraph", content)

    def test_production_backend_has_no_codex_exec_legacy_path(self) -> None:
        backend_root = Path(__file__).resolve().parents[2]
        for path in backend_root.rglob("*.py"):
            if "tests" in path.parts:
                continue
            content = path.read_text(encoding="utf-8").lower()
            self.assertNotIn("codex exec", content)
            self.assertNotIn("real_codex_cli", content)
            self.assertNotIn("deterministic_stub", content)


if __name__ == "__main__":
    unittest.main()
