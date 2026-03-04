"""Codex App Server client — transport abstraction + JSON-RPC/HTTP facade.

Provides CodexAppClient as a drop-in replacement for subprocess.run([codex, "exec", prompt]).
Two transports are available:
  - StdioTransport: JSON-RPC 2.0 over stdio (codex app-server --json-rpc child process)
  - HttpTransport:  OpenAI Responses API fallback (when stdio binary is unavailable)
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import uuid
from abc import ABC, abstractmethod
from concurrent.futures import Future
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Transport protocol (ABC)
# ---------------------------------------------------------------------------

class CodexTransport(ABC):
    """Abstract transport for sending prompts to Codex."""

    @abstractmethod
    def start(self) -> None:
        """Initialize the transport (spawn process, create HTTP client, etc.)."""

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
    ) -> dict[str, Any]:
        """Send a prompt and return ``{"stdout": text, "thread_id": id}``."""


# ---------------------------------------------------------------------------
# StdioTransport — JSON-RPC 2.0 over stdio
# ---------------------------------------------------------------------------

class StdioTransport(CodexTransport):
    """Persistent child process running ``codex app-server --json-rpc``."""

    def __init__(
        self,
        codex_cmd: str = "codex",
        api_key: str | None = None,
    ) -> None:
        self.codex_cmd = codex_cmd
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self._process: subprocess.Popen[str] | None = None
        self._reader_thread: threading.Thread | None = None
        self._pending: dict[int, Future[dict[str, Any]]] = {}
        self._next_id = 0
        self._lock = threading.Lock()

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        if self._process is not None and self._process.poll() is None:
            return  # already running
        env = {**os.environ}
        if self.api_key:
            env["OPENAI_API_KEY"] = self.api_key
        try:
            self._process = subprocess.Popen(
                [self.codex_cmd, "app-server", "--json-rpc"],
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
            )
        self._reader_thread = threading.Thread(
            target=self._read_loop, daemon=True
        )
        self._reader_thread.start()
        logger.info("StdioTransport started (pid=%s)", self._process.pid)

    def stop(self) -> None:
        proc = self._process
        if proc is None:
            return
        self._process = None
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        # Fail any pending futures.
        with self._lock:
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(
                        CodexTransportError("Transport stopped", "stopped")
                    )
            self._pending.clear()
        logger.info("StdioTransport stopped")

    def is_alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    # -- public API ----------------------------------------------------------

    def send_prompt(
        self,
        prompt: str,
        thread_id: str | None = None,
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        if not self.is_alive():
            raise CodexTransportNotFound("StdioTransport process is not alive")

        # Create a thread if none provided.
        if not thread_id:
            try:
                resp = self._rpc("threads.create", {}, timeout=min(10, timeout_sec))
                thread_id = resp.get("thread_id", str(uuid.uuid4()))
            except CodexTransportError:
                thread_id = str(uuid.uuid4())

        # Send prompt as a turn.
        turn = self._rpc(
            "turns.create",
            {"thread_id": thread_id, "content": prompt},
            timeout=timeout_sec,
        )

        # Extract text content from response items.
        text_parts: list[str] = []
        for item in turn.get("items", []):
            if isinstance(item, dict) and item.get("type") == "text":
                content = item.get("content", "")
                if isinstance(content, str):
                    text_parts.append(content)

        return {"stdout": "".join(text_parts), "thread_id": thread_id}

    # -- JSON-RPC internals --------------------------------------------------

    def _rpc(
        self,
        method: str,
        params: dict[str, Any],
        timeout: int = 30,
    ) -> dict[str, Any]:
        with self._lock:
            self._next_id += 1
            req_id = self._next_id

        future: Future[dict[str, Any]] = Future()
        self._pending[req_id] = future

        request_line = json.dumps(
            {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
            ensure_ascii=True,
        )

        proc = self._process
        if proc is None or proc.stdin is None:
            self._pending.pop(req_id, None)
            raise CodexTransportNotFound("StdioTransport process is not alive")

        try:
            proc.stdin.write(request_line + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self._pending.pop(req_id, None)
            raise CodexTransportError(
                f"Failed to write to stdin: {exc}", "io_error"
            )

        try:
            return future.result(timeout=timeout)
        except TimeoutError:
            self._pending.pop(req_id, None)
            raise CodexTransportTimeout(
                f"RPC '{method}' timed out after {timeout}s"
            )

    def _read_loop(self) -> None:
        """Background thread: read JSONL responses from stdout."""
        proc = self._process
        if proc is None or proc.stdout is None:
            return
        try:
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("StdioTransport: non-JSON line: %s", line[:200])
                    continue

                msg_id = msg.get("id")
                if msg_id is not None and msg_id in self._pending:
                    future = self._pending.pop(msg_id)
                    if "error" in msg:
                        err = msg["error"]
                        future.set_exception(
                            CodexTransportError(
                                err.get("message", "RPC error"),
                                "rpc_error",
                            )
                        )
                    else:
                        future.set_result(msg.get("result", {}))
        except Exception:
            logger.debug("StdioTransport reader loop exited", exc_info=True)
        finally:
            # Fail any remaining pending futures.
            with self._lock:
                for future in list(self._pending.values()):
                    if not future.done():
                        future.set_exception(
                            CodexTransportError("Reader loop ended", "reader_closed")
                        )
                self._pending.clear()


# ---------------------------------------------------------------------------
# HttpTransport — OpenAI Responses API fallback
# ---------------------------------------------------------------------------

class HttpTransport(CodexTransport):
    """Fallback when ``codex app-server`` stdio mode is not available.

    Uses OpenAI Responses API directly via the ``openai`` Python SDK.
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "codex-mini-latest",
    ) -> None:
        self._api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        self.model = model
        self._client: Any = None  # openai.OpenAI instance (lazy import)

    def start(self) -> None:
        try:
            from openai import OpenAI  # noqa: F811 — lazy import
        except ImportError:
            raise CodexTransportError(
                "openai package not installed. Install with: pip install openai",
                "dependency_missing",
            )
        self._client = OpenAI(api_key=self._api_key)
        logger.info("HttpTransport started (model=%s)", self.model)

    def stop(self) -> None:
        self._client = None
        logger.info("HttpTransport stopped")

    def is_alive(self) -> bool:
        return self._client is not None

    def send_prompt(
        self,
        prompt: str,
        thread_id: str | None = None,
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        if not self.is_alive():
            raise CodexTransportNotFound("HttpTransport not started")

        kwargs: dict[str, Any] = {"model": self.model, "input": prompt}
        if thread_id:
            kwargs["previous_response_id"] = thread_id

        try:
            response = self._client.responses.create(
                **kwargs, timeout=timeout_sec
            )
        except Exception as exc:
            msg = str(exc).lower()
            if "timeout" in msg or "timed out" in msg:
                raise CodexTransportTimeout(str(exc))
            raise CodexTransportError(str(exc), "api_error")

        # Extract text from response output.
        text_parts: list[str] = []
        for item in response.output:
            if item.type == "message":
                for content_block in item.content:
                    if hasattr(content_block, "text"):
                        text_parts.append(content_block.text)

        return {"stdout": "".join(text_parts), "thread_id": response.id}


# ---------------------------------------------------------------------------
# CodexAppClient — facade
# ---------------------------------------------------------------------------

class CodexAppClient:
    """High-level client wrapping a ``CodexTransport``.

    Drop-in replacement for ``subprocess.run([codex, "exec", prompt])``.
    Returns ``{"stdout": text, "thread_id": id}`` from ``send_prompt()``.
    """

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

    def is_alive(self) -> bool:
        return self._started and self._transport.is_alive()

    def send_prompt(
        self,
        prompt: str,
        thread_id: str | None = None,
        timeout_sec: int = 120,
    ) -> dict[str, Any]:
        if not self.is_alive():
            self.start()
        return self._transport.send_prompt(
            prompt, thread_id=thread_id, timeout_sec=timeout_sec
        )
