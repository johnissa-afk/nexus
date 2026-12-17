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


@router.get("/health", include_in_schema=False)
async def health_probe():
    """Unauthenticated liveness probe for local tools (e.g. opencode)."""
    return {"status": "ok"}