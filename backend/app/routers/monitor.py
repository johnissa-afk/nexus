"""System Monitor snapshot, history, and threshold routes."""

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import monitor

router = APIRouter(tags=["monitor"])


class MonitorThresholds(BaseModel):
    cpu_warn: float = Field(ge=1, le=100)
    cpu_crit: float = Field(ge=1, le=100)
    memory_warn: float = Field(ge=1, le=100)
    memory_crit: float = Field(ge=1, le=100)
    disk_warn: float = Field(ge=1, le=100)
    disk_crit: float = Field(ge=1, le=100)


@router.get("/api/monitor")
async def monitor_snapshot():
    snapshot = await asyncio.to_thread(monitor.snapshot)
    samples = await asyncio.to_thread(monitor.history)

    return {"snapshot": snapshot, "samples": samples}


@router.get("/api/monitor/history")
async def monitor_history():
    samples = await asyncio.to_thread(monitor.history)
    return {"samples": samples}


@router.get("/api/monitor/thresholds")
async def monitor_thresholds():
    values = await asyncio.to_thread(monitor.get_thresholds)
    return {"thresholds": values}


@router.put("/api/monitor/thresholds")
async def update_monitor_thresholds(request: MonitorThresholds):
    try:
        values = await asyncio.to_thread(
            monitor.set_thresholds, request.model_dump()
        )
    except ValueError as error:
        raise HTTPException(400, str(error)) from error

    return {"thresholds": values}
