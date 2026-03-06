"""LangGraph StateGraph for the split-with-drift-retry flow.

Replaces the hand-rolled retry loop in WorkerAdapter._real_split_with_drift.
All heavy lifting still delegates to WorkerAdapter helper methods — this file
only wires the control flow.
"""
from __future__ import annotations

import functools
import time
from typing import TYPE_CHECKING, Any, Callable

from langgraph.graph import END, StateGraph
from typing_extensions import TypedDict

if TYPE_CHECKING:
    from .worker_adapter import WorkerAdapter


# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------


class SplitState(TypedDict, total=False):
    # Inputs (set before invocation)
    mode: str                                    # "walking_skeleton" | "slice"
    task_context: dict[str, Any]
    thread_id: str | None                        # codex conversation thread for continuity

    # Retry loop state
    attempt: int                                 # 1-indexed
    strictness: str                              # "standard" | "guided" | "strict"
    retry_feedback: dict[str, Any] | None

    # Pipeline intermediates
    raw_stdout: str
    parsed_generation: dict[str, Any] | None
    normalized_payload: dict[str, Any] | None
    drift_evaluation: dict[str, Any] | None

    # Accumulation
    warnings: list[dict[str, Any]]
    diagnostics: dict[str, Any]

    # Timing
    attempt_start_ms: float
    per_attempt_ms: list[float]

    # Terminal
    result: dict[str, Any] | None
    terminal: bool


# ---------------------------------------------------------------------------
# Strictness ladder
# ---------------------------------------------------------------------------

_STRICTNESS_ORDER = ["standard", "guided", "strict"]


# ---------------------------------------------------------------------------
# Node functions
# ---------------------------------------------------------------------------


def _node_generate(
    state: SplitState,
    *,
    adapter: WorkerAdapter,
    progress_callback: Callable[[str, int, str], None] | None,
) -> dict[str, Any]:
    mode = state["mode"]
    task_context = state["task_context"]
    attempt = state.get("attempt", 1)
    strictness = state.get("strictness", "standard")
    retry_feedback = state.get("retry_feedback")
    warnings = list(state.get("warnings", []))
    diagnostics = dict(state.get("diagnostics", {}))
    per_attempt_ms = list(state.get("per_attempt_ms", []))

    diagnostics["total_attempts"] = attempt
    attempt_start = time.perf_counter()

    _emit_progress(progress_callback, "generation", attempt, strictness)

    planner = adapter._split_planner()
    generation_prompt = planner.build_generation_prompt(
        mode=mode,
        task_context=task_context,
        strictness=strictness,
        retry_feedback=retry_feedback,
    )
    call = adapter._run_split_codex_call(generation_prompt, stage="split_generation", thread_id=state.get("thread_id"))

    # Track per-attempt timing
    elapsed = (time.perf_counter() - attempt_start) * 1000
    per_attempt_ms.append(elapsed)

    if not call.get("ok"):
        diagnostics["failure_stage"] = "generator"
        if call.get("warning"):
            warnings.append(call["warning"])
        # Build terminal fallback result
        result = adapter._fallback_split_response(
            mode=mode,
            task_context=task_context,
            split_source=call.get("split_source", "fallback_error"),
            split_warnings=warnings,
            drift_diagnostics=diagnostics,
        )
        return {
            "warnings": warnings,
            "diagnostics": diagnostics,
            "per_attempt_ms": per_attempt_ms,
            "result": result,
            "terminal": True,
        }

    new_thread_id = call.get("thread_id") or state.get("thread_id")
    return {
        "raw_stdout": call.get("stdout", ""),
        "thread_id": new_thread_id,
        "warnings": warnings,
        "diagnostics": diagnostics,
        "per_attempt_ms": per_attempt_ms,
        "terminal": False,
    }


def _node_parse_and_validate(
    state: SplitState,
    *,
    adapter: WorkerAdapter,
    progress_callback: Callable[[str, int, str], None] | None,
) -> dict[str, Any]:
    mode = state["mode"]
    task_context = state["task_context"]
    attempt = state.get("attempt", 1)
    strictness = state.get("strictness", "standard")
    warnings = list(state.get("warnings", []))
    diagnostics = dict(state.get("diagnostics", {}))
    per_attempt_ms = list(state.get("per_attempt_ms", []))

    _emit_progress(progress_callback, "parse_validate", attempt, strictness)

    planner = adapter._split_planner()
    parsed = planner.parse_generation_response(mode, state.get("raw_stdout", ""))
    if not isinstance(parsed, dict):
        diagnostics["failure_stage"] = "generator"
        warnings.append(
            adapter._warning(
                code="fallback_parse",
                message="Split generation output could not be parsed; deterministic fallback applied.",
                recoverable=True,
                action_hint="retry_real_split",
            )
        )
        result = adapter._fallback_split_response(
            mode=mode,
            task_context=task_context,
            split_source="fallback_parse",
            split_warnings=warnings,
            drift_diagnostics=diagnostics,
        )
        return {
            "warnings": warnings,
            "diagnostics": diagnostics,
            "per_attempt_ms": per_attempt_ms,
            "result": result,
            "terminal": True,
        }

    try:
        normalized = adapter._normalize_split_payload(mode, parsed)
        adapter._validate_mode_limits(mode, normalized)
    except ValueError:
        diagnostics["failure_stage"] = "generator"
        warnings.append(
            adapter._warning(
                code="fallback_schema",
                message="Split generation schema/limits are invalid; deterministic fallback applied.",
                recoverable=True,
                action_hint="retry_real_split",
            )
        )
        result = adapter._fallback_split_response(
            mode=mode,
            task_context=task_context,
            split_source="fallback_schema",
            split_warnings=warnings,
            drift_diagnostics=diagnostics,
        )
        return {
            "warnings": warnings,
            "diagnostics": diagnostics,
            "per_attempt_ms": per_attempt_ms,
            "result": result,
            "terminal": True,
        }

    return {
        "parsed_generation": parsed,
        "normalized_payload": normalized,
        "warnings": warnings,
        "diagnostics": diagnostics,
        "per_attempt_ms": per_attempt_ms,
        "terminal": False,
    }


def _node_drift_evaluate(
    state: SplitState,
    *,
    adapter: WorkerAdapter,
    progress_callback: Callable[[str, int, str], None] | None,
) -> dict[str, Any]:
    mode = state["mode"]
    task_context = state["task_context"]
    attempt = state.get("attempt", 1)
    strictness = state.get("strictness", "standard")
    warnings = list(state.get("warnings", []))
    diagnostics = dict(state.get("diagnostics", {}))
    per_attempt_ms = list(state.get("per_attempt_ms", []))
    normalized_payload = state.get("normalized_payload", {})

    _emit_progress(progress_callback, "drift_evaluation", attempt, strictness)

    drift_result = adapter._evaluate_split_drift(
        mode=mode,
        task_context=task_context,
        split_payload=normalized_payload,
        thread_id=state.get("thread_id"),
    )

    if not drift_result.get("ok"):
        diagnostics["failure_stage"] = drift_result.get("failure_stage")
        warnings.extend(adapter._normalize_split_warnings(drift_result.get("split_warnings", [])))
        result = adapter._fallback_split_response(
            mode=mode,
            task_context=task_context,
            split_source=str(drift_result.get("split_source", "fallback_parse")),
            split_warnings=warnings,
            drift_diagnostics=diagnostics,
        )
        return {
            "warnings": warnings,
            "diagnostics": diagnostics,
            "per_attempt_ms": per_attempt_ms,
            "drift_evaluation": None,
            "result": result,
            "terminal": True,
        }

    new_thread_id = drift_result.get("thread_id") or state.get("thread_id")
    return {
        "drift_evaluation": drift_result.get("evaluation"),
        "thread_id": new_thread_id,
        "warnings": warnings,
        "diagnostics": diagnostics,
        "per_attempt_ms": per_attempt_ms,
        "terminal": False,
    }


def _node_decide(
    state: SplitState,
    *,
    adapter: WorkerAdapter,
    progress_callback: Callable[[str, int, str], None] | None,
) -> dict[str, Any]:
    mode = state["mode"]
    task_context = state["task_context"]
    attempt = state.get("attempt", 1)
    strictness = state.get("strictness", "standard")
    warnings = list(state.get("warnings", []))
    diagnostics = dict(state.get("diagnostics", {}))
    per_attempt_ms = list(state.get("per_attempt_ms", []))
    evaluation = state.get("drift_evaluation") or {}
    normalized_payload = state.get("normalized_payload", {})

    is_drift = bool(evaluation.get("is_drift", False))

    if not is_drift:
        # Success
        diagnostics["drift_retry_count"] = max(0, attempt - 1)
        diagnostics["failure_stage"] = None
        thread_id = state.get("thread_id")
        if thread_id:
            diagnostics["thread_id"] = thread_id
        diagnostics["elapsed_ms"] = sum(per_attempt_ms)
        _emit_progress(progress_callback, "completed", attempt, strictness)
        result = {
            "split_source": "real",
            "split_result": normalized_payload,
            "split_warnings": warnings,
            "drift_diagnostics": diagnostics,
        }
        return {
            "result": result,
            "diagnostics": diagnostics,
            "per_attempt_ms": per_attempt_ms,
            "terminal": True,
        }

    # Drift detected
    diagnostics["last_failed_criteria"] = list(evaluation.get("failed_criteria", []))
    diagnostics["last_drift_reasons"] = list(evaluation.get("reasons", []))

    next_attempt = attempt + 1
    if next_attempt - 1 < len(_STRICTNESS_ORDER):
        # More retries available
        next_strictness = _STRICTNESS_ORDER[next_attempt - 1]
        warnings.append(
            adapter._warning(
                code=f"drift_detected_retry_{attempt}",
                message=f"Split drift detected; retrying with stricter prompt (attempt {next_attempt}).",
                recoverable=True,
                action_hint="retry_real_split",
            )
        )
        _emit_progress(progress_callback, "drift_detected", attempt, strictness)
        return {
            "attempt": next_attempt,
            "strictness": next_strictness,
            "retry_feedback": evaluation,
            "warnings": warnings,
            "diagnostics": diagnostics,
            "per_attempt_ms": per_attempt_ms,
            "terminal": False,
        }

    # Exhausted
    diagnostics["drift_retry_count"] = 2
    diagnostics["failure_stage"] = None
    thread_id = state.get("thread_id")
    if thread_id:
        diagnostics["thread_id"] = thread_id
    diagnostics["elapsed_ms"] = sum(per_attempt_ms)
    warnings.append(
        adapter._warning(
            code="fallback_drift_exhausted",
            message="Split drift persisted after retries; deterministic fallback applied.",
            recoverable=True,
            action_hint="edit_prompt_then_retry",
        )
    )
    result = adapter._fallback_split_response(
        mode=mode,
        task_context=task_context,
        split_source="fallback_drift_exhausted",
        split_warnings=warnings,
        drift_diagnostics=diagnostics,
    )
    return {
        "result": result,
        "diagnostics": diagnostics,
        "per_attempt_ms": per_attempt_ms,
        "terminal": True,
    }


# ---------------------------------------------------------------------------
# Routing helpers
# ---------------------------------------------------------------------------


def _should_continue(state: SplitState) -> str:
    if state.get("terminal"):
        return END
    return "continue"


def _after_decide(state: SplitState) -> str:
    if state.get("terminal"):
        return END
    return "generate"


# ---------------------------------------------------------------------------
# Progress helper
# ---------------------------------------------------------------------------


def _emit_progress(
    callback: Callable[[str, int, str], None] | None,
    stage: str,
    attempt: int,
    strictness: str,
) -> None:
    if callback is None:
        return
    try:
        callback(stage, attempt, strictness)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------


def build_split_graph(
    adapter: WorkerAdapter,
    progress_callback: Callable[[str, int, str], None] | None = None,
) -> StateGraph:
    """Build (but do not compile) the split StateGraph.

    The caller is responsible for calling `.compile(checkpointer=...)` and then
    `.invoke(initial_state, config=...)`.
    """
    graph = StateGraph(SplitState)

    generate = functools.partial(_node_generate, adapter=adapter, progress_callback=progress_callback)
    parse_and_validate = functools.partial(_node_parse_and_validate, adapter=adapter, progress_callback=progress_callback)
    drift_evaluate = functools.partial(_node_drift_evaluate, adapter=adapter, progress_callback=progress_callback)
    decide = functools.partial(_node_decide, adapter=adapter, progress_callback=progress_callback)

    graph.add_node("generate", generate)
    graph.add_node("parse_and_validate", parse_and_validate)
    graph.add_node("drift_evaluate", drift_evaluate)
    graph.add_node("decide", decide)

    graph.set_entry_point("generate")
    graph.add_conditional_edges(
        "generate",
        _should_continue,
        {"continue": "parse_and_validate", END: END},
    )
    graph.add_conditional_edges(
        "parse_and_validate",
        _should_continue,
        {"continue": "drift_evaluate", END: END},
    )
    graph.add_conditional_edges(
        "drift_evaluate",
        _should_continue,
        {"continue": "decide", END: END},
    )
    graph.add_conditional_edges(
        "decide",
        _after_decide,
        {"generate": "generate", END: END},
    )

    return graph
