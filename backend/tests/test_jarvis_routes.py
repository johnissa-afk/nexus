"""JARVIS action routes live in their own router and stay mounted."""

import asyncio

import httpx
from fastapi import FastAPI

from app import automations, main
from app.routers import jarvis as jarvis_routes

JARVIS_PATHS = {
    ("GET", "/api/jarvis/actions"),
    ("POST", "/api/jarvis/actions/preview"),
    ("POST", "/api/jarvis/execute"),
}


def _authorized_job():
    automations.init_db()
    return automations.create_automation(
        name="Nightly backup",
        action="backup",
        prompt="",
        provider="ollama",
        interval_minutes=60,
        authorized=True,
        enabled=False,
    )


def test_jarvis_router_owns_jarvis_endpoints():
    async def execute_action(preview):
        return {}

    async def capture_trend():
        return {}

    router = jarvis_routes.create_router(execute_action, capture_trend)
    owned = {
        (method, route.path)
        for route in router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == JARVIS_PATHS


def test_app_mounts_jarvis_routes():
    paths = main.app.openapi()["paths"]

    for method, path in JARVIS_PATHS:
        assert method.lower() in paths[path]


def test_jarvis_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    job = _authorized_job()

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            listed = await client.get("/api/jarvis/actions")
            preview = await client.post(
                "/api/jarvis/actions/preview",
                json={"action": "automation", "automation_id": job["id"]},
            )
            invalid = await client.post(
                "/api/jarvis/actions/preview", json={"action": "shell"}
            )
            unconfirmed = await client.post(
                "/api/jarvis/execute",
                json={
                    "action": "automation",
                    "automation_id": job["id"],
                    "confirm": "no",
                },
            )
            return listed, preview, invalid, unconfirmed

    listed, preview, invalid, unconfirmed = asyncio.run(scenario())

    assert listed.status_code == 200
    assert set(listed.json()) == {"actions", "count"}
    assert any(
        item["action"] == "automation" and item["automation_id"] == job["id"]
        for item in listed.json()["actions"]
    )
    assert preview.status_code == 200
    assert preview.json()["confirmation_required"] is True
    assert preview.json()["preview"]["confirm"] == "RUN"
    assert invalid.status_code == 400
    assert unconfirmed.status_code == 400
    assert 'Type "RUN" exactly' in unconfirmed.json()["detail"]


def test_confirmed_action_calls_execute_then_captures_trend():
    job = _authorized_job()
    calls = []
    result = {
        "action": "automation",
        "automation_id": job["id"],
        "title": "Nightly backup",
        "output": "Run finished.",
    }

    async def execute_action(preview):
        calls.append(("execute", preview["action"]))
        return result

    async def capture_trend():
        calls.append(("capture", None))
        return {}

    app = FastAPI()
    app.include_router(jarvis_routes.create_router(execute_action, capture_trend))

    async def scenario():
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.post(
                "/api/jarvis/execute",
                json={
                    "action": "automation",
                    "automation_id": job["id"],
                    "confirm": "RUN",
                },
            )

    response = asyncio.run(scenario())

    assert response.status_code == 200
    assert response.json() == result
    assert calls == [("execute", "automation"), ("capture", None)]
