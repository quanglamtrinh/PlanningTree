from __future__ import annotations

from typing import Any


class Interpreter:
    def __init__(self, mode: str = "stub") -> None:
        self.mode = mode

    def render_gate_summary(
        self, gate_id: str, status: str, snapshot: dict[str, Any], audit_tail: list[dict[str, Any]]
    ) -> str:
        if self.mode == "stub":
            return f"Gate completed. {gate_id} status: {status}"

        unresolved = [
            item
            for item in snapshot["persistent_layer"].get("open_questions", [])
            if item.get("status", "open") == "open"
        ]
        return (
            f"Gate {gate_id} finished with status {status}. "
            f"Snapshot version={snapshot.get('snapshot_version')}, "
            f"open_questions={len(unresolved)}, audit_events={len(audit_tail)}."
        )

