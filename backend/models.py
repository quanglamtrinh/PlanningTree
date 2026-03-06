from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, TypedDict
from uuid import uuid4
from datetime import datetime, timezone


SchemaVersion = Literal["1"]
EnvelopeStatus = Literal["PASS", "FAIL", "NEEDS_USER", "BLOCKED"]
PatchType = Literal[
    "additive", "clarification", "tightening", "breaking", "scope_shift"
]
TransitionType = Literal["DEEPEN", "NEW_SCOPE"]
PlanningMode = Literal["walking_skeleton", "slice", "finish"]


ALLOWED_ARTIFACT_TYPES = {"file", "contract", "summary", "test", "diff"}
ALLOWED_ARTIFACT_QUALITIES = {"mock", "stub", "real"}
ALLOWED_ENVELOPE_STATUS = {"PASS", "FAIL", "NEEDS_USER", "BLOCKED"}
ALLOWED_PATCH_TYPES = {
    "additive",
    "clarification",
    "tightening",
    "breaking",
    "scope_shift",
}
ALLOWED_EVENT_TYPES = {
    "NODE_CREATED",
    "NODE_UPDATED",
    "NODE_SUPERSEDED",
    "NODE_SPLIT",
    "NODE_STARTED",
    "GATE_STARTED",
    "GATE_RECORDED",
    "DELTA_APPLIED",
    "CONTRACT_VERSIONED",
    "DECISION_APPENDED",
    "NODE_CLOSED",
    "NODE_UNLOCKED",
    "NODE_AUTO_CLOSED",
    "VERSION_CREATED",
    "VERSION_RESTORED",
    "GATE_RUN_ARCHIVED",
    "BLOCKER_CLASSIFIED",
    "RETRY_ATTEMPT",
    "LOCK_RECLAIMED",
    "RECOVERED_FROM_TX",
    "AUDIT_RECONCILED",
    "MIGRATION_FAILED",
    "MIGRATION_RESTORED",
    "SIBLING_CONFLICT_DETECTED",
    "PLAN_INVALIDATED",
    "PLAN_RECONFIRMED",
    "NODE_SUMMARY_PROPAGATED",
    "SPLIT_PROGRESS",
}
CURRENT_SCHEMA_VERSION: SchemaVersion = "1"


class GoalParse(TypedDict, total=False):
    what: str
    why: str
    constraints: list[str]
    acceptance_criteria: list[str]
    out_of_scope: list[str]
    simulation_patch_type: str
    simulation_impacted_node_ids: list[str]
    simulation_latency_ms: int


class Artifact(TypedDict, total=False):
    type: str
    ref: str
    version: str
    quality: str


class ContractPatch(TypedDict, total=False):
    patch_type: PatchType
    details: str


class ContextDelta(TypedDict, total=False):
    decisions: list[Any]
    adrs: list[Any]
    open_questions: list[Any]
    contract_patch: ContractPatch
    facts: list[Any]
    assumptions: list[Any]


class Envelope(TypedDict, total=False):
    status: EnvelopeStatus
    messages_for_user: list[str]
    artifacts: list[Artifact]
    context_delta: ContextDelta
    metrics: dict[str, Any]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:10]}"


def resolve_abs_path(path_value: str) -> str:
    return str(Path(path_value).expanduser().resolve())
