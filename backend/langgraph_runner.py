from __future__ import annotations

import asyncio
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .models import new_id
from .observability import get_logger, inc
from .orchestrator import ConflictError


@dataclass
class RunnerResult:
    payload: dict[str, Any]
    events: list[dict[str, Any]]


class EventBroker:
    def __init__(self) -> None:
        self._queues: dict[str, set[asyncio.Queue]] = defaultdict(set)

    def publish(self, project_id: str, events: list[dict[str, Any]]) -> None:
        if not events:
            return
        for queue in list(self._queues.get(project_id, set())):
            for event in events:
                queue.put_nowait(event)

    def subscribe(self, project_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue()
        self._queues[project_id].add(queue)
        return queue

    def unsubscribe(self, project_id: str, queue: asyncio.Queue) -> None:
        if project_id not in self._queues:
            return
        self._queues[project_id].discard(queue)
        if not self._queues[project_id]:
            self._queues.pop(project_id, None)


class LangGraphRunner:
    """
    Thin execution layer:
    - Delegates business logic to orchestrator.
    - Owns lock lifecycle, retries, and heartbeat timing.
    - Owns event publication for SSE streaming.
    """

    RETRY_ATTEMPTS = 3
    RETRY_BACKOFF_SECONDS = [1, 2, 4]
    HEARTBEAT_INTERVAL_SECONDS = 10

    def __init__(self, orchestrator, storage, event_broker: EventBroker, lock_manager) -> None:
        self.orchestrator = orchestrator
        self.storage = storage
        self.event_broker = event_broker
        self.lock_manager = lock_manager
        self.logger = get_logger("planningtree.runner")

    def _checkpoint(self, project_id: str, action: str, payload: dict[str, Any]) -> None:
        self.storage.write_runtime_checkpoint(
            project_id,
            {
                "action": action,
                "payload": payload,
            },
        )

    def _publish_markers(self, project_id: str, blueprints: list[dict[str, Any]]) -> list[dict[str, Any]]:
        events = self.storage.append_raw_marker_events(project_id, blueprints)
        self.event_broker.publish(project_id, events)
        return events

    def _find_client_dedup_run(
        self, snapshot: dict[str, Any], node_id: str, gate_id: str, client_idempotency_key: str
    ) -> dict[str, Any] | None:
        for run in snapshot.get("gate_runs", []):
            run_client_key = run.get("idempotency_key_client", run.get("idempotency_key"))
            if (
                run_client_key == client_idempotency_key
                and run.get("node_id") == node_id
                and run.get("gate_id") == gate_id
                and str(run.get("status", "")).upper() != "IN_PROGRESS"
            ):
                return run
        return None

    def _start_heartbeat(self, project_id: str, lock_owner_id: str) -> tuple[threading.Event, threading.Thread]:
        stop_event = threading.Event()

        def _loop() -> None:
            while not stop_event.wait(self.HEARTBEAT_INTERVAL_SECONDS):
                self.lock_manager.heartbeat(project_id, lock_owner_id)

        thread = threading.Thread(target=_loop, daemon=True)
        thread.start()
        return stop_event, thread

    def create_project(
        self,
        name: str,
        workspace_root: str,
        original_intent: str | None = None,
        why: str | None = None,
        root_prompt: str | None = None,
        root_context: dict[str, Any] | None = None,
    ) -> RunnerResult:
        project_id = self.orchestrator.create_project(
            name=name,
            workspace_root=workspace_root,
            original_intent=original_intent,
            why=why,
            root_prompt=root_prompt,
            root_context=root_context,
        )
        self._checkpoint(project_id, "create_project", {"name": name})
        payload = {"project_id": project_id}
        return RunnerResult(payload=payload, events=[])

    def list_projects(self) -> RunnerResult:
        return RunnerResult(payload={"projects": self.orchestrator.list_projects()}, events=[])

    def get_snapshot(self, project_id: str) -> RunnerResult:
        snapshot = self.orchestrator.get_snapshot(project_id)
        return RunnerResult(payload=snapshot, events=[])

    def create_node(self, project_id: str, **kwargs: Any) -> RunnerResult:
        self._checkpoint(project_id, "create_node:start", {"args": kwargs})
        result = self.orchestrator.create_node(project_id=project_id, **kwargs)
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "create_node:done", {"node_id": result.get("node_id")})
        return RunnerResult(payload=result, events=events)

    def update_node(self, project_id: str, node_id: str, prompt: str) -> RunnerResult:
        self._checkpoint(project_id, "update_node:start", {"node_id": node_id})
        result = self.orchestrator.update_node_prompt(project_id, node_id, prompt)
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "update_node:done", {"node_id": node_id})
        return RunnerResult(payload=result, events=events)

    def split_node(
        self,
        project_id: str,
        node_id: str,
        mode: str,
        prompt_override: str | None = None,
    ) -> RunnerResult:
        self._checkpoint(project_id, "split_node:start", {"node_id": node_id, "mode": mode})
        result = self.orchestrator.split_node(
            project_id=project_id,
            node_id=node_id,
            mode=mode,
            prompt_override=prompt_override,
        )
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "split_node:done", {"node_id": node_id, "mode": mode})
        return RunnerResult(payload=result, events=events)

    def plan_gates(self, project_id: str, node_id: str) -> RunnerResult:
        self._checkpoint(project_id, "plan_gates:start", {"node_id": node_id})
        result = self.orchestrator.plan_gates(project_id, node_id)
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "plan_gates:done", {"node_id": node_id})
        return RunnerResult(payload=result, events=events)

    def run_gate(
        self, project_id: str, node_id: str, gate_id: str, idempotency_key: str
    ) -> RunnerResult:
        self._checkpoint(
            project_id,
            "run_gate:start",
            {"node_id": node_id, "gate_id": gate_id, "idempotency_key_client": idempotency_key},
        )

        snapshot = self.orchestrator.get_snapshot(project_id)
        existing_client_run = self._find_client_dedup_run(
            snapshot, node_id, gate_id, idempotency_key
        )
        if existing_client_run is not None:
            payload = {
                "run_id": existing_client_run.get("run_id"),
                "deduplicated": True,
                "gate_status": existing_client_run.get("status"),
                "requires_replan": bool(existing_client_run.get("requires_replan", False)),
                "impacted_node_ids": list(existing_client_run.get("impacted_node_ids", [])),
                "snapshot_version": snapshot.get("snapshot_version"),
                "last_audit_seq": snapshot.get("last_audit_seq"),
                "events": [],
            }
            return RunnerResult(payload=payload, events=[])

        lock_owner_id = new_id("lock")
        acquired, running_gate_id, reclaimed_info = self.lock_manager.acquire(
            project_id, lock_owner_id, running_gate_id=gate_id
        )
        if not acquired:
            raise ConflictError(
                "A gate is already running",
                running_gate_id=running_gate_id,
                reason="gate_already_running",
            )

        marker_events: list[dict[str, Any]] = []
        if reclaimed_info:
            marker_events = self._publish_markers(
                project_id,
                [
                    {
                        "type": "LOCK_RECLAIMED",
                        "payload": {
                            "previous_owner": reclaimed_info.get("previous_owner"),
                            "previous_running_gate_id": reclaimed_info.get("previous_running_gate_id"),
                            "stale_duration_seconds": reclaimed_info.get("stale_duration_seconds"),
                            "phase_marker": "lock_reclaimed",
                        },
                    }
                ],
            )
            inc("lock_reclaim_total")

        # One checkpoint per client request before retries.
        self.storage.create_gate_checkpoint(
            project_id,
            gate_id,
            int(snapshot.get("snapshot_version", 0)),
        )

        stop_event, heartbeat_thread = self._start_heartbeat(project_id, lock_owner_id)
        try:
            final_payload: dict[str, Any] | None = None
            all_events: list[dict[str, Any]] = list(marker_events)
            for attempt in range(1, self.RETRY_ATTEMPTS + 1):
                internal_key = f"{idempotency_key}::attempt_{attempt}"
                result = self.orchestrator.run_gate(
                    project_id=project_id,
                    node_id=node_id,
                    gate_id=gate_id,
                    internal_idempotency_key=internal_key,
                    idempotency_key_client=idempotency_key,
                    attempt_no=attempt,
                )
                run_events = result.get("events", [])
                self.event_broker.publish(project_id, run_events)
                all_events.extend(run_events)
                final_payload = result

                gate_status = str(result.get("gate_status", ""))
                blocker_type = result.get("blocker_type")
                if not self.orchestrator.should_retry(gate_status, blocker_type):
                    break

                if attempt >= self.RETRY_ATTEMPTS:
                    break

                retry_marker_events = self._publish_markers(
                    project_id,
                    [
                        {
                            "type": "RETRY_ATTEMPT",
                            "node_id": node_id,
                            "gate_id": gate_id,
                            "payload": {
                                "attempt": attempt,
                                "next_attempt": attempt + 1,
                                "backoff_seconds": self.RETRY_BACKOFF_SECONDS[attempt - 1],
                                "reason": gate_status if blocker_type is None else blocker_type,
                                "phase_marker": "retry_attempt",
                            },
                        }
                    ],
                )
                all_events.extend(retry_marker_events)
                inc("gate_retry_total")
                time.sleep(self.RETRY_BACKOFF_SECONDS[attempt - 1])

            if final_payload is None:
                raise RuntimeError("Gate run produced no result")
            final_payload["events"] = all_events
            self._checkpoint(
                project_id,
                "run_gate:done",
                {
                    "node_id": node_id,
                    "gate_id": gate_id,
                    "run_id": final_payload.get("run_id"),
                    "gate_status": final_payload.get("gate_status"),
                },
            )
            return RunnerResult(payload=final_payload, events=all_events)
        finally:
            stop_event.set()
            heartbeat_thread.join(timeout=2)
            self.lock_manager.release(project_id, lock_owner_id)

    def close_node(self, project_id: str, node_id: str) -> RunnerResult:
        self._checkpoint(project_id, "close_node:start", {"node_id": node_id})
        result = self.orchestrator.close_node(project_id, node_id)
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "close_node:done", {"node_id": node_id})
        return RunnerResult(payload=result, events=events)

    def reset_project(self, project_id: str) -> RunnerResult:
        self._checkpoint(project_id, "reset_project:start", {})
        result = self.orchestrator.reset_project(project_id)
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "reset_project:done", {})
        return RunnerResult(payload=result, events=events)

    def rollback(self, project_id: str, target_gate_id: str) -> RunnerResult:
        self._checkpoint(project_id, "rollback:start", {"target_gate_id": target_gate_id})
        result = self.orchestrator.rollback(project_id, target_gate_id)
        events = result.get("events", [])
        self.event_broker.publish(project_id, events)
        self._checkpoint(project_id, "rollback:done", {"target_gate_id": target_gate_id})
        return RunnerResult(payload=result, events=events)
