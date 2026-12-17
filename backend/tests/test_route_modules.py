"""Split API routes live in focused routers and are mounted on the app."""

import asyncio

import httpx

from app import alerts, main, notifications, trends
from app.routers import alerts as alert_routes
from app.routers import backup, health
from app.routers import notifications as notification_routes
from app.routers import trends as trend_routes

BACKUP_PATHS = {
    ("GET", "/api/backup"),
    ("POST", "/api/backup/verify"),
    ("POST", "/api/backup"),
    ("GET", "/api/backup/database"),
    ("POST", "/api/backup/restore"),
}

NOTIFICATION_PATHS = {
    ("GET", "/api/notifications"),
    ("PUT", "/api/notifications/settings"),
    ("POST", "/api/notifications/test"),
    ("DELETE", "/api/notifications"),
}

ALERT_PATHS = {
    ("GET", "/api/alerts/rules"),
    ("POST", "/api/alerts/rules"),
    ("PATCH", "/api/alerts/rules/{rule_id}"),
    ("DELETE", "/api/alerts/rules/{rule_id}"),
    ("GET", "/api/alerts/events"),
}

TREND_PATHS = {
    ("GET", "/api/trends"),
    ("POST", "/api/trends/capture"),
    ("GET", "/api/trends/export.csv"),
    ("GET", "/api/trends/export.json"),
}


def _route_methods(router) -> set[tuple[str, str]]:
    return {
        (method, route.path)
        for route in router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }


def test_health_router_owns_health_and_reports_app_metadata():
    assert _route_methods(health.router) == {
        ("GET", "/api/health"),
        ("GET", "/health"),
    }
    assert asyncio.run(health.health()) == {
        "status": "online",
        "app": main.APP_NAME,
        "version": main.APP_VERSION,
    }


def test_backup_router_owns_backup_endpoints():
    assert _route_methods(backup.router) == BACKUP_PATHS


def test_notification_router_owns_notification_endpoints():
    assert _route_methods(notification_routes.router) == NOTIFICATION_PATHS


def test_alert_router_owns_alert_endpoints():
    assert _route_methods(alert_routes.router) == ALERT_PATHS


def test_trend_router_owns_trend_endpoints():
    async def capture():
        return {}

    assert _route_methods(trend_routes.create_router(capture)) == TREND_PATHS


def test_app_mounts_each_split_route():
    paths = main.app.openapi()["paths"]

    assert set(paths["/api/health"]) == {"get"}

    for method, path in (
        BACKUP_PATHS | NOTIFICATION_PATHS | ALERT_PATHS | TREND_PATHS
    ):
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


def test_bare_health_probe_answers_without_sign_in(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", True)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.get("/health")

    response = asyncio.run(scenario())

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "/health" not in main.app.openapi()["paths"]


def test_notification_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    notifications.init_db()
    calls = []

    def fake_notify(*args, **kwargs):
        calls.append((args, kwargs))
        return True

    monkeypatch.setattr(notifications, "notify", fake_notify)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            listed = await client.get("/api/notifications?limit=5")
            updated = await client.put(
                "/api/notifications/settings",
                json={"master": True, "quiet_enabled": False},
            )
            tested = await client.post(
                "/api/notifications/test",
                json={"module": "system", "channel": "desktop"},
            )
            cleared = await client.delete("/api/notifications")
            return listed, updated, tested, cleared

    listed, updated, tested, cleared = asyncio.run(scenario())

    assert listed.status_code == 200
    assert set(listed.json()) == {"items", "settings"}
    assert updated.status_code == 200
    assert updated.json()["settings"]["master"] is True
    assert tested.status_code == 200
    assert tested.json()["delivered"] is True
    assert calls[0][0][0] == "NEXUS test notification"
    assert cleared.status_code == 200
    assert "cleared" in cleared.json()


def test_alert_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    alerts.init_db()

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            listed = await client.get("/api/alerts/rules")
            created = await client.post(
                "/api/alerts/rules",
                json={
                    "name": "Route CPU rule",
                    "metric": "cpu_percent",
                    "operator": ">",
                    "threshold": 90,
                    "duration_seconds": 0,
                    "action": "notify",
                    "enabled": True,
                    "cooldown_seconds": 60,
                },
            )
            rule_id = created.json()["rule"]["id"]
            updated = await client.patch(
                f"/api/alerts/rules/{rule_id}", json={"threshold": 95}
            )
            events = await client.get("/api/alerts/events?limit=5")
            deleted = await client.delete(f"/api/alerts/rules/{rule_id}")
            return listed, created, updated, events, deleted

    listed, created, updated, events, deleted = asyncio.run(scenario())

    assert listed.status_code == 200
    assert set(listed.json()) == {"rules"}
    assert created.status_code == 201
    assert created.json()["rule"]["name"] == "Route CPU rule"
    assert updated.status_code == 200
    assert updated.json()["rule"]["threshold"] == 95
    assert events.status_code == 200
    assert set(events.json()) == {"events"}
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True


def test_trend_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    trends.init_db()

    async def fake_metrics(include_trading=True):
        return {
            "open_findings": 5,
            "high_findings": 2,
            "untrusted_devices": 1,
            "qa_score": 91,
            "qa_delta": 3,
            "portfolio_equity": 1000,
            "day_pnl": 10,
            "day_pnl_pct": 1,
        }

    monkeypatch.setattr(main, "_signal_metrics", fake_metrics)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            captured = await client.post("/api/trends/capture")
            history = await client.get("/api/trends?days=7")
            csv_export = await client.get("/api/trends/export.csv?days=7")
            json_export = await client.get("/api/trends/export.json?days=7")
            return captured, history, csv_export, json_export

    captured, history, csv_export, json_export = asyncio.run(scenario())

    assert captured.status_code == 201
    assert captured.json()["security_open"] == 5
    assert history.status_code == 200
    assert history.json()["days"] == 7
    assert history.json()["latest"]["qa_score"] == 91
    assert csv_export.status_code == 200
    assert "text/csv" in csv_export.headers["content-type"]
    assert csv_export.text.splitlines()[0].startswith("captured_at")
    assert json_export.status_code == 200
    assert json_export.json()["points"][0]["security_open"] == 5