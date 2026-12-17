"""Daily briefing route."""

from collections.abc import Awaitable, Callable

from fastapi import APIRouter


def create_router(
    briefing_data: Callable[[], Awaitable[dict]],
) -> APIRouter:
    """Build the briefing router around the app's live data builder."""
    router = APIRouter(tags=["briefing"])

    @router.get("/api/briefing")
    async def daily_briefing():
        return await briefing_data()

    return router
