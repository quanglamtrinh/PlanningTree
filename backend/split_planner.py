from __future__ import annotations

import json
import subprocess
from typing import Any

from .json_extract import extract_first_json_object


class RealSplitPlanner:
    def __init__(
        self,
        codex_cmd: str = "codex",
        timeout_sec: int = 60,
        ws_soft_cap: int = 3,
        slice_soft_cap: int = 5,
        hard_limit: int = 12,
    ) -> None:
        self.codex_cmd = codex_cmd
        self.timeout_sec = max(1, int(timeout_sec))
        self.ws_soft_cap = max(1, int(ws_soft_cap))
        self.slice_soft_cap = max(1, int(slice_soft_cap))
        self.hard_limit = max(2, int(hard_limit))

    def _ws_schema(self) -> dict[str, Any]:
        return {
            "simplified_scope": "string",
            "epics": [
                {
                    "epic_id": "WS-01",
                    "title": "string",
                    "prompt": "string",
                }
            ],
            "phases_per_epic": {
                "WS-01": {
                    "A": {"prompt": "string", "definition_of_done": "string"},
                    "B": {"prompt": "string", "definition_of_done": "string"},
                    "C": {"prompt": "string", "definition_of_done": "string"},
                }
            },
            "what_this_proves": "string",
            "explicitly_not_in_skeleton": ["string"],
        }

    def _slice_schema(self) -> dict[str, Any]:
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

    def _build_ws_prompt(self, task_context: dict[str, Any]) -> str:
        payload = {
            "root_prompt": task_context.get("root_prompt", ""),
            "current_node_prompt": task_context.get("current_node_prompt", ""),
            "tree_depth": task_context.get("tree_depth", 0),
            "existing_children_count": task_context.get("existing_children_count", 0),
            "prior_phase_summaries": task_context.get("prior_phase_summaries", []),
            "soft_cap_epics": self.ws_soft_cap,
            "hard_limit": self.hard_limit,
        }
        return (
            "You are splitting a workflow node using WALKING SKELETON mode.\n"
            "Return JSON only.\n"
            "No markdown. No prose.\n"
            "Requirements:\n"
            "- Keep the split vertical end-to-end.\n"
            "- Create meaningful prompts, not generic placeholders.\n"
            "- Every phase prompt must be executable as a standalone node prompt.\n"
            "- Honor the schema exactly.\n"
            f"Input:\n{json.dumps(payload, ensure_ascii=True)}\n"
            f"Output schema:\n{json.dumps(self._ws_schema(), ensure_ascii=True)}\n"
        )

    def _build_slice_prompt(self, task_context: dict[str, Any]) -> str:
        payload = {
            "current_node_prompt": task_context.get("current_node_prompt", ""),
            "prior_node_summaries_compact": task_context.get("prior_node_summaries_compact", []),
            "tree_depth": task_context.get("tree_depth", 0),
            "soft_cap_subtasks": self.slice_soft_cap,
            "hard_limit": self.hard_limit,
        }
        return (
            "You are splitting a workflow node using SLICE mode.\n"
            "Return JSON only.\n"
            "No markdown. No prose.\n"
            "Requirements:\n"
            "- Order subtasks riskiest-first.\n"
            "- Provide actionable prompts for each subtask.\n"
            "- Include what each subtask unblocks.\n"
            "- Honor the schema exactly.\n"
            f"Input:\n{json.dumps(payload, ensure_ascii=True)}\n"
            f"Output schema:\n{json.dumps(self._slice_schema(), ensure_ascii=True)}\n"
        )

    def _build_prompt(self, mode: str, task_context: dict[str, Any]) -> str:
        if mode == "walking_skeleton":
            return self._build_ws_prompt(task_context)
        return self._build_slice_prompt(task_context)

    def plan(self, mode: str, task_context: dict[str, Any]) -> dict[str, Any]:
        prompt = self._build_prompt(mode, task_context)
        try:
            result = subprocess.run(
                [self.codex_cmd, "exec", prompt],
                capture_output=True,
                text=True,
                check=False,
                timeout=self.timeout_sec,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "split_source": "fallback_timeout",
                "split_warnings": [
                    {
                        "code": "fallback_timeout",
                        "message": "Split timed out; deterministic fallback applied.",
                        "recoverable": True,
                        "action_hint": "retry_real_split",
                    }
                ],
            }
        except FileNotFoundError:
            return {
                "ok": False,
                "split_source": "fallback_error",
                "split_warnings": [
                    {
                        "code": "fallback_error",
                        "message": "Codex CLI not found; deterministic fallback applied.",
                        "recoverable": False,
                        "action_hint": "edit_prompt_then_retry",
                    }
                ],
            }
        except Exception:
            return {
                "ok": False,
                "split_source": "fallback_error",
                "split_warnings": [
                    {
                        "code": "fallback_error",
                        "message": "Unexpected split error; deterministic fallback applied.",
                        "recoverable": True,
                        "action_hint": "retry_real_split",
                    }
                ],
            }

        payload = extract_first_json_object(result.stdout or "")
        if payload is None:
            return {
                "ok": False,
                "split_source": "fallback_parse",
                "split_warnings": [
                    {
                        "code": "fallback_parse",
                        "message": "Split output could not be parsed as JSON; fallback applied.",
                        "recoverable": True,
                        "action_hint": "retry_real_split",
                    }
                ],
            }
        return {
            "ok": True,
            "split_source": "real",
            "split_result": payload,
            "split_warnings": [],
            "nonzero_returncode": result.returncode != 0,
        }
