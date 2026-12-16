"""Alert rule management and event history routes."""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import alerts

router = APIRouter(tags=["alerts"])


class AlertRuleBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    metric: str = Field(min_length=1, max_length=40)
    operator: Literal[">", ">=", "<", "<=", "event"] = ">"
    threshold: float = 0
    duration_seconds: int = Field(default=0, ge=0, le=86400)
    action: Literal["notify", "automation"] = "notify"
    automation_id: str | None = Field(default=None, max_length=64)
    enabled: bool = True
    cooldown_seconds: int = Field(default=1800, ge=0, le=604800)


class AlertRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    metric: str | None = Field(default=None, min_length=1, max_length=40)
    operator: Literal[">", ">=", "<", "<=", "event"] | None = None
    threshold: float | None = None
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)
    action: Literal["notify", "automation"] | None = None
    automation_id: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None
    cooldown_seconds: int | None = Field(default=None, ge=0, le=604800)


@router.get("/api/alerts/rules")
async def alert_rules():
    return {"rules": await asyncio.to_thread(alerts.list_rules)}


@router.post("/api/alerts/rules", status_code=201)
async def alert_rule_create(request: AlertRuleBody):
    try:
        rule = await asyncio.to_thread(
            alerts.create_rule,
            request.name,
            request.metric,
            request.operator,
            request.threshold,
            request.duration_seconds,
            request.action,
            request.automation_id,
            request.enabled,
            request.cooldown_seconds,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {"rule": rule}


@router.patch("/api/alerts/rules/{rule_id}")
async def alert_rule_update(rule_id: int, request: AlertRuleUpdate):
    patch = request.model_dump(exclude_none=True)

    try:
        rule = await asyncio.to_thread(alerts.update_rule, rule_id, patch)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if rule is None:
        raise HTTPException(404, "Alert rule not found.")

    return {"rule": rule}


@router.delete("/api/alerts/rules/{rule_id}")
async def alert_rule_delete(rule_id: int):
    if not await asyncio.to_thread(alerts.delete_rule, rule_id):
        raise HTTPException(404, "Alert rule not found.")

    return {"deleted": True, "id": rule_id}


@router.get("/api/alerts/events")
async def alert_events(limit: int = 40):
    return {"events": await asyncio.to_thread(alerts.history, limit)}
