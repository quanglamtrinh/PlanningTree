from __future__ import annotations

import json
from typing import Any

from .json_extract import extract_first_json_object


class RealSplitPlanner:
    """
    Prompt builder + parser for split generation and drift evaluation.

    Runtime orchestration (CLI calls/retries/fallbacks) is owned by WorkerAdapter.
    """

    PHASE_KEYS = ["A", "B", "C", "D", "E"]
    STRICTNESS_LEVELS = {"standard", "guided", "strict"}

    def __init__(
        self,
        codex_cmd: str = "codex",
        timeout_sec: int = 60,
        ws_soft_cap: int = 3,
        slice_soft_cap: int = 5,
        hard_limit: int = 12,
    ) -> None:
        # Kept for compatibility with existing app wiring.
        self.codex_cmd = codex_cmd
        self.timeout_sec = max(1, int(timeout_sec))
        self.ws_soft_cap = max(1, int(ws_soft_cap))
        self.slice_soft_cap = max(1, int(slice_soft_cap))
        self.hard_limit = max(2, int(hard_limit))

    def _coerce_bool(self, value: Any) -> bool | None:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"true", "1", "yes"}:
                return True
            if normalized in {"false", "0", "no"}:
                return False
            return None
        if isinstance(value, (int, float)):
            if value == 1:
                return True
            if value == 0:
                return False
        return None

    def _normalize_string_list(self, value: Any) -> list[str]:
        if isinstance(value, str):
            stripped = value.strip()
            return [stripped] if stripped else []
        if not isinstance(value, list):
            return []
        return [item.strip() for item in value if isinstance(item, str) and item.strip()]

    def _safe_feedback(self, retry_feedback: dict[str, Any] | None) -> dict[str, Any]:
        feedback = retry_feedback or {}
        failed = feedback.get("failed_criteria", [])
        reasons = feedback.get("reasons", [])
        offending = feedback.get("offending_items", [])
        return {
            "failed_criteria": [item for item in failed if isinstance(item, str)],
            "reasons": [item for item in reasons if isinstance(item, str)],
            "offending_items": [item for item in offending if isinstance(item, str)],
        }

    def _generation_context_payload(self, task_context: dict[str, Any]) -> dict[str, Any]:
        return {
            "root_prompt": task_context.get("root_prompt", ""),
            "root_intent": task_context.get("root_intent", ""),
            "current_node_prompt": task_context.get("current_node_prompt", ""),
            "node_id": task_context.get("node_id", ""),
            "tree_depth": task_context.get("tree_depth", 0),
            "parent_chain_prompts": task_context.get("parent_chain_prompts", []),
            "parent_chain_depth": task_context.get("parent_chain_depth", 0),
            "parent_chain_truncated": bool(task_context.get("parent_chain_truncated", False)),
            "prior_node_summaries_compact": task_context.get("prior_node_summaries_compact", []),
            "prior_phase_summaries": task_context.get("prior_phase_summaries", []),
            "existing_children_count": task_context.get("existing_children_count", 0),
        }

    def _ws_generation_schema(self) -> dict[str, Any]:
        return {
            "simplified_scope": "string",
            "epics": [
                {
                    "epic_id": "WS-01",
                    "title": "string",
                    "prompt": "string",
                    "phases": [
                        {"prompt": "string", "definition_of_done": "string"},
                        {"prompt": "string", "definition_of_done": "string"},
                    ],
                }
            ],
            # Legacy-compatible form may also include this map:
            "phases_per_epic": {
                "WS-01": {
                    "A": {"prompt": "string", "definition_of_done": "string"},
                    "B": {"prompt": "string", "definition_of_done": "string"},
                }
            },
            "what_this_proves": "string",
            "explicitly_not_in_skeleton": ["string"],
        }

    def _slice_generation_schema(self) -> dict[str, Any]:
        return {
            "subtasks": [
                {
                    "order": 1,
                    "prompt": "string",
                    "risk_reason": "string",
                    "what_unblocks": "string",
                }
            ],
            "what_this_slice_enables": "string",
        }

    def _drift_judge_schema(self) -> dict[str, Any]:
        return {
            "is_drift": False,
            "failed_criteria": ["criterion_name"],
            "reasons": ["human-readable reason"],
            "offending_items": ["item prompt or identifier"],
        }

    def _strictness_instructions(
        self,
        mode: str,
        strictness: str,
        retry_feedback: dict[str, Any] | None,
    ) -> str:
        if strictness == "standard":
            return "Attempt level: standard.\nNo additional retry constraints."

        feedback = self._safe_feedback(retry_feedback)
        feedback_block = json.dumps(feedback, ensure_ascii=True)
        if strictness == "guided":
            return (
                "Attempt level: guided retry.\n"
                "Use this prior drift feedback and avoid flagged concepts.\n"
                "Stay within parent chain boundaries.\n"
                f"Prior feedback:\n{feedback_block}"
            )

        # strict
        mode_specific = (
            "Hard constraint: epics must not overlap."
            if mode == "walking_skeleton"
            else "Hard constraint: subtasks must not duplicate work."
        )
        return (
            "Attempt level: strict retry.\n"
            "Hard constraints:\n"
            "- Only use concepts already present in root/current/parent-chain context.\n"
            "- Do not introduce new phantom concepts.\n"
            "- Output must be a strict subset of parent scope.\n"
            f"- {mode_specific}\n"
            f"Prior feedback:\n{feedback_block}"
        )

    def build_generation_prompt(
        self,
        mode: str,
        task_context: dict[str, Any],
        strictness: str = "standard",
        retry_feedback: dict[str, Any] | None = None,
    ) -> str:
        normalized_mode = str(mode or "").strip().lower()
        if normalized_mode not in {"walking_skeleton", "slice"}:
            raise ValueError("mode must be walking_skeleton or slice")
        normalized_strictness = str(strictness or "").strip().lower()
        if normalized_strictness not in self.STRICTNESS_LEVELS:
            raise ValueError("strictness must be standard, guided, or strict")

        payload = self._generation_context_payload(task_context)
        if normalized_mode == "walking_skeleton":
            mode_section = (
                "You are splitting a workflow node using WALKING SKELETON mode.\n"
                "Goal:\n"
                "- Create vertical epics that can each deliver independent value.\n"
                "- For each epic, provide ordered lifecycle phases.\n"
                "Guidance:\n"
                "- Epics should avoid overlapping scope.\n"
                "- Lifecycle progression should follow foundation -> build -> integration -> refinement.\n"
                "Limits:\n"
                "- Epics must be within 1..3.\n"
                "- Phases per epic must be within 2..5.\n"
                "- Phase keys are assigned by system by order; do not depend on custom keys.\n"
                f"Output schema:\n{json.dumps(self._ws_generation_schema(), ensure_ascii=True)}\n"
            )
        else:
            mode_section = (
                "You are splitting a workflow node using SLICE mode.\n"
                "Goal:\n"
                "- Create sequential subtasks ordered by dependency and risk.\n"
                "Guidance:\n"
                "- Keep each subtask self-contained and testable.\n"
                "- Avoid overlap between subtasks.\n"
                "- Ensure total coverage of parent scope.\n"
                "Limits:\n"
                "- Subtasks must be within 2..10.\n"
                f"Output schema:\n{json.dumps(self._slice_generation_schema(), ensure_ascii=True)}\n"
            )

        strictness_section = self._strictness_instructions(
            normalized_mode,
            normalized_strictness,
            retry_feedback,
        )
        return (
            "Return JSON only. No markdown. No prose.\n"
            "Output exactly one JSON object.\n"
            f"{mode_section}"
            f"Split context:\n{json.dumps(payload, ensure_ascii=True)}\n"
            f"{strictness_section}\n"
        )

    def build_drift_evaluation_prompt(
        self,
        mode: str,
        task_context: dict[str, Any],
        split_payload: dict[str, Any],
    ) -> str:
        normalized_mode = str(mode or "").strip().lower()
        if normalized_mode not in {"walking_skeleton", "slice"}:
            raise ValueError("mode must be walking_skeleton or slice")
        context = self._generation_context_payload(task_context)
        common_criteria = [
            "scope_containment",
            "root_relevance",
            "no_phantom_concepts",
        ]
        if normalized_mode == "walking_skeleton":
            mode_criteria = [
                "epic_scope_separation",
                "phase_lifecycle_coherence",
            ]
        else:
            mode_criteria = [
                "sequential_logic",
                "no_overlap",
                "coverage",
            ]
        criteria = common_criteria + mode_criteria
        return (
            "You are evaluating split drift.\n"
            "Return JSON only. No markdown. No prose.\n"
            "Output exactly one JSON object.\n"
            "Evaluate whether the split drifts from parent/root intent using all criteria.\n"
            f"Criteria:\n{json.dumps(criteria, ensure_ascii=True)}\n"
            f"Context:\n{json.dumps(context, ensure_ascii=True)}\n"
            f"Split payload:\n{json.dumps(split_payload, ensure_ascii=True)}\n"
            f"Output schema:\n{json.dumps(self._drift_judge_schema(), ensure_ascii=True)}\n"
        )

    def parse_generation_response(self, mode: str, raw_text: str) -> dict[str, Any] | None:
        payload = extract_first_json_object(raw_text or "")
        if not isinstance(payload, dict):
            return None
        normalized_mode = str(mode or "").strip().lower()
        if normalized_mode == "walking_skeleton":
            return self._parse_ws_generation_payload(payload)
        if normalized_mode == "slice":
            return self._parse_slice_generation_payload(payload)
        return None

    def _parse_ws_generation_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        epics_raw = payload.get("epics")
        if not isinstance(epics_raw, list):
            epics_raw = []
        phases_per_epic_raw = payload.get("phases_per_epic")
        if not isinstance(phases_per_epic_raw, dict):
            phases_per_epic_raw = {}

        normalized_epics: list[dict[str, Any]] = []
        for idx, item in enumerate(epics_raw, start=1):
            if isinstance(item, dict):
                epic_id = str(item.get("epic_id", "")).strip() or f"WS-{idx:02d}"
                title = str(item.get("title", "")).strip() or epic_id
                prompt = str(item.get("prompt", "")).strip() or title
                phases_from_epic = item.get("phases")
            else:
                epic_id = f"WS-{idx:02d}"
                title = str(item).strip() or epic_id
                prompt = title
                phases_from_epic = None

            phases = self._normalize_ws_phase_collection(
                phases_from_epic
                if phases_from_epic is not None
                else phases_per_epic_raw.get(epic_id),
            )
            normalized_epics.append(
                {
                    "epic_id": epic_id,
                    "title": title,
                    "prompt": prompt,
                    "phases": phases,
                }
            )

        explicitly_not = payload.get("explicitly_not_in_skeleton", [])
        if not isinstance(explicitly_not, list):
            explicitly_not = []
        normalized = {
            "simplified_scope": str(payload.get("simplified_scope", "")).strip(),
            "epics": normalized_epics,
            "what_this_proves": str(payload.get("what_this_proves", "")).strip(),
            "explicitly_not_in_skeleton": [
                item.strip()
                for item in explicitly_not
                if isinstance(item, str) and item.strip()
            ],
        }
        return normalized

    def _normalize_ws_phase_collection(self, raw: Any) -> list[dict[str, Any]]:
        if isinstance(raw, list):
            candidates = raw
        elif isinstance(raw, dict):
            ordered_keys = [key for key in self.PHASE_KEYS if key in raw]
            # Append non-standard keys after known keys to preserve some order.
            ordered_keys.extend(
                key for key in raw.keys() if isinstance(key, str) and key not in ordered_keys
            )
            candidates = [raw.get(key) for key in ordered_keys]
        else:
            return []

        phases: list[dict[str, Any]] = []
        for item in candidates:
            if isinstance(item, dict):
                prompt = str(item.get("prompt", "")).strip()
                definition = str(item.get("definition_of_done", "")).strip()
            else:
                prompt = str(item).strip()
                definition = ""
            if not prompt:
                continue
            phase_item: dict[str, Any] = {
                "prompt": prompt,
                "definition_of_done": definition,
            }
            hardening = item.get("hardening") if isinstance(item, dict) else None
            if isinstance(hardening, list):
                phase_item["hardening"] = [
                    h.strip() for h in hardening if isinstance(h, str) and h.strip()
                ]
            phases.append(phase_item)
        return phases

    def _parse_slice_generation_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        subtasks_raw = payload.get("subtasks")
        if not isinstance(subtasks_raw, list):
            subtasks_raw = []
        normalized_subtasks: list[dict[str, Any]] = []
        for idx, item in enumerate(subtasks_raw, start=1):
            if not isinstance(item, dict):
                continue
            prompt = str(item.get("prompt", "")).strip()
            if not prompt:
                continue
            try:
                order = int(item.get("order", idx))
            except Exception:
                order = idx
            normalized_subtasks.append(
                {
                    "order": order,
                    "prompt": prompt,
                    "risk_reason": str(item.get("risk_reason", "")).strip(),
                    "what_unblocks": str(item.get("what_unblocks", "")).strip(),
                }
            )
        normalized_subtasks.sort(key=lambda subtask: subtask["order"])
        for idx, item in enumerate(normalized_subtasks, start=1):
            item["order"] = idx
        return {
            "subtasks": normalized_subtasks,
            "what_this_slice_enables": str(payload.get("what_this_slice_enables", "")).strip(),
        }

    def parse_drift_evaluation_response(self, raw_text: str) -> dict[str, Any] | None:
        payload = extract_first_json_object(raw_text or "")
        if not isinstance(payload, dict):
            return None
        is_drift = self._coerce_bool(payload.get("is_drift"))
        if is_drift is None:
            return None
        normalized = {
            "is_drift": is_drift,
            "failed_criteria": self._normalize_string_list(payload.get("failed_criteria")),
            "reasons": self._normalize_string_list(payload.get("reasons")),
            "offending_items": self._normalize_string_list(payload.get("offending_items")),
        }
        return normalized

    def validate_drift_evaluation_schema(self, payload: dict[str, Any]) -> bool:
        if not isinstance(payload, dict):
            return False
        if not isinstance(payload.get("is_drift"), bool):
            return False
        for key in ["failed_criteria", "reasons", "offending_items"]:
            value = payload.get(key)
            if not isinstance(value, list):
                return False
            if any(not isinstance(item, str) for item in value):
                return False
        return True
