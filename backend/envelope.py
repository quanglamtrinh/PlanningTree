from __future__ import annotations

from typing import Any

from .models import (
    ALLOWED_ARTIFACT_QUALITIES,
    ALLOWED_ARTIFACT_TYPES,
    ALLOWED_ENVELOPE_STATUS,
    ALLOWED_PATCH_TYPES,
)


class EnvelopeValidationError(ValueError):
    pass


def validate_envelope(envelope: dict[str, Any]) -> None:
    if not isinstance(envelope, dict):
        raise EnvelopeValidationError("Envelope must be an object")

    status = envelope.get("status")
    if status not in ALLOWED_ENVELOPE_STATUS:
        raise EnvelopeValidationError("Envelope status is invalid or missing")

    messages_for_user = envelope.get("messages_for_user", [])
    if not isinstance(messages_for_user, list) or not all(
        isinstance(item, str) for item in messages_for_user
    ):
        raise EnvelopeValidationError("messages_for_user must be a list of strings")

    artifacts = envelope.get("artifacts", [])
    if not isinstance(artifacts, list):
        raise EnvelopeValidationError("artifacts must be a list")
    for artifact in artifacts:
        if not isinstance(artifact, dict):
            raise EnvelopeValidationError("artifact item must be an object")
        artifact_type = artifact.get("type")
        if artifact_type not in ALLOWED_ARTIFACT_TYPES:
            raise EnvelopeValidationError("artifact.type is invalid")
        if not isinstance(artifact.get("ref"), str) or not artifact.get("ref"):
            raise EnvelopeValidationError("artifact.ref is required")
        if not isinstance(artifact.get("version"), str) or not artifact.get("version"):
            raise EnvelopeValidationError("artifact.version is required")
        quality = artifact.get("quality")
        if quality not in ALLOWED_ARTIFACT_QUALITIES:
            raise EnvelopeValidationError("artifact.quality is invalid or missing")

    context_delta = envelope.get("context_delta", {})
    if not isinstance(context_delta, dict):
        raise EnvelopeValidationError("context_delta must be an object")

    for list_field in ["decisions", "adrs", "open_questions", "facts", "assumptions"]:
        value = context_delta.get(list_field, [])
        if not isinstance(value, list):
            raise EnvelopeValidationError(f"context_delta.{list_field} must be a list")

    contract_patch = context_delta.get("contract_patch")
    if contract_patch is not None:
        if not isinstance(contract_patch, dict):
            raise EnvelopeValidationError("context_delta.contract_patch must be object")
        patch_type = contract_patch.get("patch_type")
        if patch_type not in ALLOWED_PATCH_TYPES:
            raise EnvelopeValidationError("contract_patch.patch_type is invalid")
        if not isinstance(contract_patch.get("details", ""), str):
            raise EnvelopeValidationError("contract_patch.details must be string")

    metrics = envelope.get("metrics", {})
    if not isinstance(metrics, dict):
        raise EnvelopeValidationError("metrics must be an object")

