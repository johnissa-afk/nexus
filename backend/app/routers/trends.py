"""Trend history, capture, and export routes."""

import asyncio
from collections.abc import Awaitable, Callable

from fastapi import APIRouter
from fastapi.responses import Response

from .. import trends


def create_router(
    capture_trend: Callable[[], Awaitable[dict]],
) -> APIRouter:
    """Build the trends router with the app's live capture callback."""
    router = APIRouter(tags=["trends"])

    @router.get("/api/trends")
    async def trend_history(days: int = 30):
        return await asyncio.to_thread(trends.history, days)

    @router.post("/api/trends/capture", status_code=201)
    async def trend_capture():
        return await capture_trend()

    @router.get("/api/trends/export.csv")
    async def trend_export_csv(days: int = 30):
        payload = await asyncio.to_thread(trends.history, days)
        body = trends.to_csv(payload)
        return Response(
            body,
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="nexus-trends-{payload["days"]}d.csv"'
                )
            },
        )

    @router.get("/api/trends/export.json")
    async def trend_export_json(days: int = 30):
        payload = await asyncio.to_thread(trends.history, days)
        body = trends.to_json(payload)
        return Response(
            body,
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": (
                    f'attachment; filename="nexus-trends-{payload["days"]}d.json"'
                )
            },
        )

    return router
