"""Codex App Server client over local stdio JSON-RPC."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from abc import ABC, abstractmethod
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class _TurnState:
    event: threading.Event = field(default_factory=threading.Event)
    stdout_parts: list[str] = field(default_factory=list)
    final_text: str | None = None
    error_message: str | None = None


class CodexTransportError(Exception):
    """Base error for transport failures."""

    def __init__(self, message: str, error_code: str = "transport_error"):
        super().__init__(message)
        self.error_code = error_code


class CodexTransportTimeout(CodexTransportError):
    """Transport call timed out."""

    def __init__(self, message: str = "Transport timeout"):
        super().__init__(message, "timeout")


class CodexTransportNotFound(CodexTransportError):
    """Transport binary or service not found."""

    def __init__(self, message: str = "Transport not found"):
        super().__init__(message, "not_found")


class CodexTransport(ABC):
    """Abstract transport for sending prompts to Codex."""

    @abstractmethod
    def start(self) -> None:
        """Initialize the transport."""

    @abstractmethod
    def stop(self) -> None:
        """Tear down the transport cleanly."""

    @abstractmethod
    def is_alive(self) -> bool:
        """Return True if the transport is ready to accept calls."""

    @abstractmethod
    def send_prompt(
        self,
        prompt: str,
        thread_id: str | None = None,
        timeout_sec: int = 120,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        """Send a prompt and return {"stdout": text, "thread_id": id}."""


class StdioTransport(CodexTransport):
    """Persistent child process running `codex app-server` over stdio."""

    def __init__(
        self,
        codex_cmd: str = "codex",
        api_key: str | None = None,
    ) -> None:
        self.codex_cmd = codex_cmd
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self._process: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._pending: dict[int, Future[dict[str, Any]]] = {}
        self._turn_states: dict[str, _TurnState] = {}
        self._next_id = 0
        self._lock = threading.Lock()
        self._prompt_lock = threading.Lock()
        self._initialized = False

    def start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return
        env = {**os.environ}
        if self.api_key:
            env["OPENAI_API_KEY"] = self.api_key
        try:
            self._process = subprocess.Popen(
                self._command_args(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                encoding="utf-8",
                env=env,
            )
        except FileNotFoundError as exc:
            raise CodexTransportNotFound(
                f"Codex binary not found at '{self.codex_cmd}': {exc}"
            ) from exc
        self._reader_thread = threading.Thread(target=self._read_loop, daemon=True)
        self._reader_thread.start()
        self._stderr_thread = threading.Thread(target=self._read_stderr_loop, daemon=True)
        self._stderr_thread.start()
        self._initialized = False
        logger.info("StdioTransport started (pid=%s)", self._process.pid)

    def stop(self) -> None:
        proc = self._process
        if proc is None:
            return
        self._process = None
        self._reader_thread = None
        self._stderr_thread = None
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        with self._lock:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(
                        CodexTransportError("Transport stopped", "stopped")
                    )
            self._pending.clear()
            for state in self._turn_states.values():
                if not state.error_message:
                    state.error_message = "Transport stopped"
                state.event.set()
            self._turn_states.clear()
        logger.info("StdioTransport stopped")

    def is_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def send_prompt(
        self,
        prompt: str,
        thread_id: str | None = None,
        timeout_sec: int = 120,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        if not self.is_alive():
            raise CodexTransportNotFound("StdioTransport process is not alive")
        with self._prompt_lock:
            return self._send_prompt_modern(prompt, thread_id=thread_id, timeout_sec=timeout_sec, cwd=cwd)

    def _command_args(self) -> list[str]:
        command = str(self.codex_cmd or "").strip()
        if command.lower().endswith(".py"):
            return [sys.executable, command, "app-server"]
        return [command or "codex", "app-server"]

    def _rpc(
        self,
        method: str,
        params: dict[str, Any],
        timeout: int = 30,
    ) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            request_id = self._next_id

        future: Future[dict[str, Any]] = Future()
        self._pending[request_id] = future
        request_line = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            },
            ensure_ascii=True,
        )

        proc = self._process
        if proc is None or proc.stdin is None:
            self._pending.pop(request_id, None)
            raise CodexTransportNotFound("StdioTransport process is not alive")

        try:
            proc.stdin.write(request_line + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self._pending.pop(request_id, None)
            raise CodexTransportError(
                f"Failed to write to stdin: {exc}",
                "io_error",
            ) from exc

        try:
            return future.result(timeout=timeout)
        except TimeoutError as exc:
            self._pending.pop(request_id, None)
            raise CodexTransportTimeout(
                f"RPC '{method}' timed out after {timeout}s"
            ) from exc

    def _send_prompt_modern(
        self,
        prompt: str,
        *,
        thread_id: str | None,
        timeout_sec: int,
        cwd: str | None,
    ) -> dict[str, Any]:
        self._initialize_session(timeout_sec)

        resolved_thread_id = thread_id
        if resolved_thread_id:
            response = self._rpc(
                "thread/resume",
                {
                    "threadId": resolved_thread_id,
                    "cwd": cwd or None,
                    "approvalPolicy": "never",
                    "sandbox": "danger-full-access",
                    "persistExtendedHistory": False,
                },
                timeout=min(10, timeout_sec),
            )
        else:
            response = self._rpc(
                "thread/start",
                {
                    "cwd": cwd or None,
                    "approvalPolicy": "never",
                    "sandbox": "danger-full-access",
                    "experimentalRawEvents": False,
                    "persistExtendedHistory": False,
                },
                timeout=min(10, timeout_sec),
            )
        resolved_thread_id = self._extract_thread_id(response)

        turn_response = self._rpc(
            "turn/start",
            {
                "threadId": resolved_thread_id,
                "cwd": cwd or None,
                "approvalPolicy": "never",
                "sandboxPolicy": {"type": "dangerFullAccess"},
                "input": [
                    {
                        "type": "text",
                        "text": prompt,
                        "text_elements": [],
                    }
                ],
            },
            timeout=min(30, timeout_sec),
        )
        turn = turn_response.get("turn", {})
        if not isinstance(turn, dict):
            raise CodexTransportError("turn/start returned invalid response", "rpc_error")
        turn_id = turn.get("id")
        if not isinstance(turn_id, str) or not turn_id.strip():
            raise CodexTransportError("turn/start did not return a turn id", "rpc_error")

        stdout = self._wait_for_turn_output(turn_id, timeout_sec)
        return {"stdout": stdout, "thread_id": resolved_thread_id}

    def _initialize_session(self, timeout_sec: int) -> None:
        if self._initialized:
            return
        self._rpc(
            "initialize",
            {
                "clientInfo": {
                    "name": "PlanningTree",
                    "version": "0.1.0",
                },
                "capabilities": None,
            },
            timeout=min(10, timeout_sec),
        )
        self._initialized = True

    def _extract_thread_id(self, payload: dict[str, Any]) -> str:
        thread = payload.get("thread", {})
        if isinstance(thread, dict):
            thread_id = thread.get("id")
            if isinstance(thread_id, str) and thread_id.strip():
                return thread_id
        thread_id = payload.get("thread_id")
        if isinstance(thread_id, str) and thread_id.strip():
            return thread_id
        raise CodexTransportError("App server did not return a thread id", "rpc_error")

    def _get_turn_state(self, turn_id: str) -> _TurnState:
        with self._lock:
            state = self._turn_states.get(turn_id)
            if state is None:
                state = _TurnState()
                self._turn_states[turn_id] = state
            return state

    def _wait_for_turn_output(self, turn_id: str, timeout_sec: int) -> str:
        state = self._get_turn_state(turn_id)
        if not state.event.wait(timeout_sec):
            with self._lock:
                self._turn_states.pop(turn_id, None)
            raise CodexTransportTimeout(f"turn/start timed out after {timeout_sec}s")

        with self._lock:
            self._turn_states.pop(turn_id, None)

        if state.error_message:
            raise CodexTransportError(state.error_message, "rpc_error")
        if state.stdout_parts:
            return "".join(state.stdout_parts)
        return state.final_text or ""

    def _handle_notification(self, method: str, params: Any) -> None:
        if not isinstance(params, dict):
            return

        if method == "item/agentMessage/delta":
            turn_id = params.get("turnId")
            delta = params.get("delta")
            if isinstance(turn_id, str) and isinstance(delta, str):
                state = self._get_turn_state(turn_id)
                state.stdout_parts.append(delta)
            return

        if method == "item/completed":
            turn_id = params.get("turnId")
            item = params.get("item", {})
            if not isinstance(turn_id, str) or not isinstance(item, dict):
                return
            if item.get("type") != "agentMessage":
                return
            text = item.get("text")
            if isinstance(text, str):
                state = self._get_turn_state(turn_id)
                if not state.stdout_parts:
                    state.final_text = text
            return

        if method == "turn/completed":
            turn = params.get("turn", {})
            if not isinstance(turn, dict):
                return
            turn_id = turn.get("id")
            if not isinstance(turn_id, str):
                return
            state = self._get_turn_state(turn_id)
            status = str(turn.get("status", "")).strip().lower()
            error = turn.get("error")
            if status == "failed":
                if isinstance(error, dict):
                    message = error.get("message")
                    if isinstance(message, str) and message.strip():
                        state.error_message = message
                    else:
                        state.error_message = json.dumps(error, ensure_ascii=True)
                else:
                    state.error_message = "App server turn failed"
            state.event.set()
            return

    def _read_loop(self) -> None:
        proc = self._process
        if proc is None or proc.stdout is None:
            return
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("StdioTransport: non-JSON line: %s", line[:200])
                    continue

                message_id = message.get("id")
                if message_id is not None and message_id in self._pending:
                    future = self._pending.pop(message_id)
                    if "error" in message:
                        error = message["error"]
                        future.set_exception(
                            CodexTransportError(
                                error.get("message", "RPC error"),
                                "rpc_error",
                            )
                        )
                    else:
                        future.set_result(message.get("result", {}))
                    continue

                method = message.get("method")
                if isinstance(method, str):
                    self._handle_notification(method, message.get("params"))
        except Exception:
            logger.debug("StdioTransport reader loop exited", exc_info=True)
        finally:
            with self._lock:
                for future in list(self._pending.values()):
                    if not future.done():
                        future.set_exception(
                            CodexTransportError("Reader loop ended", "reader_closed")
                        )
                self._pending.clear()
                for state in self._turn_states.values():
                    if not state.error_message:
                        state.error_message = "Reader loop ended"
                    state.event.set()
                self._turn_states.clear()

    def _read_stderr_loop(self) -> None:
        proc = self._process
        if proc is None or proc.stderr is None:
            return
        try:
            for raw_line in proc.stderr:
                line = raw_line.rstrip()
                if not line:
                    continue
                logger.debug("StdioTransport stderr: %s", line[:500])
        except Exception:
            logger.debug("StdioTransport stderr loop exited", exc_info=True)


class CodexAppClient:
    """High-level client wrapping a CodexTransport."""

    def __init__(self, transport: CodexTransport) -> None:
        self._transport = transport
        self._started = False

    def start(self) -> None:
        self._transport.start()
        self._started = True

    def stop(self) -> None:
        if self._started:
            self._transport.stop()
            self._started = False

    def restart(self) -> None:
        self.stop()
        self.start()

    def is_alive(self) -> bool:
        return self._started and self._transport.is_alive()

    def status(self) -> dict[str, Any]:
        return {
            "client_class": type(self).__name__,
            "transport_class": type(self._transport).__name__,
            "client_started": self._started,
            "client_alive": self.is_alive(),
        }

    def probe(self, timeout_sec: int = 10, cwd: str | None = None) -> dict[str, Any]:
        response = self.send_prompt(
            "Reply with the exact text OK.",
            timeout_sec=max(1, int(timeout_sec)),
            cwd=cwd,
        )
        stdout = str(response.get("stdout", ""))
        return {
            "ok": True,
            "thread_id": response.get("thread_id"),
            "stdout_preview": stdout[:120],
        }

    def send_prompt(
        self,
        prompt: str,
        thread_id: str | None = None,
        timeout_sec: int = 120,
        cwd: str | None = None,
    ) -> dict[str, Any]:
        if not self.is_alive():
            self.start()
        return self._transport.send_prompt(
            prompt,
            thread_id=thread_id,
            timeout_sec=timeout_sec,
            cwd=cwd,
        )
