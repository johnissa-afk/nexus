"""Health and backup routes live in focused routers and mount exactly once."""

import asyncio

import httpx

from app import main
from app.routers import backup, health

BACKUP_PATHS = {
    ("GET", "/api/backup"),
    ("POST", "/api/backup/verify"),
    ("POST", "/api/backup"),
    ("GET", "/api/backup/database"),
    ("POST", "/api/backup/restore"),
}


def _route_methods(router) -> set[tuple[str, str]]:
    return {
        (method, route.path)
        for route in router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }


def test_health_router_owns_health_and_reports_app_metadata():
    assert _route_methods(health.router) == {("GET", "/api/health")}
    assert asyncio.run(health.health()) == {
        "status": "online",
        "app": main.APP_NAME,
        "version": main.APP_VERSION,
    }


def test_backup_router_owns_backup_endpoints():
    assert _route_methods(backup.router) == BACKUP_PATHS


def test_app_mounts_each_health_and_backup_route_once():
    paths = main.app.openapi()["paths"]

    assert set(paths["/api/health"]) == {"get"}

    for method, path in BACKUP_PATHS:
        assert method.lower() in paths[path]


def test_health_route_is_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.get("/api/health")

    response = asyncio.run(scenario())

    assert response.status_code == 200
    assert response.json() == {
        "status": "online",
        "app": main.APP_NAME,
        "version": main.APP_VERSION,
    }
