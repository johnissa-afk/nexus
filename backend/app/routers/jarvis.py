"""JARVIS allowlisted action listing, preview, and confirmed execution routes."""

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import jarvis_actions


class JarvisActionBody(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    automation_id: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=500)
    confirm: str = Field(default="", max_length=40)


def create_router(
    execute_action: Callable[[dict], Awaitable[dict]],
    capture_trend: Callable[[], Awaitable[dict]],
) -> APIRouter:
    """Build the JARVIS router with the app's execution and trend callbacks."""
    router = APIRouter(tags=["jarvis"])

    @router.get("/api/jarvis/actions")
    async def jarvis_action_list():
        return await asyncio.to_thread(jarvis_actions.list_actions)

    @router.post("/api/jarvis/actions/preview")
    async def jarvis_action_preview(request: JarvisActionBody):
        try:
            preview = await asyncio.to_thread(
                jarvis_actions.preview,
                request.action,
                request.automation_id,
                request.target,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        return {"preview": preview, "confirmation_required": True}

    @router.post("/api/jarvis/execute")
    async def jarvis_action_execute(request: JarvisActionBody):
        try:
            preview = await asyncio.to_thread(
                jarvis_actions.preview,
                request.action,
                request.automation_id,
                request.target,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if not jarvis_actions.confirmed(preview, request.confirm):
            raise HTTPException(
                400,
                f'Type "{preview["confirm"]}" exactly to confirm this action.',
            )

        result = await execute_action(preview)
        await capture_trend()
        return result

    return router
