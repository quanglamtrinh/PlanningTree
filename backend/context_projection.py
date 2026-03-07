from __future__ import annotations

from pathlib import Path
from typing import Any


def _decision_relevant_to_node(decision: Any, node_id: str) -> bool:
    if not isinstance(decision, dict):
        return False
    if decision.get("node_id") == node_id:
        return True
    relevant_nodes = decision.get("relevant_node_ids", [])
    return isinstance(relevant_nodes, list) and node_id in relevant_nodes


def is_path_allowed(path_value: str, scope_fence: dict[str, Any]) -> bool:
    """
    Path-based scope fence helper.

    B4 intentionally keeps this limited to filesystem path filtering:
    - `allowed_paths`
    - `forbidden_paths`
    """
    abs_path = str(Path(path_value).expanduser().resolve())
    allowed_paths = [
        str(Path(item).expanduser().resolve())
        for item in scope_fence.get("allowed_paths", [])
    ]
    forbidden_paths = [
        str(Path(item).expanduser().resolve())
        for item in scope_fence.get("forbidden_paths", [])
    ]

    if allowed_paths and not any(abs_path.startswith(item) for item in allowed_paths):
        return False
    if any(abs_path.startswith(item) for item in forbidden_paths):
        return False
    return True


def project_task_context(
    snapshot: dict[str, Any],
    node_id: str,
    gate_id: str,
    transition_type: str,
) -> dict[str, Any]:
    """
    Build worker context for gate execution.

    Contract:
    - `mode` is `run_gate`
    - `gate_id` is the requested gate id
    """
    return _build_projected_context(
        snapshot=snapshot,
        node_id=node_id,
        transition_type=transition_type,
        mode="run_gate",
        gate_id=gate_id,
    )


def project_finish_task_context(
    snapshot: dict[str, Any],
    node_id: str,
    transition_type: str,
) -> dict[str, Any]:
    """
    Build worker context for direct finish-task execution.

    Contract:
    - `mode` is `finish_task`
    - `gate_id` is None because finish bypasses gate planning/execution
    """
    return _build_projected_context(
        snapshot=snapshot,
        node_id=node_id,
        transition_type=transition_type,
        mode="finish_task",
        gate_id=None,
    )


def project_planning_context(
    snapshot: dict[str, Any],
    node_id: str,
    transition_type: str,
) -> dict[str, Any]:
    """
    Build worker context for planning.

    Contract:
    - `mode` is `plan_gates`
    - `gate_id` is None
    """
    return _build_projected_context(
        snapshot=snapshot,
        node_id=node_id,
        transition_type=transition_type,
        mode="plan_gates",
        gate_id=None,
    )


def _node_index(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    registry = snapshot["tree_state"]["node_registry"]
    return {
        item["id"]: item
        for item in registry
        if isinstance(item, dict) and item.get("id")
    }


def _project_recent_facts(
    recent_facts: list[Any], node_id: str, transition_type: str
) -> list[Any]:
    if transition_type != "NEW_SCOPE":
        return recent_facts
    return [
        fact
        for fact in recent_facts
        if isinstance(fact, dict) and fact.get("node_id") == node_id
    ]


def _collect_prior_node_summaries(
    snapshot: dict[str, Any],
    node_by_id: dict[str, dict[str, Any]],
    node: dict[str, Any],
    node_id: str,
    transition_type: str,
) -> list[dict[str, Any]]:
    if transition_type != "NEW_SCOPE":
        return []

    summaries = snapshot["persistent_layer"].get("node_summaries", [])
    summaries_by_id = {
        item.get("summary_id"): item
        for item in summaries
        if isinstance(item, dict) and item.get("summary_id")
    }
    parent_id = node.get("parent_id")
    parent = node_by_id.get(parent_id) if parent_id else None
    siblings = parent.get("children_ids", []) if isinstance(parent, dict) else []

    prior_node_summaries: list[dict[str, Any]] = []
    for sibling_id in siblings:
        if sibling_id == node_id:
            continue
        sibling = node_by_id.get(sibling_id)
        if not isinstance(sibling, dict) or sibling.get("status") != "closed":
            continue
        summary_ref = sibling.get("node_summary_ref")
        if summary_ref and summary_ref in summaries_by_id:
            prior_node_summaries.append(summaries_by_id[summary_ref])
            continue
        prior_node_summaries.append(
            {
                "summary_id": f"synthetic_{sibling_id}",
                "node_id": sibling_id,
                "status": "closed",
                "goal_achieved": sibling.get("goal_parse", {}).get("what", ""),
                "is_synthetic": True,
            }
        )
    return prior_node_summaries


def _build_projected_context(
    snapshot: dict[str, Any],
    node_id: str,
    transition_type: str,
    mode: str,
    gate_id: str | None,
) -> dict[str, Any]:
    """
    Shared projector for `run_gate` and `plan_gates`.

    B4 semantics:
    - DEEPEN: carry full `recent_facts`, no sibling summaries.
    - NEW_SCOPE: keep only current node facts and include closed sibling summaries.
    - references are pass-through from node record.
    """
    node_by_id = _node_index(snapshot)
    node = node_by_id.get(node_id)
    if node is None:
        raise ValueError(f"Node {node_id} not found")

    decisions = snapshot["persistent_layer"].get("decisions", [])
    relevant_decisions = [
        decision for decision in decisions if _decision_relevant_to_node(decision, node_id)
    ]

    recent_facts = snapshot["working_layer"].get("recent_facts", [])
    projected_facts = _project_recent_facts(recent_facts, node_id, transition_type)

    blocking_questions = [
        question
        for question in snapshot["persistent_layer"].get("open_questions", [])
        if question.get("status", "open") == "open"
    ]

    prior_node_summaries = _collect_prior_node_summaries(
        snapshot=snapshot,
        node_by_id=node_by_id,
        node=node,
        node_id=node_id,
        transition_type=transition_type,
    )

    return {
        "original_intent": snapshot["persistent_layer"]["original_intent"],
        "node_goal_parse": node.get("goal_parse", {}),
        "current_scope_fence": snapshot["working_layer"].get("current_scope_fence", {}),
        "relevant_decisions": relevant_decisions,
        "blocking_open_questions": blocking_questions,
        "active_assumptions": snapshot["working_layer"].get("active_assumptions", []),
        "references": node.get("references", []),
        "node_id": node_id,
        "mode": mode,
        "gate_id": gate_id,
        "transition_type": transition_type,
        "recent_facts": projected_facts,
        "prior_node_summaries": prior_node_summaries,
    }
