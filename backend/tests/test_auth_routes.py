"""Auth, session, activity, and Windows Hello routes live in their own router."""

import asyncio

import httpx

from app import auth, main
from app.routers import auth as auth_routes

AUTH_PATHS = {
    ("GET", "/api/auth/status"),
    ("POST", "/api/auth/setup"),
    ("POST", "/api/auth/login"),
    ("POST", "/api/auth/logout"),
    ("POST", "/api/auth/password"),
    ("GET", "/api/auth/sessions"),
    ("DELETE", "/api/auth/sessions/{session_id}"),
    ("POST", "/api/auth/sessions/revoke-others"),
    ("GET", "/api/auth/activity"),
    ("GET", "/api/auth/webauthn/credentials"),
    ("POST", "/api/auth/webauthn/register/options"),
    ("POST", "/api/auth/webauthn/register/verify"),
    ("DELETE", "/api/auth/webauthn/credentials/{credential_row_id}"),
    ("GET", "/api/auth/webauthn/login/options"),
    ("POST", "/api/auth/webauthn/login/verify"),
}


def test_auth_router_owns_auth_endpoints():
    owned = {
        (method, route.path)
        for route in auth_routes.router.routes
        for method in route.methods
        if method not in {"HEAD", "OPTIONS"}
    }

    assert owned == AUTH_PATHS


def test_app_mounts_auth_routes():
    paths = main.app.openapi()["paths"]

    for method, path in AUTH_PATHS:
        assert method.lower() in paths[path]


def test_auth_routes_are_reachable_through_the_app(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)
    auth.init_db()

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return {
                "status": await client.get("/api/auth/status"),
                "setup": await client.post(
                    "/api/auth/setup",
                    json={
                        "username": "operator",
                        "password": "correct-horse-9",
                    },
                ),
                "login": await client.post(
                    "/api/auth/login",
                    json={
                        "username": "operator",
                        "password": "correct-horse-9",
                    },
                ),
                "logout": await client.post("/api/auth/logout"),
                "password": await client.post(
                    "/api/auth/password",
                    json={
                        "current_password": "correct-horse-9",
                        "new_password": "new-correct-horse-9",
                    },
                ),
                "sessions": await client.get("/api/auth/sessions"),
                "revoke": await client.delete("/api/auth/sessions/1"),
                "revoke_others": await client.post(
                    "/api/auth/sessions/revoke-others"
                ),
                "activity": await client.get("/api/auth/activity"),
                "credentials": await client.get(
                    "/api/auth/webauthn/credentials"
                ),
                "register_options": await client.post(
                    "/api/auth/webauthn/register/options"
                ),
                "login_verify": await client.post(
                    "/api/auth/webauthn/login/verify",
                    json={"challenge_id": "x" * 12, "credential": {}},
                ),
            }

    results = asyncio.run(scenario())

    assert results["status"].status_code == 200
    status = results["status"].json()
    assert status["auth_enabled"] is False
    assert status["authenticated"] is True
    assert status["username"] == "local"
    assert status["setup_required"] is False

    for key in ("setup", "login", "login_verify"):
        assert results[key].status_code == 422
        assert results[key].json()["detail"] == "Authentication is disabled."

    assert results["logout"].status_code == 200
    assert results["logout"].json() == {"ok": True}

    for key in (
        "password",
        "sessions",
        "revoke",
        "revoke_others",
        "activity",
        "credentials",
        "register_options",
    ):
        assert results[key].status_code == 401, key
        assert results[key].json()["detail"] == "Authentication required.", key


def test_webauthn_errors_map_to_actionable_messages(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", False)

    def failing_options(*_args, **_kwargs):
        raise RuntimeError("origin not allowed")

    monkeypatch.setattr(auth, "begin_authentication", failing_options)

    async def scenario():
        transport = httpx.ASGITransport(app=main.app)

        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            return await client.get("/api/auth/webauthn/login/options")

    response = asyncio.run(scenario())

    assert response.status_code == 400
    assert (
        response.json()["detail"]
        == "Origin mismatch. Open NEXUS at http://localhost:5173 "
        "(not 127.0.0.1) and try again."
    )
