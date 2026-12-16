"""Notification history, settings, test delivery, and clear routes."""

import asyncio
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import notifications

router = APIRouter(tags=["notifications"])


class NotificationSettingsBody(BaseModel):
    master: bool | None = None
    automation: bool | None = None
    security: bool | None = None
    qa: bool | None = None
    trading: bool | None = None
    system: bool | None = None
    quiet_enabled: bool | None = None
    quiet_start: str | None = Field(default=None, max_length=5)
    quiet_end: str | None = Field(default=None, max_length=5)
    telegram_enabled: bool | None = None
    telegram_token: str | None = Field(default=None, max_length=200)
    telegram_chat_id: str | None = Field(default=None, max_length=100)


class NotificationTestBody(BaseModel):
    module: Literal["automation", "security", "qa", "trading", "system"] = "system"
    channel: Literal["desktop", "telegram"] = "desktop"


@router.get("/api/notifications")
async def notification_center(limit: int = 30):
    return {
        "items": await asyncio.to_thread(notifications.history, limit),
        "settings": await asyncio.to_thread(notifications.settings),
    }


@router.put("/api/notifications/settings")
async def notification_settings_update(request: NotificationSettingsBody):
    patch = request.model_dump(exclude_none=True)

    try:
        updated = await asyncio.to_thread(notifications.update_settings, patch)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {"settings": updated}


@router.post("/api/notifications/test")
async def notification_test(request: NotificationTestBody):
    delivered = await asyncio.to_thread(
        notifications.notify,
        "NEXUS test notification",
        (
            f"Telegram is working for the {request.module} module."
            if request.channel == "telegram"
            else f"Toasts are working for the {request.module} module."
        ),
        request.module,
        "info",
        True,
        request.channel,
    )

    if request.channel == "telegram":
        detail = (
            "Test message sent to Telegram." if delivered
            else "Telegram could not be reached. Check the bot token, chat ID, "
                 "and that you started a chat with the bot."
        )
    else:
        detail = (
            "Test toast sent." if delivered
            else "Toast could not be delivered. Check Windows notifications and PowerShell."
        )

    return {"delivered": delivered, "detail": detail}


@router.delete("/api/notifications")
async def notification_clear():
    cleared = await asyncio.to_thread(notifications.clear_history)
    return {"cleared": cleared}
