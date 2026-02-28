from __future__ import annotations

import json
import os
from pathlib import Path
from datetime import datetime, timezone


def _utc_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


class LockManager:
    def __init__(self, project_root_resolver, stale_timeout_seconds: int = 60) -> None:
        self._resolve_project_root = project_root_resolver
        self.stale_timeout_seconds = stale_timeout_seconds

    def _lock_path(self, project_id: str) -> Path:
        return self._resolve_project_root(project_id) / ".gate.lock"

    def _read_lock(self, lock_path: Path) -> dict | None:
        if not lock_path.exists():
            return None
        try:
            return json.loads(lock_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def _is_stale(self, lock_data: dict) -> bool:
        heartbeat_ts = float(lock_data.get("heartbeat_ts", 0))
        return _utc_ts() - heartbeat_ts > self.stale_timeout_seconds

    def _stale_duration(self, lock_data: dict) -> float:
        heartbeat_ts = float(lock_data.get("heartbeat_ts", 0))
        return max(0.0, _utc_ts() - heartbeat_ts)

    def acquire(
        self,
        project_id: str,
        lock_owner_id: str,
        running_gate_id: str | None = None,
        blocking_action: str | None = None,
        blocking_node_id: str | None = None,
        retry_hint: str | None = None,
    ) -> tuple[bool, str | None, dict | None]:
        lock_path = self._lock_path(project_id)
        lock_path.parent.mkdir(parents=True, exist_ok=True)

        reclaimed_info: dict | None = None
        existing = self._read_lock(lock_path)
        if existing is not None:
            if self._is_stale(existing):
                try:
                    reclaimed_info = {
                        "previous_owner": existing.get("lock_owner_id"),
                        "previous_running_gate_id": existing.get("running_gate_id"),
                        "stale_duration_seconds": round(self._stale_duration(existing), 3),
                    }
                    lock_path.unlink(missing_ok=True)
                except Exception:
                    return False, existing.get("running_gate_id"), None
            else:
                return False, existing.get("running_gate_id"), None

        payload = {
            "lock_owner_id": lock_owner_id,
            "running_gate_id": running_gate_id,
            "blocking_action": blocking_action,
            "blocking_node_id": blocking_node_id,
            "retry_hint": retry_hint or "wait_completion",
            "heartbeat_ts": _utc_ts(),
        }
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle)
                handle.flush()
                os.fsync(handle.fileno())
            return True, None, reclaimed_info
        except FileExistsError:
            existing = self._read_lock(lock_path)
            return False, existing.get("running_gate_id") if existing else None, None

    def lock_info(self, project_id: str) -> dict | None:
        return self._read_lock(self._lock_path(project_id))

    def heartbeat(self, project_id: str, lock_owner_id: str) -> bool:
        lock_path = self._lock_path(project_id)
        existing = self._read_lock(lock_path)
        if existing is None or existing.get("lock_owner_id") != lock_owner_id:
            return False
        existing["heartbeat_ts"] = _utc_ts()
        lock_path.write_text(json.dumps(existing), encoding="utf-8")
        return True

    def release(self, project_id: str, lock_owner_id: str) -> None:
        lock_path = self._lock_path(project_id)
        existing = self._read_lock(lock_path)
        if existing is None:
            return
        if existing.get("lock_owner_id") != lock_owner_id:
            return
        lock_path.unlink(missing_ok=True)
