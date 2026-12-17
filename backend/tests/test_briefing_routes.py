"""The briefing route lives in its own router and exposes no tuning knobs."""

import asyncio

import httpx
from fastapi import FastAPI

from app import main
from app.routers import briefing as briefing_routes


def test_briefing_router_owns_only_the_briefing_endpoint():
    async def data():
        return {}

    router = briefing_routes.create_router(data)
    owned = {
        (method, route.path)
        for route in router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == {("GET", "/api/briefing")}


def test_app_briefing_ignores_client_supplied_trade_timeout(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    monkeypatch.setattr(main.security, "overview", lambda: {})
    monkeypatch.setattr(main.automations, "stats", lambda: {})
    monkeypatch.setattr(main.automations, "next_scheduled", lambda: None)
    monkeypatch.setattr(main.qa, "list_scans", lambda limit: [])
    trade = {"mode": "sim", "equity": 1.0, "error": None}

    async def slow_trade():
        await asyncio.sleep(0.05)
        return trade

    monkeypatch.setattr(main.trading, "briefing", slow_trade)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.get(
                "/api/briefing", params={"trade_timeout": 0.0001}
            )

    response = asyncio.run(scenario())

    assert response.status_code == 200
    assert response.json()["trading"] == trade


def test_briefing_route_returns_the_data_builder_result():
    calls = []

    async def data():
        calls.append(1)
        return {"generated_at": "now"}

    app = FastAPI()
    app.include_router(briefing_routes.create_router(data))

    async def scenario():
        transport = httpx.ASGITransport(app=app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.get("/api/briefing", params={"trade_timeout": 1})

    response = asyncio.run(scenario())

    assert response.status_code == 200
    assert response.json() == {"generated_at": "now"}
    assert calls == [1]
