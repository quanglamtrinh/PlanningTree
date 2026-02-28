from __future__ import annotations

from typing import Any


def classify_status(status: str) -> str:
    if status == "PASS":
        return "apply_delta"
    if status == "FAIL":
        return "escalate_user"
    if status == "NEEDS_USER":
        return "pause_for_user"
    if status == "BLOCKED":
        return "classify_blocker"
    raise ValueError(f"Unsupported status: {status}")


def classify_blocker(context_delta: dict[str, Any]) -> str:
    facts = context_delta.get("facts", [])
    for fact in facts:
        if not isinstance(fact, dict):
            continue
        blocker_type = fact.get("blocker_type")
        if blocker_type in {"scope_violation", "external_dependency", "ambiguity"}:
            return blocker_type
    return "unknown"


def route_blocker(blocker_type: str, envelope: dict[str, Any]) -> dict[str, Any]:
    if blocker_type == "scope_violation":
        return {
            "action_taken": "needs_user_scope_decision",
            "retryable": False,
            "open_question": None,
            "message": "Scope fence violation needs user decision",
        }
    if blocker_type == "external_dependency":
        return {
            "action_taken": "retry_external_dependency",
            "retryable": True,
            "open_question": None,
            "message": "External dependency issue, runner may retry",
        }
    if blocker_type == "ambiguity":
        return {
            "action_taken": "pause_for_clarification",
            "retryable": False,
            "open_question": {
                "id": f"oq_{envelope.get('status', 'blocked').lower()}",
                "status": "open",
                "source": "worker_blocked_ambiguity",
                "details": (
                    envelope.get("messages_for_user", ["Worker reported ambiguity"])[0]
                    if envelope.get("messages_for_user")
                    else "Worker reported ambiguity"
                ),
            },
            "message": "Ambiguity detected, clarification required",
        }
    return {
        "action_taken": "needs_user_unknown_blocker",
        "retryable": False,
        "open_question": None,
        "message": "Unknown blocker requires user decision",
    }
