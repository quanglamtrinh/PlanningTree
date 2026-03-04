from __future__ import annotations

import re
import subprocess
from typing import Any, Protocol

from .codex_planner import RealCodexPlanner
from .codex_worker import DeterministicStubWorker, RealCodexCliWorker
from .split_planner import RealSplitPlanner


class _RunWorker(Protocol):
    def run(self, task_context: dict[str, Any]) -> dict[str, Any]: ...


class WorkerAdapter:
    ALLOWED_PLANNING_SOURCES = {
        "deterministic_config",
        "real",
        "legacy_fallback",
        "fallback_parse_error",
        "fallback_exec_error",
        "fallback_schema_error",
    }
    ALLOWED_SPLIT_SOURCES = {
        "real",
        "deterministic_config",
        "fallback_timeout",
        "fallback_parse",
        "fallback_schema",
        "fallback_error",
        "fallback_drift_exhausted",
    }
    ALLOWED_PHASE_C_HARDENING = {
        "retry/backoff",
        "error paths",
        "observability",
        "idempotency basics",
        "basic failure recovery",
    }
    PHASE_KEYS = ["A", "B", "C", "D", "E"]

    def __init__(
        self,
        mode: str = "real_codex_cli",
        plan_source: str = "deterministic",
        plan_timeout_sec: int = 60,
        split_source: str = "real",
        split_timeout_sec: int = 60,
        split_soft_ws_epics: int = 3,
        split_soft_slice_subtasks: int = 5,
        split_hard_limit: int = 12,
        codex_cmd: str = "codex",
        worker_override: Any | None = None,
        planner_override: Any | None = None,
        split_planner_override: Any | None = None,
    ) -> None:
        self.mode = self._normalize_mode(mode)
        self.plan_source = self._normalize_plan_source(plan_source)
        self.plan_timeout_sec = max(1, int(plan_timeout_sec))
        self.split_source = self._normalize_split_source(split_source)
        self.split_timeout_sec = max(1, int(split_timeout_sec))
        self.codex_cmd = codex_cmd
        self.split_soft_ws_epics = max(1, int(split_soft_ws_epics))
        self.split_soft_slice_subtasks = max(1, int(split_soft_slice_subtasks))
        self.split_hard_limit = max(2, int(split_hard_limit))
        self._worker_override = worker_override
        self._planner_override = planner_override
        self._split_planner_override = split_planner_override
        self.real_worker = RealCodexCliWorker(codex_cmd=codex_cmd)
        self.stub_worker = DeterministicStubWorker()
        self.real_planner = RealCodexPlanner(
            codex_cmd=codex_cmd,
            timeout_sec=self.plan_timeout_sec,
        )
        self.real_split_planner = RealSplitPlanner(
            codex_cmd=codex_cmd,
            timeout_sec=self.split_timeout_sec,
            ws_soft_cap=self.split_soft_ws_epics,
            slice_soft_cap=self.split_soft_slice_subtasks,
            hard_limit=self.split_hard_limit,
        )

    def _normalize_mode(self, mode: str) -> str:
        value = str(mode or "").strip().lower()
        if value in {"stub", "deterministic_stub"}:
            return "deterministic_stub"
        if value in {"real", "real_codex_cli"}:
            return "real_codex_cli"
        return "real_codex_cli"

    def _normalize_plan_source(self, plan_source: str) -> str:
        value = str(plan_source or "").strip().lower()
        if value in {"real", "deterministic"}:
            return value
        return "deterministic"

    def _normalize_split_source(self, split_source: str) -> str:
        value = str(split_source or "").strip().lower()
        if value in {"real", "deterministic"}:
            return value
        return "real"

    def _worker(self) -> Any:
        if self._worker_override is not None:
            return self._worker_override
        if self.mode == "deterministic_stub":
            return self.stub_worker
        return self.real_worker

    def _planner(self) -> Any:
        if self._planner_override is not None:
            return self._planner_override
        return self.real_planner

    def _split_planner(self) -> Any:
        if self._split_planner_override is not None:
            return self._split_planner_override
        return self.real_split_planner

    def _default_gate_title(self, task_context: dict[str, Any]) -> str:
        goal_parse = task_context.get("node_goal_parse", {})
        title = "Implement current task slice"
        if isinstance(goal_parse, dict) and isinstance(goal_parse.get("what"), str):
            candidate = goal_parse["what"].strip()
            if candidate:
                title = candidate[:120]
        return title

    def _deterministic_gate_plan(self, task_context: dict[str, Any]) -> list[dict[str, str]]:
        title = self._default_gate_title(task_context)
        return [
            {
                "gate_id": "GATE_01",
                "title": title,
                "status": "planned",
            }
        ]

    def _deterministic_plan_result(
        self,
        task_context: dict[str, Any],
        planning_source: str,
        warnings: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "gate_plan": self._deterministic_gate_plan(task_context),
            "planning_source": planning_source,
            "planning_warnings": list(warnings or []),
        }

    def _normalize_gate_plan_response(
        self,
        payload: Any,
        task_context: dict[str, Any],
        default_source: str,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise TypeError("Worker plan_gates() must return an object")
        gate_plan = payload.get("gate_plan", [])
        if not isinstance(gate_plan, list):
            raise TypeError("plan_gates().gate_plan must be a list")

        warnings: list[str] = []
        raw_warnings = payload.get("planning_warnings", [])
        if isinstance(raw_warnings, list):
            warnings.extend([item for item in raw_warnings if isinstance(item, str)])

        if len(gate_plan) > 1:
            warnings.append("real_plan_truncated_to_one_gate")
        if not gate_plan:
            warnings.append("real_plan_empty_gate_plan")
            return self._deterministic_plan_result(
                task_context,
                planning_source="fallback_schema_error",
                warnings=warnings,
            )

        first_gate = gate_plan[0]
        if not isinstance(first_gate, dict):
            warnings.append("real_plan_invalid_gate_item")
            return self._deterministic_plan_result(
                task_context,
                planning_source="fallback_schema_error",
                warnings=warnings,
            )

        title = first_gate.get("title")
        if not isinstance(title, str) or not title.strip():
            title = self._default_gate_title(task_context)
            warnings.append("real_plan_title_normalized")
        else:
            title = title.strip()[:120]

        gate_id = first_gate.get("gate_id")
        if not isinstance(gate_id, str) or gate_id != "GATE_01":
            warnings.append("real_plan_gate_id_normalized")

        status = first_gate.get("status")
        if not isinstance(status, str) or status.lower() != "planned":
            warnings.append("real_plan_status_normalized")

        planning_source = payload.get("planning_source", default_source)
        if planning_source not in self.ALLOWED_PLANNING_SOURCES:
            planning_source = default_source
            warnings.append("planning_source_normalized")

        return {
            "gate_plan": [{"gate_id": "GATE_01", "title": title, "status": "planned"}],
            "planning_source": planning_source,
            "planning_warnings": warnings,
        }

    def plan_gates(self, task_context: dict[str, Any]) -> dict[str, Any]:
        if self.mode == "deterministic_stub":
            warnings: list[str] = []
            if self.plan_source == "real":
                warnings.append("plan_source_real_overridden_by_stub_mode")
            return self._deterministic_plan_result(
                task_context,
                planning_source="deterministic_config",
                warnings=warnings,
            )

        if self.plan_source != "real":
            return self._deterministic_plan_result(
                task_context,
                planning_source="deterministic_config",
            )

        if self._worker_override is not None:
            method = getattr(self._worker_override, "plan_gates", None)
            if callable(method):
                return self._normalize_gate_plan_response(
                    method(task_context),
                    task_context=task_context,
                    default_source="real",
                )
            return self._deterministic_plan_result(
                task_context,
                planning_source="legacy_fallback",
                warnings=["worker_missing_plan_gates_method"],
            )

        planner_result = self._planner().plan(task_context)
        if not isinstance(planner_result, dict):
            return self._deterministic_plan_result(
                task_context,
                planning_source="fallback_exec_error",
                warnings=["real_planner_invalid_response"],
            )

        ok = bool(planner_result.get("ok"))
        if not ok:
            source = planner_result.get("planning_source", "fallback_exec_error")
            warnings = planner_result.get("planning_warnings", [])
            if not isinstance(warnings, list):
                warnings = []
            warnings = [item for item in warnings if isinstance(item, str)]
            if source not in self.ALLOWED_PLANNING_SOURCES:
                source = "fallback_exec_error"
                warnings.append("planning_source_normalized")
            return self._deterministic_plan_result(
                task_context,
                planning_source=str(source),
                warnings=warnings,
            )

        return self._normalize_gate_plan_response(
            planner_result,
            task_context=task_context,
            default_source="real",
        )

    def _warning(
        self,
        code: str,
        message: str,
        recoverable: bool,
        action_hint: str,
    ) -> dict[str, Any]:
        return {
            "code": code,
            "message": message,
            "recoverable": recoverable,
            "action_hint": action_hint,
        }

    def _extract_prompt_tokens(self, prompt: str) -> list[str]:
        lines = [line.strip(" -*\t") for line in str(prompt).splitlines() if line.strip()]
        candidate_lines = [line for line in lines if len(line) > 8]
        if candidate_lines:
            return candidate_lines[: self.split_hard_limit]
        chunks = re.split(r"[.;]", str(prompt))
        return [item.strip() for item in chunks if item.strip()][: self.split_hard_limit]

    def _deterministic_split_result(self, mode: str, task_context: dict[str, Any]) -> dict[str, Any]:
        prompt = str(task_context.get("current_node_prompt", "")).strip() or "Current task"
        if mode == "walking_skeleton":
            split_result = {
                "simplified_scope": f"Deterministic fallback skeleton for: {prompt[:120]}",
                "epics": [
                    {
                        "epic_id": "WS-01",
                        "title": "Core end-to-end journey",
                        "prompt": f"Prove core end-to-end journey for: {prompt[:180]}",
                    },
                    {
                        "epic_id": "WS-02",
                        "title": "Extended journey",
                        "prompt": f"Prove secondary journey and edge interaction for: {prompt[:180]}",
                    },
                ],
                "phases_per_epic": {
                    "WS-01": {
                        "A": {
                            "prompt": f"Build fake/stub core end-to-end flow for: {prompt[:180]}",
                            "definition_of_done": "UI state + contract + test (stub) are present.",
                        },
                        "B": {
                            "prompt": f"Replace core stubs with real wiring for: {prompt[:180]}",
                            "definition_of_done": "Real dependencies are connected and validated.",
                        },
                        "C": {
                            "prompt": f"Harden core reliability and observability for: {prompt[:180]}",
                            "definition_of_done": "Error paths and stability checks pass.",
                        },
                    },
                    "WS-02": {
                        "A": {
                            "prompt": f"Build fake/stub extended flow for: {prompt[:180]}",
                            "definition_of_done": "Extended flow is wired with stubs and testable.",
                        },
                        "B": {
                            "prompt": f"Connect extended flow to real integrations for: {prompt[:180]}",
                            "definition_of_done": "Extended dependencies are connected.",
                        },
                        "C": {
                            "prompt": f"Harden extended flow reliability for: {prompt[:180]}",
                            "definition_of_done": "Error paths and stability checks pass.",
                        },
                    }
                },
                "what_this_proves": "System communicates end-to-end through phased depth.",
                "explicitly_not_in_skeleton": [
                    "deep performance tuning",
                    "non-critical edge cases",
                ],
            }
            return {"split_result": split_result}

        tokens = self._extract_prompt_tokens(prompt)
        if not tokens:
            tokens = [prompt]

        first_token = tokens[0]
        second_token = tokens[1] if len(tokens) > 1 else f"Finalize and verify: {prompt}"
        subtasks: list[dict[str, Any]] = [
            {
                "order": 1,
                "prompt": f"Subtask 1: {first_token}",
                "risk_reason": "Reduce uncertainty before downstream implementation",
                "what_unblocks": "Enables the next sequential subtask",
            },
            {
                "order": 2,
                "prompt": f"Subtask 2: {second_token}",
                "risk_reason": "Lock execution path after initial uncertainty is reduced",
                "what_unblocks": "Enables completion and validation of this slice",
            },
        ]
        split_result = {
            "subtasks": subtasks,
            "what_this_slice_enables": "Predictable sequential execution with progressive context.",
        }
        return {"split_result": split_result}

    def _normalize_split_warnings(self, warnings: Any) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        if not isinstance(warnings, list):
            return normalized
        for item in warnings:
            if isinstance(item, dict):
                code = str(item.get("code", "")).strip()
                if not code:
                    continue
                normalized.append(
                    self._warning(
                        code=code,
                        message=str(item.get("message", code)).strip() or code,
                        recoverable=bool(item.get("recoverable", True)),
                        action_hint=str(item.get("action_hint", "retry_real_split")).strip()
                        or "retry_real_split",
                    )
                )
            elif isinstance(item, str) and item.strip():
                normalized.append(
                    self._warning(
                        code=item.strip(),
                        message=item.strip(),
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                )
        return normalized

    # split pipeline helpers are defined below.
    def _normalize_ws_phase(self, phase_info: Any) -> dict[str, Any] | None:
        if not isinstance(phase_info, dict):
            return None
        prompt = str(phase_info.get("prompt", "")).strip()
        if not prompt:
            return None
        normalized_phase: dict[str, Any] = {
            "prompt": prompt,
            "definition_of_done": str(phase_info.get("definition_of_done", "")).strip(),
        }
        hardening = phase_info.get("hardening")
        if hardening is not None:
            if not isinstance(hardening, list):
                raise ValueError("walking_skeleton phase hardening must be list")
            normalized_hardening: list[str] = []
            for item in hardening:
                if not isinstance(item, str):
                    raise ValueError("walking_skeleton phase hardening contains non-string item")
                normalized_item = item.strip()
                if not normalized_item:
                    continue
                if normalized_item not in self.ALLOWED_PHASE_C_HARDENING:
                    raise ValueError(
                        f"walking_skeleton phase hardening has unsupported item: {normalized_item}"
                    )
                normalized_hardening.append(normalized_item)
            if normalized_hardening:
                normalized_phase["hardening"] = normalized_hardening
        return normalized_phase

    def _phase_list_from_payload(
        self,
        epic: dict[str, Any],
        phases_raw: dict[str, Any],
        epic_id: str,
    ) -> list[dict[str, Any]]:
        if isinstance(epic.get("phases"), list):
            candidates = epic.get("phases", [])
        else:
            legacy_entry = phases_raw.get(epic_id)
            if isinstance(legacy_entry, list):
                candidates = legacy_entry
            elif isinstance(legacy_entry, dict):
                ordered_keys = [key for key in self.PHASE_KEYS if key in legacy_entry]
                ordered_keys.extend(
                    key
                    for key in legacy_entry.keys()
                    if isinstance(key, str) and key not in ordered_keys
                )
                candidates = [legacy_entry.get(key) for key in ordered_keys]
            else:
                candidates = []

        normalized: list[dict[str, Any]] = []
        for item in candidates:
            phase = self._normalize_ws_phase(item)
            if phase is not None:
                normalized.append(phase)
        return normalized

    def _normalize_ws_result(self, payload: dict[str, Any]) -> dict[str, Any]:
        simplified_scope = str(payload.get("simplified_scope", "")).strip()
        if not simplified_scope:
            raise ValueError("walking_skeleton.simplified_scope is required")
        epics_raw = payload.get("epics")
        if not isinstance(epics_raw, list) or not epics_raw:
            raise ValueError("walking_skeleton.epics must be a non-empty list")
        phases_raw = payload.get("phases_per_epic")
        if not isinstance(phases_raw, dict):
            phases_raw = {}

        normalized_epics: list[dict[str, Any]] = []
        normalized_phases: dict[str, dict[str, Any]] = {}
        for idx, epic_item in enumerate(epics_raw, start=1):
            if not isinstance(epic_item, dict):
                continue
            epic_id = str(epic_item.get("epic_id", "")).strip() or f"WS-{idx:02d}"
            title = str(epic_item.get("title", "")).strip() or epic_id
            prompt = str(epic_item.get("prompt", "")).strip() or title
            if not prompt:
                raise ValueError("walking_skeleton epic prompt must be non-empty")

            phase_list = self._phase_list_from_payload(epic_item, phases_raw, epic_id)
            phase_map: dict[str, Any] = {}
            for phase_index, phase in enumerate(phase_list, start=1):
                key = (
                    self.PHASE_KEYS[phase_index - 1]
                    if phase_index - 1 < len(self.PHASE_KEYS)
                    else f"EXTRA_{phase_index}"
                )
                phase_map[key] = phase
            normalized_epics.append({"epic_id": epic_id, "title": title, "prompt": prompt})
            normalized_phases[epic_id] = phase_map

        if not normalized_epics:
            raise ValueError("walking_skeleton requires at least one valid epic")
        not_in_scope = payload.get("explicitly_not_in_skeleton", [])
        if not isinstance(not_in_scope, list):
            not_in_scope = []
        return {
            "simplified_scope": simplified_scope,
            "epics": normalized_epics,
            "phases_per_epic": normalized_phases,
            "what_this_proves": str(payload.get("what_this_proves", "")).strip(),
            "explicitly_not_in_skeleton": [
                str(item).strip()
                for item in not_in_scope
                if isinstance(item, str) and item.strip()
            ],
        }

    def _normalize_slice_result(self, payload: dict[str, Any]) -> dict[str, Any]:
        subtasks_raw = payload.get("subtasks")
        if not isinstance(subtasks_raw, list) or not subtasks_raw:
            raise ValueError("slice.subtasks must be a non-empty list")
        normalized_subtasks: list[dict[str, Any]] = []
        for item in subtasks_raw:
            if not isinstance(item, dict):
                continue
            prompt = str(item.get("prompt", "")).strip()
            if not prompt:
                continue
            order_raw = item.get("order", len(normalized_subtasks) + 1)
            try:
                order = int(order_raw)
            except Exception:
                order = len(normalized_subtasks) + 1
            normalized_subtasks.append(
                {
                    "order": order,
                    "prompt": prompt,
                    "risk_reason": str(item.get("risk_reason", "")).strip(),
                    "what_unblocks": str(item.get("what_unblocks", "")).strip(),
                }
            )
        if not normalized_subtasks:
            raise ValueError("slice.subtasks has no valid prompt entries")
        normalized_subtasks = sorted(normalized_subtasks, key=lambda item: item["order"])
        for idx, item in enumerate(normalized_subtasks, start=1):
            item["order"] = idx
        return {
            "subtasks": normalized_subtasks,
            "what_this_slice_enables": str(payload.get("what_this_slice_enables", "")).strip(),
        }

    def _normalize_split_payload(self, mode: str, payload: dict[str, Any]) -> dict[str, Any]:
        if mode == "walking_skeleton":
            return self._normalize_ws_result(payload)
        return self._normalize_slice_result(payload)

    def _validate_mode_limits(self, mode: str, normalized_payload: dict[str, Any]) -> None:
        if mode == "walking_skeleton":
            epics = normalized_payload.get("epics", [])
            if not isinstance(epics, list) or not (1 <= len(epics) <= 3):
                raise ValueError("walking_skeleton epics must be within 1..3")
            phases_per_epic = normalized_payload.get("phases_per_epic", {})
            if not isinstance(phases_per_epic, dict):
                raise ValueError("walking_skeleton phases_per_epic must be an object")
            for epic in epics:
                if not isinstance(epic, dict):
                    raise ValueError("walking_skeleton epic item must be object")
                epic_id = str(epic.get("epic_id", "")).strip()
                if not epic_id:
                    raise ValueError("walking_skeleton epic_id must be non-empty")
                phase_set = phases_per_epic.get(epic_id)
                if not isinstance(phase_set, dict):
                    raise ValueError(f"walking_skeleton phases missing for {epic_id}")
                if any(key not in self.PHASE_KEYS for key in phase_set.keys()):
                    raise ValueError(f"walking_skeleton phases for {epic_id} contain unsupported keys")
                if not (2 <= len(phase_set) <= 5):
                    raise ValueError(f"walking_skeleton phases count for {epic_id} must be within 2..5")
        else:
            subtasks = normalized_payload.get("subtasks", [])
            if not isinstance(subtasks, list) or not (2 <= len(subtasks) <= 10):
                raise ValueError("slice subtasks must be within 2..10")

    def _run_split_codex_call(self, prompt: str, stage: str) -> dict[str, Any]:
        try:
            result = subprocess.run(
                [self.codex_cmd, "exec", prompt],
                capture_output=True,
                text=True,
                check=False,
                timeout=self.split_timeout_sec,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "split_source": "fallback_timeout",
                "warning": self._warning(
                    code="fallback_timeout",
                    message=f"{stage} timed out; deterministic fallback applied.",
                    recoverable=True,
                    action_hint="retry_real_split",
                ),
            }
        except FileNotFoundError:
            return {
                "ok": False,
                "split_source": "fallback_error",
                "warning": self._warning(
                    code="fallback_error",
                    message=f"{stage} failed because Codex CLI was not found.",
                    recoverable=False,
                    action_hint="edit_prompt_then_retry",
                ),
            }
        except Exception:
            return {
                "ok": False,
                "split_source": "fallback_error",
                "warning": self._warning(
                    code="fallback_error",
                    message=f"{stage} failed due to unexpected split execution error.",
                    recoverable=True,
                    action_hint="retry_real_split",
                ),
            }
        return {"ok": True, "stdout": result.stdout or "", "returncode": result.returncode}

    def _evaluate_split_drift(
        self,
        mode: str,
        task_context: dict[str, Any],
        split_payload: dict[str, Any],
    ) -> dict[str, Any]:
        planner = self._split_planner()
        prompt = planner.build_drift_evaluation_prompt(
            mode=mode,
            task_context=task_context,
            split_payload=split_payload,
        )
        call = self._run_split_codex_call(prompt, stage="drift_evaluation")
        if not call.get("ok"):
            return {
                "ok": False,
                "split_source": call["split_source"],
                "failure_stage": "judge",
                "split_warnings": [call["warning"]] if call.get("warning") else [],
            }
        parsed = planner.parse_drift_evaluation_response(call.get("stdout", ""))
        if parsed is None:
            return {
                "ok": False,
                "split_source": "fallback_parse",
                "failure_stage": "judge",
                "split_warnings": [
                    self._warning(
                        code="fallback_parse",
                        message="Drift evaluation output could not be parsed; deterministic fallback applied.",
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                ],
            }
        if not planner.validate_drift_evaluation_schema(parsed):
            return {
                "ok": False,
                "split_source": "fallback_parse",
                "failure_stage": "judge",
                "split_warnings": [
                    self._warning(
                        code="fallback_parse",
                        message="Drift evaluation schema is invalid; deterministic fallback applied.",
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                ],
            }
        return {"ok": True, "evaluation": parsed}

    def _fallback_split_response(
        self,
        mode: str,
        task_context: dict[str, Any],
        split_source: str,
        split_warnings: list[dict[str, Any]],
        drift_diagnostics: dict[str, Any],
    ) -> dict[str, Any]:
        deterministic = self._deterministic_split_result(mode, task_context)
        source = split_source if split_source in self.ALLOWED_SPLIT_SOURCES else "fallback_error"
        return {
            "split_source": source,
            "split_result": deterministic["split_result"],
            "split_warnings": split_warnings,
            "drift_diagnostics": drift_diagnostics,
        }

    def _real_split_with_drift(self, mode: str, task_context: dict[str, Any]) -> dict[str, Any]:
        planner = self._split_planner()
        strictness_order = ["standard", "guided", "strict"]
        warnings: list[dict[str, Any]] = []
        retry_feedback: dict[str, Any] | None = None
        diagnostics: dict[str, Any] = {
            "total_attempts": 0,
            "drift_retry_count": 0,
            "last_failed_criteria": [],
            "last_drift_reasons": [],
            "parent_chain_depth": int(task_context.get("parent_chain_depth", 0)),
            "parent_chain_truncated": bool(task_context.get("parent_chain_truncated", False)),
            "failure_stage": None,
        }
        for attempt, strictness in enumerate(strictness_order, start=1):
            diagnostics["total_attempts"] = attempt
            generation_prompt = planner.build_generation_prompt(
                mode=mode,
                task_context=task_context,
                strictness=strictness,
                retry_feedback=retry_feedback,
            )
            call = self._run_split_codex_call(generation_prompt, stage="split_generation")
            if not call.get("ok"):
                diagnostics["failure_stage"] = "generator"
                if call.get("warning"):
                    warnings.append(call["warning"])
                return self._fallback_split_response(
                    mode,
                    task_context,
                    split_source=call["split_source"],
                    split_warnings=warnings,
                    drift_diagnostics=diagnostics,
                )
            parsed_generation = planner.parse_generation_response(mode, call.get("stdout", ""))
            if not isinstance(parsed_generation, dict):
                diagnostics["failure_stage"] = "generator"
                warnings.append(
                    self._warning(
                        code="fallback_parse",
                        message="Split generation output could not be parsed; deterministic fallback applied.",
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                )
                return self._fallback_split_response(
                    mode,
                    task_context,
                    split_source="fallback_parse",
                    split_warnings=warnings,
                    drift_diagnostics=diagnostics,
                )
            try:
                normalized_payload = self._normalize_split_payload(mode, parsed_generation)
                self._validate_mode_limits(mode, normalized_payload)
            except ValueError:
                diagnostics["failure_stage"] = "generator"
                warnings.append(
                    self._warning(
                        code="fallback_schema",
                        message="Split generation schema/limits are invalid; deterministic fallback applied.",
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                )
                return self._fallback_split_response(
                    mode,
                    task_context,
                    split_source="fallback_schema",
                    split_warnings=warnings,
                    drift_diagnostics=diagnostics,
                )

            drift_result = self._evaluate_split_drift(mode, task_context, normalized_payload)
            if not drift_result.get("ok"):
                diagnostics["failure_stage"] = drift_result.get("failure_stage")
                warnings.extend(self._normalize_split_warnings(drift_result.get("split_warnings", [])))
                return self._fallback_split_response(
                    mode,
                    task_context,
                    split_source=str(drift_result.get("split_source", "fallback_parse")),
                    split_warnings=warnings,
                    drift_diagnostics=diagnostics,
                )

            evaluation = drift_result["evaluation"]
            if not bool(evaluation.get("is_drift", False)):
                diagnostics["drift_retry_count"] = max(0, attempt - 1)
                diagnostics["failure_stage"] = None
                return {
                    "split_source": "real",
                    "split_result": normalized_payload,
                    "split_warnings": warnings,
                    "drift_diagnostics": diagnostics,
                }

            diagnostics["last_failed_criteria"] = list(evaluation.get("failed_criteria", []))
            diagnostics["last_drift_reasons"] = list(evaluation.get("reasons", []))
            if attempt < len(strictness_order):
                warnings.append(
                    self._warning(
                        code=f"drift_detected_retry_{attempt}",
                        message=f"Split drift detected; retrying with stricter prompt (attempt {attempt + 1}).",
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                )
                retry_feedback = evaluation
                continue

        diagnostics["drift_retry_count"] = 2
        diagnostics["failure_stage"] = None
        warnings.append(
            self._warning(
                code="fallback_drift_exhausted",
                message="Split drift persisted after retries; deterministic fallback applied.",
                recoverable=True,
                action_hint="edit_prompt_then_retry",
            )
        )
        return self._fallback_split_response(
            mode,
            task_context,
            split_source="fallback_drift_exhausted",
            split_warnings=warnings,
            drift_diagnostics=diagnostics,
        )

    def split_node(self, task_context: dict[str, Any]) -> dict[str, Any]:
        mode = str(task_context.get("split_mode", "")).strip().lower()
        if mode not in {"walking_skeleton", "slice"}:
            raise ValueError("split_mode must be walking_skeleton or slice")

        if self.mode == "deterministic_stub" or self.split_source != "real":
            deterministic = self._deterministic_split_result(mode, task_context)
            warnings: list[dict[str, Any]] = []
            if self.mode == "deterministic_stub" and self.split_source == "real":
                warnings.append(
                    self._warning(
                        code="deterministic_config",
                        message="Split source 'real' was overridden by deterministic stub mode.",
                        recoverable=True,
                        action_hint="retry_real_split",
                    )
                )
            return {
                "split_source": "deterministic_config",
                "split_result": deterministic["split_result"],
                "split_warnings": warnings,
                "drift_diagnostics": {
                    "total_attempts": 0,
                    "drift_retry_count": 0,
                    "last_failed_criteria": [],
                    "last_drift_reasons": [],
                    "parent_chain_depth": int(task_context.get("parent_chain_depth", 0)),
                    "parent_chain_truncated": bool(task_context.get("parent_chain_truncated", False)),
                    "failure_stage": None,
                },
            }
        return self._real_split_with_drift(mode, task_context)

    def run_gate(self, task_context: dict[str, Any]) -> dict[str, Any]:
        worker = self._worker()
        run_gate_method = getattr(worker, "run_gate", None)
        if callable(run_gate_method):
            return run_gate_method(task_context)

        run_method = getattr(worker, "run", None)
        if callable(run_method):
            return run_method(task_context)
        raise TypeError("Worker must implement run_gate(task_context) or run(task_context)")
