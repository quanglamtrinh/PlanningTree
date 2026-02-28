from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

router = APIRouter(prefix="/v1", tags=["events"])


def _storage(request: Request):
    return request.app.state.storage


def _event_broker(request: Request):
    return request.app.state.event_broker


def _format_sse(payload: dict, event_id: int | None = None) -> str:
    lines = []
    if event_id is not None:
        lines.append(f"id: {event_id}")
    lines.append("event: message")
    lines.append(f"data: {json.dumps(payload, ensure_ascii=True)}")
    return "\n".join(lines) + "\n\n"


@router.get("/projects/{project_id}/events")
async def stream_events(project_id: str, request: Request, from_seq: int | None = None):
    last_event_id = request.headers.get("Last-Event-ID")
    start_seq = 0
    if from_seq is not None:
        start_seq = from_seq
    elif last_event_id:
        try:
            start_seq = int(last_event_id)
        except ValueError:
            start_seq = 0

    async def event_generator() -> AsyncGenerator[str, None]:
        storage = _storage(request)
        broker = _event_broker(request)

        backlog = storage.iter_audit_since(project_id, start_seq)
        for event in backlog:
            yield _format_sse(payload=event, event_id=event.get("seq"))

        queue = broker.subscribe(project_id)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                    yield _format_sse(payload=event, event_id=event.get("seq"))
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            broker.unsubscribe(project_id, queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
