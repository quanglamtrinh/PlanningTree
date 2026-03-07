from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from ..observability import snapshot_counters

router = APIRouter(prefix="/v1", tags=["metrics"])


@router.get("/metrics")
def get_metrics() -> dict[str, int]:
    return snapshot_counters()


@router.get("/worker-health")
def get_worker_health(request: Request, probe: bool = False) -> dict[str, Any]:
    runner = request.app.state.runner
    return {
        "split_worker": runner.orchestrator.worker_adapter.split_worker_status(
            probe=probe
        )
    }
