"""Authentication gate: hashing, sessions, setup/login, and API protection."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx

from app import auth, db, main


def run(scenario):
    return asyncio.run(scenario())


def make_client():
    transport = httpx.ASGITransport(app=main.app)
    return httpx.AsyncClient(
        transport=transport, base_url="http://127.0.0.1"
    )


async def scenario():
    db.init_db()
    auth.init_db()
    auth.reset_throttle()

    async with make_client() as client:
        status = (await client.get("/api/auth/status")).json()
        assert status["setup_required"] is True
        assert status["authenticated"] is False
        assert status["username"] is None

        blocked = await client.get("/api/health")
        assert blocked.status_code == 401

        weak = await client.post(
            "/api/auth/setup", json={"username": "operator", "password": "short"}
        )
        assert weak.status_code == 422

        setup = await client.post(
            "/api/auth/setup",
            json={"username": "operator", "password": "correct-horse-9"},
        )
        assert setup.status_code == 200
        assert setup.json()["username"] == "operator"
        assert auth.COOKIE_NAME in client.cookies

        status = (await client.get("/api/auth/status")).json()
        assert status["authenticated"] is True
        assert status["setup_required"] is False
        assert status["username"] == "operator"

        health = await client.get("/api/health")
        assert health.status_code == 200

        again = await client.post(
            "/api/auth/setup",
            json={"username": "second", "password": "another-password-1"},
        )
        assert again.status_code == 409

        logout = await client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert (await client.get("/api/health")).status_code == 401

        wrong = await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "nope"},
        )
        assert wrong.status_code == 401

        login = await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "correct-horse-9"},
        )
        assert login.status_code == 200
        assert (await client.get("/api/health")).status_code == 200


def test_gate_setup_login_and_logout():
    run(scenario)


def test_password_hashes_are_salted_and_verifiable():
    first = auth._hash_password("same-password")
    second = auth._hash_password("same-password")

    assert first != second
    assert "same-password" not in first
    assert auth._check_password("same-password", first) is True
    assert auth._check_password("wrong-password", first) is False
    assert auth._check_password("same-password", "garbage") is False


def test_expired_session_is_rejected():
    db.init_db()
    auth.init_db()

    user = auth.create_user("operator", "correct-horse-9")
    token = auth.start_session(user["id"])

    assert auth.session_user(token)["username"] == "operator"

    past = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    with db.connection() as conn:
        conn.execute(
            "UPDATE auth_sessions SET expires_at = ? WHERE token_hash = ?",
            (past, auth._token_hash(token)),
        )

    assert auth.session_user(token) is None


def test_login_throttle_locks_after_repeated_failures():
    db.init_db()
    auth.init_db()
    auth.reset_throttle()

    key = "127.0.0.1:operator"

    for _ in range(auth.MAX_FAILURES):
        auth.record_failure(key)

    assert auth.retry_after(key) > 0

    auth.clear_failures(key)
    assert auth.retry_after(key) == 0


async def password_scenario():
    db.init_db()
    auth.init_db()
    auth.reset_throttle()

    async with make_client() as client:
        await client.post(
            "/api/auth/setup",
            json={"username": "operator", "password": "correct-horse-9"},
        )

        changed = await client.post(
            "/api/auth/password",
            json={
                "current_password": "wrong",
                "new_password": "another-password-1",
            },
        )
        assert changed.status_code == 401

        changed = await client.post(
            "/api/auth/password",
            json={
                "current_password": "correct-horse-9",
                "new_password": "another-password-1",
            },
        )
        assert changed.status_code == 200

        await client.post("/api/auth/logout")
        old = await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "correct-horse-9"},
        )
        assert old.status_code == 401

        new = await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "another-password-1"},
        )
        assert new.status_code == 200


def test_password_change_rotates_sessions():
    run(password_scenario)


async def disabled_scenario(monkeypatch):
    monkeypatch.setattr(auth, "ENABLED", False)
    db.init_db()
    auth.init_db()

    async with make_client() as client:
        status = (await client.get("/api/auth/status")).json()
        assert status["auth_enabled"] is False
        assert status["authenticated"] is True
        assert (await client.get("/api/health")).status_code == 200


def test_auth_can_be_disabled(monkeypatch):
    run(lambda: disabled_scenario(monkeypatch))
