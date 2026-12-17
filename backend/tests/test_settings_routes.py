"""Settings export/import routes live in their own router and stay mounted."""

import asyncio

import httpx

from app import alerts, automations, main, monitor, notifications
from app.routers import settings as settings_routes

SETTINGS_PATHS = {
    ("GET", "/api/settings/export"),
    ("POST", "/api/settings/import"),
}


def test_settings_router_owns_settings_endpoints():
    owned = {
        (method, route.path)
        for route in settings_routes.router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == SETTINGS_PATHS


def test_app_mounts_settings_routes():
    paths = main.app.openapi()["paths"]

    for method, path in SETTINGS_PATHS:
        assert method.lower() in paths[path]


def test_settings_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    alerts.init_db()
    automations.init_db()
    monitor.init_db()
    notifications.init_db()

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            exported = await client.get("/api/settings/export")
            unconfirmed = await client.post(
                "/api/settings/import", json={"settings": {}, "confirm": "no"}
            )
            return exported, unconfirmed

    exported, unconfirmed = asyncio.run(scenario())

    assert exported.status_code == 200
    assert "attachment" in exported.headers["content-disposition"]
    assert unconfirmed.status_code == 400
