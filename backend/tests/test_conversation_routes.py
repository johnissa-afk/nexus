"""Conversation history routes live in their own router and stay mounted."""

import asyncio

import httpx

from app import db, main
from app.routers import conversations as conversation_routes

CONVERSATION_PATHS = {
    ("GET", "/api/conversations"),
    ("GET", "/api/conversations/{conversation_id}"),
    ("DELETE", "/api/conversations/{conversation_id}"),
}


def test_conversation_router_owns_conversation_endpoints():
    owned = {
        (method, route.path)
        for route in conversation_routes.router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == CONVERSATION_PATHS


def test_app_mounts_conversation_routes():
    paths = main.app.openapi()["paths"]

    for method, path in CONVERSATION_PATHS:
        assert method.lower() in paths[path]


def test_conversation_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    db.init_db()
    created = db.create_conversation("Route history", "ollama")
    db.add_exchange(
        created["id"], "hello", "hi there", "ollama", model="llama3"
    )

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            listed = await client.get("/api/conversations")
            detail = await client.get(f"/api/conversations/{created['id']}")
            deleted = await client.delete(f"/api/conversations/{created['id']}")
            missing = await client.get(f"/api/conversations/{created['id']}")
            missing_delete = await client.delete(
                f"/api/conversations/{created['id']}"
            )
            return listed, detail, deleted, missing, missing_delete

    listed, detail, deleted, missing, missing_delete = asyncio.run(scenario())

    assert listed.status_code == 200
    assert set(listed.json()) == {"conversations"}
    assert listed.json()["conversations"][0]["id"] == created["id"]
    assert listed.json()["conversations"][0]["message_count"] == 2
    assert detail.status_code == 200
    assert [message["role"] for message in detail.json()["messages"]] == [
        "user",
        "assistant",
    ]
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "id": created["id"]}
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Conversation not found."
    assert missing_delete.status_code == 404
