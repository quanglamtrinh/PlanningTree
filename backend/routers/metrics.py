from __future__ import annotations

from fastapi import APIRouter

from ..observability import snapshot_counters

router = APIRouter(prefix="/v1", tags=["metrics"])


@router.get("/metrics")
def get_metrics() -> dict[str, int]:
    return snapshot_counters()

