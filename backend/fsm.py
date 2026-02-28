from __future__ import annotations


VALID_NODE_TRANSITIONS: dict[str, set[str]] = {
    "locked": {"draft"},
    "draft": {"planned", "running", "closed", "needs_replan"},
    "planned": {"running", "blocked", "closed", "needs_replan"},
    "running": {"planned", "blocked", "closed", "needs_replan"},
    "blocked": {"planned", "running", "closed", "needs_replan"},
    "needs_replan": {"planned", "closed"},
    "closed": set(),
}


def assert_node_transition(current_status: str, next_status: str) -> None:
    allowed = VALID_NODE_TRANSITIONS.get(current_status, set())
    if next_status not in allowed and current_status != next_status:
        raise ValueError(
            f"Invalid node transition: {current_status} -> {next_status}"
        )
