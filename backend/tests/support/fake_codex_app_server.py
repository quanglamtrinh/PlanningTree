from __future__ import annotations

import json
import sys
from typing import Any


def _extract_first_json_object(text: str) -> dict[str, Any] | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for idx, char in enumerate(text[start:], start=start):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    payload = json.loads(text[start : idx + 1])
                except json.JSONDecodeError:
                    return None
                if isinstance(payload, dict):
                    return payload
                return None
    return None


def _title_for_prompt(prompt: str) -> str:
    words = [word for word in prompt.replace("/", " ").split() if word]
    if not words:
        return "Untitled Node"
    return " ".join(words[:4])


def _node_title_payload(prompt: str) -> str:
    payload = _extract_first_json_object(prompt) or {}
    items = payload.get("items", [])
    titles: dict[str, str] = {}
    if isinstance(items, list):
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            node_key = str(item.get("node_key", "")).strip()
            if not node_key:
                continue
            phase_key = str(item.get("phase_key", "")).strip()
            if phase_key in {"A", "B", "C", "D", "E"}:
                mapping = {
                    "A": "Fake/Walk",
                    "B": "Real/Connect",
                    "C": "Harden",
                    "D": "Refinement",
                    "E": "Polish",
                }
                titles[node_key] = mapping[phase_key]
            else:
                titles[node_key] = _title_for_prompt(str(item.get("node_prompt", ""))) or f"Task {index}"
    return json.dumps({"titles": titles}, ensure_ascii=True)


def _planning_payload() -> str:
    return json.dumps(
        {
            "gate_plan": [
                {"gate_id": "GATE_01", "title": "Implement current task slice", "status": "planned"}
            ],
            "planning_warnings": [],
        },
        ensure_ascii=True,
    )


def _slice_payload() -> str:
    return json.dumps(
        {
            "subtasks": [
                {
                    "order": 1,
                    "prompt": "Implement core flow",
                    "risk_reason": "Foundational path",
                    "what_unblocks": "Subtask 2",
                },
                {
                    "order": 2,
                    "prompt": "Verify and refine flow",
                    "risk_reason": "Close validation gaps",
                    "what_unblocks": "Completion",
                },
            ],
            "what_this_slice_enables": "Reliable sequential execution",
        },
        ensure_ascii=True,
    )


def _walking_skeleton_payload() -> str:
    return json.dumps(
        {
            "simplified_scope": "Minimal end-to-end workflow",
            "epics": [
                {
                    "epic_id": "WS-01",
                    "title": "Core journey",
                    "prompt": "Core user journey",
                    "phases": [
                        {"prompt": "Fake core journey", "definition_of_done": "Stub path works"},
                        {"prompt": "Connect core journey", "definition_of_done": "Real wiring works"},
                        {"prompt": "Harden core journey", "definition_of_done": "Errors handled"},
                    ],
                },
                {
                    "epic_id": "WS-02",
                    "title": "Secondary journey",
                    "prompt": "Secondary user journey",
                    "phases": [
                        {"prompt": "Fake secondary journey", "definition_of_done": "Stub path works"},
                        {"prompt": "Connect secondary journey", "definition_of_done": "Real wiring works"},
                        {"prompt": "Harden secondary journey", "definition_of_done": "Errors handled"},
                    ],
                },
            ],
            "what_this_proves": "The product can be built in staged vertical slices.",
            "explicitly_not_in_skeleton": [],
        },
        ensure_ascii=True,
    )


def _drift_payload() -> str:
    return json.dumps(
        {
            "is_drift": False,
            "failed_criteria": [],
            "reasons": [],
            "offending_items": [],
        },
        ensure_ascii=True,
    )


def _gate_envelope() -> str:
    return json.dumps(
        {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://fake-codex/pass",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        },
        ensure_ascii=True,
    )


def _response_for_prompt(prompt: str) -> str:
    if "You generate short titles for workflow nodes." in prompt:
        return _node_title_payload(prompt)
    if "You are planning gates for one workflow node." in prompt:
        return _planning_payload()
    if "You are splitting a workflow node using WALKING SKELETON mode." in prompt:
        return _walking_skeleton_payload()
    if "You are splitting a workflow node using SLICE mode." in prompt:
        return _slice_payload()
    if "You are evaluating split drift." in prompt:
        return _drift_payload()
    if "You are executing one workflow gate." in prompt:
        return _gate_envelope()
    return "Completed task via fake Codex App Server."


def _serve_json_rpc() -> int:
    thread_counter = 0
    turn_counter = 0

    def _write_message(payload: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
        sys.stdout.flush()

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        request = json.loads(line)
        method = request.get("method")
        request_id = request.get("id")
        if method == "initialize":
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"userAgent": "fake-codex-app-server"},
            }
        elif method == "threads.create":
            thread_counter += 1
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {"thread_id": f"thread_{thread_counter}"},
            }
        elif method == "thread/start":
            thread_counter += 1
            thread_id = f"thread_{thread_counter}"
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "thread": {
                        "id": thread_id,
                        "preview": "",
                        "modelProvider": "fake",
                        "createdAt": 0,
                        "updatedAt": 0,
                        "status": "idle",
                        "path": None,
                        "cwd": "",
                        "cliVersion": "fake",
                        "source": "app-server",
                        "agentNickname": None,
                        "agentRole": None,
                        "gitInfo": None,
                        "name": None,
                        "turns": [],
                    }
                },
            }
        elif method == "thread/resume":
            params = request.get("params", {})
            thread_id = str(params.get("threadId", "thread_1"))
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "thread": {
                        "id": thread_id,
                        "preview": "",
                        "modelProvider": "fake",
                        "createdAt": 0,
                        "updatedAt": 0,
                        "status": "idle",
                        "path": None,
                        "cwd": "",
                        "cliVersion": "fake",
                        "source": "app-server",
                        "agentNickname": None,
                        "agentRole": None,
                        "gitInfo": None,
                        "name": None,
                        "turns": [],
                    }
                },
            }
        elif method == "turns.create":
            params = request.get("params", {})
            prompt = str(params.get("content", ""))
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "items": [{"type": "text", "content": _response_for_prompt(prompt)}]
                },
            }
        elif method == "turn/start":
            params = request.get("params", {})
            thread_id = str(params.get("threadId", "thread_1"))
            input_items = params.get("input", [])
            prompt = ""
            if isinstance(input_items, list):
                for item in input_items:
                    if isinstance(item, dict) and item.get("type") == "text":
                        prompt = str(item.get("text", ""))
                        break
            turn_counter += 1
            turn_id = f"turn_{turn_counter}"
            item_id = f"item_{turn_counter}"
            response_text = _response_for_prompt(prompt)
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "turn": {
                        "id": turn_id,
                        "items": [],
                        "status": "running",
                        "error": None,
                    }
                },
            }
            _write_message(response)
            _write_message(
                {
                    "jsonrpc": "2.0",
                    "method": "item/agentMessage/delta",
                    "params": {
                        "threadId": thread_id,
                        "turnId": turn_id,
                        "itemId": item_id,
                        "delta": response_text,
                    },
                }
            )
            _write_message(
                {
                    "jsonrpc": "2.0",
                    "method": "turn/completed",
                    "params": {
                        "threadId": thread_id,
                        "turn": {
                            "id": turn_id,
                            "items": [],
                            "status": "completed",
                            "error": None,
                        },
                    },
                }
            )
            continue
        else:
            response = {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"message": f"Unsupported method: {method}"},
            }
        _write_message(response)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "app-server":
        return _serve_json_rpc()
    return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
