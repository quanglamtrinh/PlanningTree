from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .codex_app_client import (
    CodexTransportError,
    CodexTransportNotFound,
    CodexTransportTimeout,
)
from .envelope import EnvelopeValidationError, validate_envelope
from .json_extract import extract_first_json_object
from .models import (
    ALLOWED_ARTIFACT_QUALITIES,
    ALLOWED_ARTIFACT_TYPES,
    ALLOWED_PATCH_TYPES,
    ALLOWED_ENVELOPE_STATUS,
)
from .models import new_id

if TYPE_CHECKING:
    from .codex_app_client import CodexAppClient


def _stable_seed(task_context: dict[str, Any]) -> str:
    goal_parse = task_context.get("node_goal_parse", {})
    impacted_node_ids = goal_parse.get("simulation_impacted_node_ids", [])
    if not isinstance(impacted_node_ids, list):
        impacted_node_ids = []
    canonical = {
        "goal_parse_what": goal_parse.get("what", ""),
        "node_id": task_context.get("node_id", ""),
        "gate_id": task_context.get("gate_id", ""),
        "simulation_patch_type": goal_parse.get("simulation_patch_type", ""),
        "simulation_impacted_node_ids": sorted(
            [item for item in impacted_node_ids if isinstance(item, str)]
        ),
        "simulation_latency_ms": goal_parse.get("simulation_latency_ms", 0),
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


class DeterministicStubWorker:
    def run(self, task_context: dict[str, Any]) -> dict[str, Any]:
        seed = _stable_seed(task_context)
        goal_parse = task_context.get("node_goal_parse", {})
        simulation_patch_type = str(goal_parse.get("simulation_patch_type", "")).lower()
        simulation_latency_ms_raw = goal_parse.get("simulation_latency_ms", 0)
        simulation_latency_ms = 0
        if isinstance(simulation_latency_ms_raw, int) and simulation_latency_ms_raw > 0:
            simulation_latency_ms = simulation_latency_ms_raw
        impacted_node_ids_raw = goal_parse.get("simulation_impacted_node_ids", [])
        impacted_node_ids = []
        if isinstance(impacted_node_ids_raw, list):
            impacted_node_ids = [
                item for item in impacted_node_ids_raw if isinstance(item, str) and item
            ]
        if simulation_latency_ms > 0:
            time.sleep(simulation_latency_ms / 1000)
        forced_status = (
            task_context.get("test_hint", {}).get("expected_status", "").upper()
        )
        status = forced_status if forced_status in {"PASS", "FAIL", "NEEDS_USER", "BLOCKED"} else "PASS"
        artifact_ref = f"stub://artifact/{seed[:16]}"

        patch_type = "clarification"
        details = "No contract changes from deterministic stub"
        if simulation_patch_type in {"breaking", "scope_shift", "tightening", "additive"}:
            patch_type = simulation_patch_type
            details = f"Deterministic stub simulation patch: {simulation_patch_type}"

        contract_patch: dict[str, Any] = {
            "patch_type": patch_type,
            "details": details,
        }
        if patch_type in {"breaking", "scope_shift"} and impacted_node_ids:
            contract_patch["impacted_node_ids"] = impacted_node_ids

        return {
            "status": status,
            "messages_for_user": [] if status == "PASS" else [f"Worker returned {status}"],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": artifact_ref,
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "contract_patch": contract_patch,
                "facts": [{"seed": seed[:16]}],
                "assumptions": [],
            },
            "metrics": {"latency_ms": max(1, simulation_latency_ms), "tokens": 0},
        }


class RealCodexCliWorker:
    def __init__(self, codex_cmd: str = "codex") -> None:
        self.codex_cmd = codex_cmd

    def _build_run_gate_prompt(self, task_context: dict[str, Any]) -> str:
        gate_context = {
            "project_id": task_context.get("project_id"),
            "node_id": task_context.get("node_id"),
            "gate_id": task_context.get("gate_id"),
            "attempt_no": task_context.get("attempt_no"),
            "goal_parse": task_context.get("node_goal_parse", {}),
            "scope_fence": task_context.get("current_scope_fence", {}),
            "artifact_targets": task_context.get("artifact_targets", []),
        }
        envelope_hint = {
            "status": "PASS|FAIL|NEEDS_USER|BLOCKED",
            "messages_for_user": ["..."],
            "artifacts": [
                {
                    "type": "file|contract|summary|test|diff",
                    "ref": "absolute/or/logical/path",
                    "version": "v1",
                    "quality": "mock|stub|real",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "contract_patch": {
                    "patch_type": "additive|clarification|tightening|breaking|scope_shift",
                    "details": "...",
                },
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 0},
        }
        return (
            "You are executing one workflow gate.\n"
            "Objective:\n"
            "- Execute gate work and produce a valid JSON envelope.\n"
            "- Create/update required artifact target files.\n"
            "Context:\n"
            f"{json.dumps(gate_context, ensure_ascii=True)}\n"
            "Output contract:\n"
            f"{json.dumps(envelope_hint, ensure_ascii=True)}\n"
            "Rules:\n"
            "- Output exactly one JSON object and nothing else.\n"
            "- Do not output markdown.\n"
            "- Do not output prose before or after JSON.\n"
        )

    def _sanitize_envelope(
        self,
        payload: dict[str, Any],
        run_ref: str,
    ) -> dict[str, Any]:
        sanitizer_facts: list[dict[str, Any]] = []

        status_alias = {
            "SUCCESS": "PASS",
            "SUCCEEDED": "PASS",
            "FAILED": "FAIL",
            "ERROR": "FAIL",
        }
        raw_status = str(payload.get("status", "")).strip().upper()
        if raw_status in ALLOWED_ENVELOPE_STATUS:
            status = raw_status
        elif raw_status in status_alias:
            status = status_alias[raw_status]
        else:
            status = "BLOCKED"
            sanitizer_facts.append(
                {
                    "sanitizer_invalid_status": True,
                    "received_status": raw_status,
                }
            )

        messages_for_user: list[str] = []
        raw_messages = payload.get("messages_for_user", [])
        if isinstance(raw_messages, list):
            messages_for_user = [item for item in raw_messages if isinstance(item, str)]
        elif isinstance(raw_messages, str) and raw_messages.strip():
            messages_for_user = [raw_messages.strip()]

        quality_alias = {
            "test": "stub",
            "prototype": "mock",
        }
        artifacts: list[dict[str, Any]] = []
        raw_artifacts = payload.get("artifacts", [])
        if not isinstance(raw_artifacts, list):
            sanitizer_facts.append({"sanitizer_invalid_artifacts_shape": True})
            raw_artifacts = []
        for item in raw_artifacts:
            if not isinstance(item, dict):
                sanitizer_facts.append({"dropped_artifact_non_object": True})
                continue
            artifact_type = item.get("type")
            artifact_ref = item.get("ref")
            artifact_version = item.get("version")
            quality = item.get("quality")

            if not isinstance(artifact_type, str) or artifact_type not in ALLOWED_ARTIFACT_TYPES:
                sanitizer_facts.append(
                    {"dropped_artifact_invalid_type": str(artifact_type)}
                )
                continue
            if not isinstance(artifact_ref, str) or not artifact_ref:
                sanitizer_facts.append({"dropped_artifact_invalid_ref": True})
                continue
            if not isinstance(artifact_version, str) or not artifact_version:
                artifact_version = "v1"

            normalized_quality: str | None = None
            if isinstance(quality, str):
                quality_normalized = quality.strip().lower()
                if quality_normalized in ALLOWED_ARTIFACT_QUALITIES:
                    normalized_quality = quality_normalized
                elif quality_normalized in quality_alias:
                    normalized_quality = quality_alias[quality_normalized]
                    sanitizer_facts.append(
                        {
                            "artifact_quality_alias_applied": {
                                "from": quality_normalized,
                                "to": normalized_quality,
                            }
                        }
                    )
            if normalized_quality is None:
                sanitizer_facts.append(
                    {"dropped_artifact_invalid_quality": str(quality)}
                )
                continue

            artifacts.append(
                {
                    "type": artifact_type,
                    "ref": artifact_ref,
                    "version": artifact_version,
                    "quality": normalized_quality,
                }
            )
        if not artifacts:
            artifacts.append(
                {
                    "type": "summary",
                    "ref": f"codex://sanitized/{run_ref}",
                    "version": "v1",
                    "quality": "stub",
                }
            )
            sanitizer_facts.append({"synthetic_artifact_added": True})

        raw_context_delta = payload.get("context_delta", {})
        if not isinstance(raw_context_delta, dict):
            raw_context_delta = {}
            sanitizer_facts.append({"sanitizer_invalid_context_delta_shape": True})
        context_delta: dict[str, Any] = {}
        for list_field in ["decisions", "adrs", "open_questions", "facts", "assumptions"]:
            value = raw_context_delta.get(list_field, [])
            if isinstance(value, list):
                context_delta[list_field] = list(value)
            else:
                context_delta[list_field] = []
                sanitizer_facts.append(
                    {"sanitizer_invalid_context_delta_field": list_field}
                )
        contract_patch = raw_context_delta.get("contract_patch")
        if isinstance(contract_patch, dict):
            patch_type = contract_patch.get("patch_type")
            details = contract_patch.get("details")
            if patch_type in ALLOWED_PATCH_TYPES and isinstance(details, str):
                context_delta["contract_patch"] = {
                    "patch_type": patch_type,
                    "details": details,
                }
            else:
                sanitizer_facts.append({"dropped_invalid_contract_patch": True})
        if sanitizer_facts:
            context_delta["facts"].extend(sanitizer_facts)

        metrics = payload.get("metrics", {})
        if not isinstance(metrics, dict):
            metrics = {}

        return {
            "status": status,
            "messages_for_user": messages_for_user,
            "artifacts": artifacts,
            "context_delta": context_delta,
            "metrics": metrics,
        }

    def _fallback_blocked(
        self,
        reason_code: str,
        message: str,
        latency_ms: int,
        blocker_type: str,
        run_ref: str,
    ) -> dict[str, Any]:
        return {
            "status": "BLOCKED",
            "messages_for_user": [message],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": f"codex://fallback/{run_ref}",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [
                    {"worker_error_code": reason_code},
                    {"blocker_type": blocker_type},
                ],
                "assumptions": [],
            },
            "metrics": {"latency_ms": latency_ms},
        }

    def _fallback_fail(
        self,
        reason_code: str,
        message: str,
        latency_ms: int,
        cli_return_code: int,
        run_ref: str,
    ) -> dict[str, Any]:
        return {
            "status": "FAIL",
            "messages_for_user": [message],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": f"codex://fail/{run_ref}",
                    "version": "v1",
                    "quality": "real",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [
                    {"worker_error_code": reason_code},
                    {"cli_return_code": cli_return_code},
                ],
                "assumptions": [],
            },
            "metrics": {"latency_ms": latency_ms},
        }

    def _is_auth_or_config_fatal(self, stderr: str, stdout: str) -> bool:
        combined = f"{stderr}\n{stdout}".lower()
        patterns = (
            "api key",
            "missing key",
            "authentication",
            "unauthorized",
            "forbidden",
            "not logged in",
            "invalid token",
            "access denied",
        )
        return any(pattern in combined for pattern in patterns)

    def _attach_required_artifacts(
        self,
        envelope: dict[str, Any],
        task_context: dict[str, Any],
        stdout_preview: str,
    ) -> None:
        targets = task_context.get("artifact_targets", [])
        if not isinstance(targets, list):
            return

        facts = envelope.setdefault("context_delta", {}).setdefault("facts", [])
        artifacts = envelope.setdefault("artifacts", [])
        existing_refs = {
            item.get("ref")
            for item in artifacts
            if isinstance(item, dict) and isinstance(item.get("ref"), str)
        }
        node_id = str(task_context.get("node_id", ""))
        gate_id = str(task_context.get("gate_id", ""))
        attempt_no = task_context.get("attempt_no")
        for target in targets:
            if not isinstance(target, dict):
                continue
            required = bool(target.get("required", False))
            path_value = target.get("path")
            if not isinstance(path_value, str) or not path_value:
                continue
            try:
                path_obj = Path(path_value)
                path_obj.parent.mkdir(parents=True, exist_ok=True)
                if required:
                    content = (
                        f"node={node_id}\n"
                        f"gate={gate_id}\n"
                        f"attempt={attempt_no}\n"
                        f"stdout_preview={stdout_preview[:400]}\n"
                    )
                    path_obj.write_text(content, encoding="utf-8")
                path_resolved = str(path_obj.resolve())
                if path_resolved not in existing_refs:
                    artifacts.append(
                        {
                            "type": "file",
                            "ref": path_resolved,
                            "version": "v1",
                            "quality": "real",
                        }
                    )
                    existing_refs.add(path_resolved)
            except Exception as exc:  # pragma: no cover - defensive path
                facts.append(
                    {
                        "artifact_target_write_failed": True,
                        "artifact_target_path": path_value,
                        "error": str(exc),
                    }
                )

    def run(self, task_context: dict[str, Any]) -> dict[str, Any]:
        prompt = self._build_run_gate_prompt(task_context)
        run_ref = new_id("rw")

        started_at = time.perf_counter()
        try:
            result = subprocess.run(
                [self.codex_cmd, "exec", prompt],
                capture_output=True,
                text=True,
                check=False,
                timeout=120,
            )
            latency_ms = int((time.perf_counter() - started_at) * 1000)
            parsed = extract_first_json_object(result.stdout or "")
            if parsed is not None:
                envelope = self._sanitize_envelope(parsed, run_ref=run_ref)
                if result.returncode != 0:
                    envelope.setdefault("context_delta", {}).setdefault("facts", []).append(
                        {"cli_return_code": result.returncode}
                    )
            else:
                stderr_excerpt = (result.stderr or "").strip()[:500]
                stdout_excerpt = (result.stdout or "").strip()[:500]
                if result.returncode != 0:
                    if self._is_auth_or_config_fatal(result.stderr or "", result.stdout or ""):
                        envelope = self._fallback_blocked(
                            reason_code="codex_auth_or_config_error",
                            message=f"Codex auth/config error: {stderr_excerpt or stdout_excerpt}",
                            latency_ms=latency_ms,
                            blocker_type="unknown",
                            run_ref=run_ref,
                        )
                    else:
                        envelope = self._fallback_fail(
                            reason_code="codex_cli_nonzero",
                            message=f"Codex CLI failed: {stderr_excerpt or stdout_excerpt}",
                            latency_ms=latency_ms,
                            cli_return_code=result.returncode,
                            run_ref=run_ref,
                        )
                else:
                    envelope = self._fallback_blocked(
                        reason_code="invalid_json_output",
                        message="Codex output was not valid JSON envelope",
                        latency_ms=latency_ms,
                        blocker_type="ambiguity",
                        run_ref=run_ref,
                    )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview=result.stdout or "",
            )
            envelope.setdefault("metrics", {})["latency_ms"] = latency_ms
            try:
                validate_envelope(envelope)
            except EnvelopeValidationError:
                envelope = self._fallback_blocked(
                    reason_code="invalid_envelope_schema",
                    message="Codex envelope failed schema validation",
                    latency_ms=latency_ms,
                    blocker_type="ambiguity",
                    run_ref=run_ref,
                )
                self._attach_required_artifacts(
                    envelope,
                    task_context=task_context,
                    stdout_preview=result.stdout or "",
                )
                validate_envelope(envelope)
            return envelope
        except FileNotFoundError as exc:
            envelope = self._fallback_blocked(
                reason_code="codex_cli_not_found",
                message=f"Codex CLI not found: {exc}",
                latency_ms=0,
                blocker_type="unknown",
                run_ref=run_ref,
            )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview="",
            )
            validate_envelope(envelope)
            return envelope
        except subprocess.TimeoutExpired:
            envelope = self._fallback_blocked(
                reason_code="codex_cli_timeout",
                message="Codex CLI execution timed out",
                latency_ms=120000,
                blocker_type="external_dependency",
                run_ref=run_ref,
            )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview="",
            )
            validate_envelope(envelope)
            return envelope


class CodexAppWorker(RealCodexCliWorker):
    """Gate executor that uses CodexAppClient instead of subprocess."""

    def __init__(self, client: CodexAppClient) -> None:
        super().__init__()
        self._client = client

    def run(self, task_context: dict[str, Any]) -> dict[str, Any]:
        prompt = self._build_run_gate_prompt(task_context)
        run_ref = new_id("rw")

        started_at = time.perf_counter()
        try:
            response = self._client.send_prompt(prompt, timeout_sec=120)
            latency_ms = int((time.perf_counter() - started_at) * 1000)
            stdout = response["stdout"]
            parsed = extract_first_json_object(stdout)
            if parsed is not None:
                envelope = self._sanitize_envelope(parsed, run_ref=run_ref)
            else:
                envelope = self._fallback_blocked(
                    reason_code="invalid_json_output",
                    message="Codex App Server output was not valid JSON envelope",
                    latency_ms=latency_ms,
                    blocker_type="ambiguity",
                    run_ref=run_ref,
                )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview=stdout,
            )
            envelope.setdefault("metrics", {})["latency_ms"] = latency_ms
            try:
                validate_envelope(envelope)
            except EnvelopeValidationError:
                envelope = self._fallback_blocked(
                    reason_code="invalid_envelope_schema",
                    message="Codex envelope failed schema validation",
                    latency_ms=latency_ms,
                    blocker_type="ambiguity",
                    run_ref=run_ref,
                )
                self._attach_required_artifacts(
                    envelope,
                    task_context=task_context,
                    stdout_preview=stdout,
                )
                validate_envelope(envelope)
            return envelope
        except CodexTransportTimeout:
            latency_ms = int((time.perf_counter() - started_at) * 1000)
            envelope = self._fallback_blocked(
                reason_code="codex_app_server_timeout",
                message="Codex App Server execution timed out",
                latency_ms=latency_ms,
                blocker_type="external_dependency",
                run_ref=run_ref,
            )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview="",
            )
            validate_envelope(envelope)
            return envelope
        except CodexTransportNotFound as exc:
            envelope = self._fallback_blocked(
                reason_code="codex_app_server_not_available",
                message=f"Codex App Server not available: {exc}",
                latency_ms=0,
                blocker_type="unknown",
                run_ref=run_ref,
            )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview="",
            )
            validate_envelope(envelope)
            return envelope
        except CodexTransportError as exc:
            latency_ms = int((time.perf_counter() - started_at) * 1000)
            envelope = self._fallback_blocked(
                reason_code="codex_app_server_error",
                message=f"Codex App Server error: {exc}",
                latency_ms=latency_ms,
                blocker_type="unknown",
                run_ref=run_ref,
            )
            self._attach_required_artifacts(
                envelope,
                task_context=task_context,
                stdout_preview="",
            )
            validate_envelope(envelope)
            return envelope
