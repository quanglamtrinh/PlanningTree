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


if __name__ == "__main__":
    unittest.main()

