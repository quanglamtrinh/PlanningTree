from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, Any

from .codex_app_client import CodexTransportError
from .json_extract import extract_first_json_object

if TYPE_CHECKING:
    from .codex_app_client import CodexAppClient


class RealCodexPlanner:
    def __init__(
        self,
        codex_cmd: str = "codex",
        timeout_sec: int = 60,
        codex_client: CodexAppClient | None = None,
    ) -> None:
        self.codex_cmd = codex_cmd
        self.timeout_sec = max(1, int(timeout_sec))
        self._client = codex_client

    def _default_title(self, task_context: dict[str, Any]) -> str:
        goal_parse = task_context.get("node_goal_parse", {})
        if isinstance(goal_parse, dict):
            candidate = goal_parse.get("what")
            if isinstance(candidate, str) and candidate.strip():
                return candidate.strip()[:120]
        return "Implement current task slice"

    def _build_plan_prompt(self, task_context: dict[str, Any]) -> str:
        planning_context = {
            "mode": task_context.get("mode"),
            "node_id": task_context.get("node_id"),
            "transition_type": task_context.get("transition_type"),
            "original_intent": task_context.get("original_intent"),
            "node_goal_parse": task_context.get("node_goal_parse", {}),
            "current_scope_fence": task_context.get("current_scope_fence", {}),
            "relevant_decisions": task_context.get("relevant_decisions", []),
            "blocking_open_questions": task_context.get("blocking_open_questions", []),
            "active_assumptions": task_context.get("active_assumptions", []),
            "references": task_context.get("references", []),
            "recent_facts": task_context.get("recent_facts", []),
            "prior_node_summaries": task_context.get("prior_node_summaries", []),
        }
        output_contract = {
            "gate_plan": [
                {"gate_id": "GATE_01", "title": "Implement current task slice", "status": "planned"}
            ],
            "planning_warnings": [],
        }
        return (
            "You are planning gates for one workflow node.\n"
            "Objective:\n"
            "- Produce a concise gate plan for this node.\n"
            "- Return valid JSON only.\n"
            "Context:\n"
            f"{json.dumps(planning_context, ensure_ascii=True)}\n"
            "Output contract:\n"
            f"{json.dumps(output_contract, ensure_ascii=True)}\n"
            "Rules:\n"
            "- Output exactly one JSON object and nothing else.\n"
            "- Do not output markdown.\n"
            "- Do not output prose before or after JSON.\n"
        )

    def _sanitize_plan_payload(
        self, payload: dict[str, Any], task_context: dict[str, Any]
    ) -> dict[str, Any] | None:
        raw_gate_plan = payload.get("gate_plan")
        if not isinstance(raw_gate_plan, list) or not raw_gate_plan:
            return None
        first_gate = raw_gate_plan[0]
        if not isinstance(first_gate, dict):
            return None

        title = first_gate.get("title")
        if not isinstance(title, str) or not title.strip():
            title = self._default_title(task_context)
        else:
            title = title.strip()[:120]

        warnings: list[str] = []
        raw_warnings = payload.get("planning_warnings", [])
        if isinstance(raw_warnings, list):
            warnings.extend([item for item in raw_warnings if isinstance(item, str)])

        if len(raw_gate_plan) > 1:
            warnings.append("real_plan_truncated_to_one_gate")

        gate_id = first_gate.get("gate_id")
        if not isinstance(gate_id, str) or gate_id != "GATE_01":
            warnings.append("real_plan_gate_id_normalized")

        status = first_gate.get("status")
        if not isinstance(status, str) or status.lower() != "planned":
            warnings.append("real_plan_status_normalized")

        return {
            "gate_plan": [{"gate_id": "GATE_01", "title": title, "status": "planned"}],
            "planning_warnings": warnings,
        }

    def _call_codex(self, prompt: str) -> tuple[str, int]:
        """Run prompt via client or subprocess. Returns (stdout, returncode)."""
        if self._client is not None:
            response = self._client.send_prompt(
                prompt, timeout_sec=self.timeout_sec
            )
            return response["stdout"], 0
        result = subprocess.run(
            [self.codex_cmd, "exec", prompt],
            capture_output=True,
            text=True,
            check=False,
            timeout=self.timeout_sec,
        )
        return result.stdout or "", result.returncode

    def plan(self, task_context: dict[str, Any]) -> dict[str, Any]:
        prompt = self._build_plan_prompt(task_context)
        try:
            stdout, returncode = self._call_codex(prompt)
        except (FileNotFoundError, subprocess.TimeoutExpired, CodexTransportError):
            return {
                "ok": False,
                "planning_source": "fallback_exec_error",
                "planning_warnings": ["real_planner_exec_error"],
            }

        payload = extract_first_json_object(stdout)
        if payload is None:
            if returncode != 0:
                return {
                    "ok": False,
                    "planning_source": "fallback_exec_error",
                    "planning_warnings": ["real_planner_nonzero_no_json"],
                }
            return {
                "ok": False,
                "planning_source": "fallback_parse_error",
                "planning_warnings": ["real_planner_parse_error"],
            }

        sanitized = self._sanitize_plan_payload(payload, task_context=task_context)
        if sanitized is None:
            return {
                "ok": False,
                "planning_source": "fallback_schema_error",
                "planning_warnings": ["real_planner_schema_error"],
            }

        warnings = list(sanitized.get("planning_warnings", []))
        if returncode != 0:
            warnings.append(f"real_planner_nonzero_exit_{returncode}")

        return {
            "ok": True,
            "planning_source": "real",
            "planning_warnings": warnings,
            "gate_plan": sanitized["gate_plan"],
        }

