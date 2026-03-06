from __future__ import annotations

import json
import re
import subprocess
from typing import TYPE_CHECKING, Any

from .codex_app_client import CodexTransportError
from .json_extract import extract_first_json_object

if TYPE_CHECKING:
    from .codex_app_client import CodexAppClient


class NodeTitlePlanner:
    PHASE_LABELS = {
        "A": "Fake/Walk",
        "B": "Real/Connect",
        "C": "Harden",
        "D": "Refinement",
        "E": "Polish",
    }

    def __init__(
        self,
        source: str = "real",
        codex_cmd: str = "codex",
        timeout_sec: int = 20,
        codex_client: CodexAppClient | None = None,
    ) -> None:
        normalized_source = str(source or "").strip().lower()
        self.source = "real" if normalized_source == "real" else "deterministic"
        self.codex_cmd = codex_cmd
        self.timeout_sec = max(1, int(timeout_sec))
        self._client = codex_client

    def _fallback_title(self, prompt: str, phase_key: str | None = None) -> str:
        if isinstance(phase_key, str):
            if phase_key in self.PHASE_LABELS:
                return self.PHASE_LABELS[phase_key]
            if phase_key.strip():
                return f"Phase {phase_key.strip()}"
        clean = re.sub(r"[\r\n\t]+", " ", str(prompt or "").strip())
        clean = re.sub(r"[^A-Za-z0-9/\- ]+", " ", clean)
        parts = [part for part in clean.split(" ") if part]
        if not parts:
            return "Untitled Node"
        return " ".join(parts[:4]).strip()

    def _sanitize_title(self, raw: Any, prompt: str, phase_key: str | None = None) -> str:
        if not isinstance(raw, str):
            return self._fallback_title(prompt, phase_key)
        value = re.sub(r"[\r\n\t]+", " ", raw).strip()
        value = re.sub(r"[^A-Za-z0-9/\- ]+", " ", value)
        value = re.sub(r"\s+", " ", value).strip()
        if not value:
            return self._fallback_title(prompt, phase_key)
        words = value.split(" ")
        if len(words) > 4:
            value = " ".join(words[:4])
        return value

    def _build_prompt(self, items: list[dict[str, Any]]) -> str:
        payload_items = []
        for item in items:
            payload_items.append(
                {
                    "node_key": item.get("node_key"),
                    "node_prompt": item.get("node_prompt", ""),
                    "node_type": item.get("node_type", "task"),
                    "phase_key": item.get("phase_key"),
                }
            )
        output_schema = {
            "titles": {
                "node_key_1": "Short Title",
                "node_key_2": "Short Title",
            }
        }
        return (
            "You generate short titles for workflow nodes.\n"
            "Rules:\n"
            "- Output valid JSON only (no markdown/no prose).\n"
            "- Title length: 2-4 words.\n"
            "- Keep titles concise noun phrases.\n"
            "- For phase nodes, prefer standard labels:\n"
            "  A -> Fake/Walk\n"
            "  B -> Real/Connect\n"
            "  C -> Harden\n"
            "- Return titles map keyed by node_key.\n"
            f"Input:\n{json.dumps({'items': payload_items}, ensure_ascii=True)}\n"
            f"Output schema:\n{json.dumps(output_schema, ensure_ascii=True)}\n"
        )

    def _deterministic_titles(self, items: list[dict[str, Any]]) -> dict[str, str]:
        result: dict[str, str] = {}
        for item in items:
            node_key = str(item.get("node_key", "")).strip()
            if not node_key:
                continue
            prompt = str(item.get("node_prompt", ""))
            phase_key = item.get("phase_key")
            phase = str(phase_key).strip() if isinstance(phase_key, str) else None
            result[node_key] = self._fallback_title(prompt, phase)
        return result

    def _call_codex(self, prompt: str) -> str:
        """Run prompt via client or subprocess. Returns stdout string."""
        if self._client is not None:
            response = self._client.send_prompt(prompt, timeout_sec=self.timeout_sec)
            return response["stdout"]
        result = subprocess.run(
            [self.codex_cmd, "exec", prompt],
            capture_output=True,
            text=True,
            check=False,
            timeout=self.timeout_sec,
        )
        return result.stdout or ""

    def generate_titles(self, items: list[dict[str, Any]]) -> dict[str, str]:
        if not items:
            return {}
        fallback = self._deterministic_titles(items)
        if self.source != "real":
            return fallback

        prompt = self._build_prompt(items)
        try:
            stdout = self._call_codex(prompt)
        except (FileNotFoundError, subprocess.TimeoutExpired, CodexTransportError):
            return fallback
        except Exception:
            return fallback

        payload = extract_first_json_object(stdout)
        if not isinstance(payload, dict):
            return fallback
        titles = payload.get("titles")
        if not isinstance(titles, dict):
            if all(isinstance(k, str) for k in payload.keys()):
                titles = payload
            else:
                return fallback

        merged: dict[str, str] = {}
        for item in items:
            node_key = str(item.get("node_key", "")).strip()
            if not node_key:
                continue
            prompt_value = str(item.get("node_prompt", ""))
            phase_key = item.get("phase_key")
            phase = str(phase_key).strip() if isinstance(phase_key, str) else None
            merged[node_key] = self._sanitize_title(
                titles.get(node_key),
                prompt=prompt_value,
                phase_key=phase,
            )
        return merged
