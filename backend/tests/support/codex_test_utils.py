from __future__ import annotations

from pathlib import Path


def fake_codex_cmd() -> str:
    return str((Path(__file__).resolve().parent / "fake_codex_app_server.py").resolve())
