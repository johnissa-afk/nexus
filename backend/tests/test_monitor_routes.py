"""Monitor snapshot, history, and threshold routes live in their own router."""

import asyncio

import httpx

from app import main, monitor
from app.routers import monitor as monitor_routes

MONITOR_PATHS = {
    ("GET", "/api/monitor"),
    ("GET", "/api/monitor/history"),
    ("GET", "/api/monitor/thresholds"),
    ("PUT", "/api/monitor/thresholds"),
}


def test_monitor_router_owns_monitor_endpoints():
    owned = {
        (method, route.path)
        for route in monitor_routes.router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == MONITOR_PATHS


def test_app_mounts_monitor_routes():
    paths = main.app.openapi()["paths"]

    for method, path in MONITOR_PATHS:
        assert method.lower() in paths[path]


def test_monitor_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    monitor.init_db()
    snapshot = {"cpu": 12.5, "memory": 34.5, "disks": [], "alerts": []}
    samples = [{"cpu": 12.5}]
    monkeypatch.setattr(monitor, "snapshot", lambda: snapshot)
    monkeypatch.setattr(monitor, "history", lambda: list(samples))

    thresholds_payload = {
        "cpu_warn": 70,
        "cpu_crit": 90,
        "memory_warn": 75,
        "memory_crit": 92,
        "disk_warn": 80,
        "disk_crit": 95,
    }

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            current = await client.get("/api/monitor")
            history = await client.get("/api/monitor/history")
            thresholds = await client.get("/api/monitor/thresholds")
            updated = await client.put(
                "/api/monitor/thresholds", json=thresholds_payload
            )
            invalid = await client.put(
                "/api/monitor/thresholds",
                json={**thresholds_payload, "cpu_warn": 95},
            )
            return current, history, thresholds, updated, invalid

    current, history, thresholds, updated, invalid = asyncio.run(scenario())

    assert current.status_code == 200
    assert current.json() == {"snapshot": snapshot, "samples": samples}
    assert history.status_code == 200
    assert history.json() == {"samples": samples}
    assert thresholds.status_code == 200
    assert set(thresholds.json()) == {"thresholds"}
    assert updated.status_code == 200
    assert updated.json()["thresholds"] == thresholds_payload
    assert invalid.status_code == 400
    assert "CPU" in invalid.json()["detail"]
