from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from ..envelope import EnvelopeValidationError
from ..orchestrator import ConflictError, NotFoundError, SplitConflictError

router = APIRouter(prefix="/v1", tags=["projects"])


def _runner(request: Request):
    return request.app.state.runner


def _conflict_detail(exc: ConflictError) -> dict[str, Any]:
    return {
        "reason": exc.reason,
        "blocking_action": exc.blocking_action,
        "blocking_node_id": exc.blocking_node_id,
        "retry_hint": exc.retry_hint,
        "running_gate_id": exc.running_gate_id,
    }


@router.post("/projects")
def create_project(request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        root_context = payload.get("root_context")
        if root_context is not None and not isinstance(root_context, dict):
            raise HTTPException(status_code=400, detail="root_context must be an object")
        result = _runner(request).create_project(
            name=payload["name"],
            workspace_root=payload["workspace_root"],
            original_intent=payload.get("original_intent"),
            why=payload.get("why"),
            root_prompt=payload.get("root_prompt"),
            root_context=root_context,
        )
        return result.payload
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=f"Missing field: {exc}") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/projects")
def list_projects(request: Request) -> dict[str, Any]:
    return _runner(request).list_projects().payload


@router.get("/projects/{project_id}/snapshot")
def get_snapshot(project_id: str, request: Request) -> dict[str, Any]:
    try:
        return _runner(request).get_snapshot(project_id).payload
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{project_id}/nodes")
def create_node(project_id: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        result = _runner(request).create_node(
            project_id=project_id,
            parent_id=payload.get("parent_id"),
            node_type=payload.get("node_type", "task"),
            goal_parse=payload.get("goal_parse", {}),
            transition_type=payload.get("transition_type", "DEEPEN"),
            planning_mode=payload.get("planning_mode", "finish"),
        )
        return result.payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/projects/{project_id}/nodes/{node_id}")
def update_node(project_id: str, node_id: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        raise HTTPException(status_code=400, detail="prompt is required")
    try:
        result = _runner(request).update_node(project_id, node_id, prompt)
        return result.payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/nodes/{node_id}/split")
def split_node(project_id: str, node_id: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    mode = payload.get("mode")
    if not isinstance(mode, str):
        raise HTTPException(status_code=400, detail="mode is required")
    prompt_override = payload.get("prompt_override")
    if prompt_override is not None and not isinstance(prompt_override, str):
        raise HTTPException(status_code=400, detail="prompt_override must be a string")
    confirmed = payload.get("confirmed", False)
    if not isinstance(confirmed, bool):
        raise HTTPException(status_code=400, detail="confirmed must be boolean")
    try:
        result = _runner(request).split_node(
            project_id=project_id,
            node_id=node_id,
            mode=mode,
            prompt_override=prompt_override,
            confirmed=confirmed,
        )
        return result.payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except SplitConflictError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "reason": "resplit_blocked_running_descendant",
                "blocking_child_ids": exc.blocking_child_ids,
            },
        ) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/nodes/{node_id}/plan-gates")
def plan_gates(project_id: str, node_id: str, request: Request) -> dict[str, Any]:
    try:
        result = _runner(request).plan_gates(project_id, node_id)
        return result.payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/nodes/{node_id}/gates/{gate_id}/run")
def run_gate(
    project_id: str,
    node_id: str,
    gate_id: str,
    request: Request,
) -> dict[str, Any]:
    idempotency_key = request.headers.get("Idempotency-Key")
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="Idempotency-Key header is required")
    try:
        result = _runner(request).run_gate(
            project_id=project_id,
            node_id=node_id,
            gate_id=gate_id,
            idempotency_key=idempotency_key,
        )
        return result.payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except EnvelopeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/nodes/{node_id}/finish")
def finish_node(
    project_id: str,
    node_id: str,
    request: Request,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prompt_override = None if payload is None else payload.get("prompt_override")
    if prompt_override is not None and not isinstance(prompt_override, str):
        raise HTTPException(status_code=400, detail="prompt_override must be a string")
    try:
        result = _runner(request).finish_node(project_id, node_id, prompt_override)
        return result.payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except EnvelopeValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/nodes/{node_id}/close")
def close_node(project_id: str, node_id: str, request: Request) -> dict[str, Any]:
    try:
        return _runner(request).close_node(project_id, node_id).payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/actions/rollback")
def rollback(project_id: str, request: Request, payload: dict[str, Any]) -> dict[str, Any]:
    gate_id = payload.get("target_gate_id")
    if not gate_id:
        raise HTTPException(status_code=400, detail="target_gate_id is required")
    try:
        return _runner(request).rollback(project_id, gate_id).payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{project_id}/actions/reset")
def reset_project(project_id: str, request: Request) -> dict[str, Any]:
    try:
        return _runner(request).reset_project(project_id).payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except NotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/projects/{project_id}/versions")
def list_versions(project_id: str, request: Request) -> dict[str, Any]:
    try:
        return _runner(request).list_versions(project_id).payload
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/projects/{project_id}/versions/{version_id}/snapshot")
def get_version_snapshot(project_id: str, version_id: str, request: Request) -> dict[str, Any]:
    try:
        return _runner(request).get_version_snapshot(project_id, version_id).payload
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/projects/{project_id}/versions/{version_id}/restore")
def restore_version(project_id: str, version_id: str, request: Request) -> dict[str, Any]:
    try:
        return _runner(request).restore_version(project_id, version_id).payload
    except ConflictError as exc:
        raise HTTPException(status_code=409, detail=_conflict_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
