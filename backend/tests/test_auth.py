"""Authentication gate: hashing, sessions, setup/login, and API protection."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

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


async def sign_in(client):
    db.init_db()
    auth.init_db()
    auth.reset_throttle()
    await client.post(
        "/api/auth/setup",
        json={"username": "operator", "password": "correct-horse-9"},
    )


async def options_scenario():
    db.init_db()
    auth.init_db()

    async with make_client() as client:
        blocked = await client.post("/api/auth/webauthn/register/options")
        assert blocked.status_code == 401

        no_credentials = await client.get("/api/auth/webauthn/login/options")
        assert no_credentials.status_code == 422

        await sign_in(client)

        started = await client.post("/api/auth/webauthn/register/options")
        assert started.status_code == 200
        payload = started.json()
        options = payload["options"]

        assert payload["challenge_id"]
        assert options["rp"]["id"] == "localhost"
        assert options["challenge"]
        assert options["user"]["name"] == "operator"
        assert options["authenticatorSelection"]["authenticatorAttachment"] == "platform"
        assert options["authenticatorSelection"]["userVerification"] == "required"
        assert options["excludeCredentials"] == []

        listed = await client.get("/api/auth/webauthn/credentials")
        assert listed.status_code == 200
        assert listed.json()["credentials"] == []


def test_webauthn_options_and_session_gate():
    run(options_scenario)


async def registration_scenario(monkeypatch):
    db.init_db()
    auth.init_db()
    auth.reset_throttle()

    credential_id = b"\x11\x22\x33\x44"
    monkeypatch.setattr(
        auth,
        "verify_registration_response",
        lambda **_: SimpleNamespace(
            credential_id=credential_id,
            credential_public_key=b"public-key-bytes",
            sign_count=0,
        ),
    )

    async with make_client() as client:
        await sign_in(client)
        started = (await client.post("/api/auth/webauthn/register/options")).json()

        verified = await client.post(
            "/api/auth/webauthn/register/verify",
            json={
                "challenge_id": started["challenge_id"],
                "credential": {
                    "id": auth._b64url(credential_id),
                    "rawId": auth._b64url(credential_id),
                    "type": "public-key",
                    "response": {"transports": ["internal"]},
                },
                "label": "This PC",
            },
        )

        assert verified.status_code == 200
        credentials = verified.json()["credentials"]
        assert len(credentials) == 1
        assert credentials[0]["label"] == "This PC"

        stored = auth._get_credential(auth._b64url(credential_id))
        assert stored["public_key"] == b"public-key-bytes"
        assert stored["user_id"] == 1

        login = await client.get("/api/auth/webauthn/login/options")
        assert login.status_code == 200
        allow = login.json()["options"]["allowCredentials"]
        assert allow[0]["id"] == auth._b64url(credential_id)

        status = (await client.get("/api/auth/status")).json()
        assert status["webauthn_credentials"] == 1
        assert status["authenticated"] is True


def test_webauthn_registration_stores_credential(monkeypatch):
    run(lambda: registration_scenario(monkeypatch))


async def authentication_scenario(monkeypatch):
    db.init_db()
    auth.init_db()
    auth.reset_throttle()
    credential_id = b"\xaa\xbb\xcc\xdd"

    monkeypatch.setattr(
        auth,
        "verify_registration_response",
        lambda **_: SimpleNamespace(
            credential_id=credential_id,
            credential_public_key=b"public-key-bytes",
            sign_count=0,
        ),
    )

    async with make_client() as client:
        await sign_in(client)
        started = (await client.post("/api/auth/webauthn/register/options")).json()
        await client.post(
            "/api/auth/webauthn/register/verify",
            json={
                "challenge_id": started["challenge_id"],
                "credential": {
                    "id": auth._b64url(credential_id),
                    "rawId": auth._b64url(credential_id),
                    "type": "public-key",
                    "response": {"transports": ["internal"]},
                },
            },
        )
        await client.post("/api/auth/logout")
        assert (await client.get("/api/health")).status_code == 401

        monkeypatch.setattr(
            auth,
            "verify_authentication_response",
            lambda **_: SimpleNamespace(new_sign_count=7),
        )

        begin = await client.get("/api/auth/webauthn/login/options")
        assert begin.status_code == 200
        challenge_id = begin.json()["challenge_id"]

        assertion = {
            "id": auth._b64url(credential_id),
            "rawId": auth._b64url(credential_id),
            "type": "public-key",
            "response": {},
        }

        unknown = await client.post(
            "/api/auth/webauthn/login/verify",
            json={
                "challenge_id": challenge_id,
                "credential": {
                    **assertion,
                    "rawId": auth._b64url(b"unknown-credential"),
                },
            },
        )
        assert unknown.status_code == 422

        begin = await client.get("/api/auth/webauthn/login/options")
        challenge_id = begin.json()["challenge_id"]
        signed_in = await client.post(
            "/api/auth/webauthn/login/verify",
            json={"challenge_id": challenge_id, "credential": assertion},
        )
        assert signed_in.status_code == 200
        assert signed_in.json()["username"] == "operator"
        assert (await client.get("/api/health")).status_code == 200

        stored = auth._get_credential(auth._b64url(credential_id))
        assert stored["sign_count"] == 7

        replay = await client.post(
            "/api/auth/webauthn/login/verify",
            json={"challenge_id": challenge_id, "credential": assertion},
        )
        assert replay.status_code == 422


def test_webauthn_authentication_and_replay_protection(monkeypatch):
    run(lambda: authentication_scenario(monkeypatch))

