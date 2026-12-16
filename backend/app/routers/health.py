"""Service health endpoint."""

from fastapi import APIRouter

from ..meta import APP_NAME, APP_VERSION

router = APIRouter(tags=["system"])


@router.get("/api/health")
async def health():
    return {
        "status": "online",
        "app": APP_NAME,
        "version": APP_VERSION,
    }
