"""Security overview, scan, finding, device, and run history routes."""

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import security

logger = logging.getLogger("nexus")

router = APIRouter(tags=["security"])


class PortScanRequest(BaseModel):
    target: str = Field(min_length=3, max_length=64)
    authorized: bool = False


class FindingUpdate(BaseModel):
    status: Literal["open", "dismissed"]


class DeviceUpdate(BaseModel):
    trusted: bool | None = None
    label: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = Field(default=None, max_length=8)


@router.get("/api/security")
async def security_overview():
    return await asyncio.to_thread(security.overview)


@router.post("/api/security/scan")
async def security_scan():
    if security.scan_lock.locked():
        raise HTTPException(status_code=409, detail="A scan is already running.")

    async with security.scan_lock:
        try:
            result = await security.run_quick_scan()
        except Exception:
            logger.exception("Security scan failed")
            raise HTTPException(
                status_code=500,
                detail="Security scan failed. See server log.",
            )

    return result


@router.post("/api/security/portscan")
async def security_portscan(request: PortScanRequest):
    if security.scan_lock.locked():
        raise HTTPException(status_code=409, detail="A scan is already running.")

    async with security.scan_lock:
        try:
            return await security.run_port_scan(request.target, request.authorized)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error))
        except Exception:
            logger.exception("Port scan failed")
            raise HTTPException(
                status_code=500,
                detail="Port scan failed. See server log.",
            )


@router.get("/api/security/findings")
async def security_findings(
    status: Literal["open", "dismissed", "resolved"] = "open",
):
    return {"findings": await asyncio.to_thread(security.list_findings, status)}


@router.patch("/api/security/findings/{finding_id}")
async def security_finding_update(finding_id: int, request: FindingUpdate):
    finding = await asyncio.to_thread(
        security.update_finding, finding_id, request.status
    )

    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found.")

    return finding


@router.get("/api/security/devices")
async def security_devices():
    return {"devices": await asyncio.to_thread(security.list_devices)}


@router.patch("/api/security/devices/{mac}")
async def security_device_update(mac: str, request: DeviceUpdate):
    device = await asyncio.to_thread(
        security.update_device,
        mac,
        request.trusted,
        request.label,
        request.note,
        request.tags,
    )

    if device is None:
        raise HTTPException(status_code=404, detail="Device not found.")

    return device


@router.get("/api/security/runs")
async def security_runs(limit: int = 15):
    return {
        "runs": await asyncio.to_thread(
            security.list_runs, max(1, min(limit, 100))
        )
    }
