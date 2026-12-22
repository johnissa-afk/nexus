"""Automation CRUD, run history, manual run, and retry routes."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import automations, runtime

AUTOMATION_ACTIONS = Literal[
    "chat", "monitor_report", "security_scan", "qa_scan", "backup",
    "backup_verify", "trading_digest",
]


class AutomationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    action: AUTOMATION_ACTIONS = "monitor_report"
    prompt: str = Field(default="", max_length=4000)
    target: str = Field(default="", max_length=500)
    provider: Literal["ollama", "openai", "gemini"] = "ollama"
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    schedule_type: Literal["interval", "time", "once", "cron"] = "interval"
    time_of_day: str | None = Field(default=None, max_length=5)
    days_of_week: list[int] | None = Field(default=None, max_length=7)
    run_at: str | None = Field(default=None, max_length=32)
    cron_expression: str | None = Field(default=None, max_length=120)
    authorized: bool = False
    enabled: bool = False
    then_automation_id: str | None = Field(default=None, max_length=64)
    max_retries: int = Field(default=0, ge=0, le=automations.MAX_RETRIES)
    notify_recovery: bool = True


class AutomationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    action: AUTOMATION_ACTIONS | None = None
    prompt: str | None = Field(default=None, max_length=4000)
    target: str | None = Field(default=None, max_length=500)
    provider: Literal["ollama", "openai", "gemini"] | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    schedule_type: Literal["interval", "time", "once", "cron"] | None = None
    time_of_day: str | None = Field(default=None, max_length=5)
    days_of_week: list[int] | None = Field(default=None, max_length=7)
    run_at: str | None = Field(default=None, max_length=32)
    cron_expression: str | None = Field(default=None, max_length=120)
    authorized: bool | None = None
    enabled: bool | None = None
    then_automation_id: str | None = Field(default=None, max_length=64)
    max_retries: int | None = Field(
        default=None, ge=0, le=automations.MAX_RETRIES
    )
    notify_recovery: bool | None = None


def create_router(
    engine_enabled: Callable[[], bool],
    execute_job: Callable[[dict, str], Awaitable[dict | None]],
    run_authorized_job: Callable[[dict, str], Awaitable[dict | None]],
) -> APIRouter:
    """Build the automations router around the app's job runners."""
    router = APIRouter(tags=["automations"])

    @router.get("/api/automations")
    async def list_automations():
        items = await asyncio.to_thread(automations.list_automations)
        stats = await asyncio.to_thread(automations.stats)

        return {
            "automations": items,
            "engine_enabled": engine_enabled(),
            "stats": stats,
            "timezone": automations.local_timezone_label(),
        }

    @router.post("/api/automations", status_code=201)
    async def create_automation(request: AutomationCreate):
        name = request.name.strip()
        prompt = request.prompt.strip()

        if not name:
            raise HTTPException(400, "Automation name is required.")

        if request.action == "chat" and not prompt:
            raise HTTPException(400, "A chat automation needs a prompt.")

        try:
            created = await asyncio.to_thread(
                automations.create_automation,
                name,
                request.action,
                prompt,
                request.provider,
                request.interval_minutes,
                request.authorized,
                request.enabled,
                request.schedule_type,
                request.time_of_day,
                request.days_of_week,
                request.run_at,
                request.target,
                request.then_automation_id,
                request.max_retries,
                request.notify_recovery,
                request.cron_expression,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        return created

    @router.patch("/api/automations/{automation_id}")
    async def update_automation(
        automation_id: str, request: AutomationUpdate
    ):
        changes = {
            key: value
            for key, value in request.model_dump().items()
            if value is not None
        }

        if "days_of_week" in changes:
            changes["days_of_week"] = ",".join(
                str(day) for day in changes["days_of_week"]
            )

        if "name" in changes:
            changes["name"] = changes["name"].strip()

            if not changes["name"]:
                raise HTTPException(400, "Automation name is required.")

        try:
            updated = await asyncio.to_thread(
                automations.update_automation, automation_id, changes
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if updated is None:
            raise HTTPException(404, "Automation not found.")

        return updated

    @router.delete("/api/automations/{automation_id}")
    async def delete_automation(automation_id: str):
        deleted = await asyncio.to_thread(
            automations.delete_automation, automation_id
        )

        if not deleted:
            raise HTTPException(404, "Automation not found.")

        return {"deleted": True, "id": automation_id}

    @router.get("/api/automations/{automation_id}/runs")
    async def automation_runs(automation_id: str, limit: int = 10):
        existing = await asyncio.to_thread(
            automations.get_automation, automation_id
        )

        if existing is None:
            raise HTTPException(404, "Automation not found.")

        items = await asyncio.to_thread(
            automations.list_runs,
            automation_id,
            max(1, min(limit, 50)),
        )

        return {"runs": items}

    @router.post("/api/automations/{automation_id}/run")
    async def run_automation(automation_id: str):
        if not engine_enabled():
            raise HTTPException(
                403, "Automation engine is disabled in the backend settings."
            )

        job = await asyncio.to_thread(
            automations.get_automation, automation_id
        )

        if job is None:
            raise HTTPException(404, "Automation not found.")

        if not job["authorized"]:
            raise HTTPException(403, "Automation is not authorized.")

        if automation_id in runtime.running_jobs:
            raise HTTPException(409, "Automation is already running.")

        runtime.running_jobs.add(automation_id)

        try:
            run = await execute_job(job, "manual")
        except ValueError as error:
            raise HTTPException(409, str(error)) from error
        finally:
            runtime.running_jobs.discard(automation_id)

        return {"run": run}

    @router.post("/api/automations/{automation_id}/runs/{run_id}/retry")
    async def retry_automation_run(automation_id: str, run_id: int):
        if not engine_enabled():
            raise HTTPException(
                403, "Automation engine is disabled in the backend settings."
            )

        job = await asyncio.to_thread(
            automations.get_automation, automation_id
        )

        if job is None:
            raise HTTPException(404, "Automation not found.")

        if not job["authorized"]:
            raise HTTPException(403, "Automation is not authorized.")

        previous = await asyncio.to_thread(automations.get_run, run_id)

        if previous is None or previous["automation_id"] != automation_id:
            raise HTTPException(404, "Run not found.")

        if previous["status"] not in ("error", "skipped"):
            raise HTTPException(400, "Only failed or skipped runs can be retried.")

        run = await run_authorized_job(job, "retry")

        return {"run": run}

    return router
