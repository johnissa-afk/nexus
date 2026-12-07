"""Authentication gate: hashing, sessions, setup/login, and API protection."""

import asyncio
import hashlib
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


def _age_session(token, minutes):
    seen = (
        datetime.now(timezone.utc) - timedelta(minutes=minutes)
    ).isoformat(timespec="seconds")

    with db.connection() as conn:
        conn.execute(
            "UPDATE auth_sessions SET last_seen_at = ? WHERE token_hash = ?",
            (seen, auth._token_hash(token)),
        )


def test_active_session_survives_idle_window(monkeypatch):
    db.init_db()
    auth.init_db()
    monkeypatch.setattr(auth, "IDLE_MINUTES", 15)

    user = auth.create_user("operator", "correct-horse-9")
    token = auth.start_session(user["id"])
    _age_session(token, 5)

    assert auth.session_user(token)["username"] == "operator"


def test_inactive_session_is_expired(monkeypatch):
    db.init_db()
    auth.init_db()
    monkeypatch.setattr(auth, "IDLE_MINUTES", 15)

    user = auth.create_user("operator", "correct-horse-9")
    token = auth.start_session(user["id"])
    _age_session(token, 16)

    assert auth.session_user(token) is None

    with db.connection() as conn:
        remaining = conn.execute(
            "SELECT COUNT(*) FROM auth_sessions WHERE token_hash = ?",
            (auth._token_hash(token),),
        ).fetchone()[0]

    assert remaining == 0


def test_idle_timeout_can_be_disabled(monkeypatch):
    db.init_db()
    auth.init_db()
    monkeypatch.setattr(auth, "IDLE_MINUTES", 0)

    user = auth.create_user("operator", "correct-horse-9")
    token = auth.start_session(user["id"])
    _age_session(token, 60 * 24)

    assert auth.session_user(token)["username"] == "operator"


def test_account_creation_is_atomic():
    db.init_db()
    auth.init_db()

    auth.create_user("operator", "correct-horse-9")

    try:
        auth.create_user("second", "another-password-1")
    except ValueError:
        pass
    else:
        raise AssertionError("a second account must not be created")

    with db.connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM auth_users").fetchone()[0]

    assert count == 1


async def sessions_scenario():
    db.init_db()
    auth.init_db()
    auth.reset_throttle()

    async with make_client() as client:
        await client.post(
            "/api/auth/setup",
            json={"username": "operator", "password": "correct-horse-9"},
        )
        await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "correct-horse-9"},
        )

        listed = await client.get("/api/auth/sessions")
        assert listed.status_code == 200
        sessions = listed.json()["sessions"]
        assert len(sessions) == 2
        assert sum(1 for item in sessions if item["current"]) == 1
        assert listed.json()["idle_minutes"] == auth.IDLE_MINUTES
        assert all(item["label"] for item in sessions)

        other = next(item for item in sessions if not item["current"])
        removed = await client.delete(f"/api/auth/sessions/{other['id']}")
        assert removed.status_code == 200
        assert removed.json()["current"] is False

        current = next(item for item in sessions if item["current"])
        kept = await client.delete(f"/api/auth/sessions/{current['id']}")
        assert kept.status_code == 200
        assert kept.json()["current"] is True
        assert (await client.get("/api/health")).status_code == 401

        await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "correct-horse-9"},
        )
        await client.post(
            "/api/auth/login",
            json={"username": "operator", "password": "correct-horse-9"},
        )

        revoked = await client.post("/api/auth/sessions/revoke-others")
        assert revoked.status_code == 200
        assert revoked.json()["revoked"] >= 1

        remaining = (await client.get("/api/auth/sessions")).json()["sessions"]
        assert len(remaining) == 1
        assert remaining[0]["current"] is True

        activity = (await client.get("/api/auth/activity?limit=20")).json()
        kinds = [event["kind"] for event in activity["events"]]
        assert "setup" in kinds
        assert "login" in kinds
        assert "session_revoked" in kinds
        assert "sessions_revoked" in kinds

        missing = await client.delete("/api/auth/sessions/999999")
        assert missing.status_code == 404


def test_sessions_list_revoke_and_activity():
    run(sessions_scenario)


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



def test_setup_rejects_remote_clients():
    db.init_db()
    auth.init_db()

    transport = httpx.ASGITransport(
        app=main.app, client=("203.0.113.5", 5000)
    )

    async def scenario():
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1"
        ) as client:
            response = await client.post(
                "/api/auth/setup",
                json={
                    "username": "remote",
                    "password": "correct-horse-9",
                },
            )
            assert response.status_code == 403
            status = await client.get("/api/auth/status")
            assert status.json()["setup_required"] is True

    run(scenario)

    assert auth.has_user() is False


def test_new_hashes_use_the_current_iteration_count():
    assert auth.PBKDF2_ITERATIONS >= 600_000
    stored = auth._hash_password("correct-horse-9")
    assert stored.split("$")[1] == str(auth.PBKDF2_ITERATIONS)


def test_login_rehashes_an_old_password_hash():
    db.init_db()
    auth.init_db()

    user = auth.create_user("operator", "correct-horse-9")
    salt = b"0123456789abcdef"
    digest = hashlib.pbkdf2_hmac(
        "sha256", b"correct-horse-9", salt, 1_000
    )
    legacy = f"pbkdf2_sha256$1000${salt.hex()}${digest.hex()}"

    with db.connection() as conn:
        conn.execute(
            "UPDATE auth_users SET password_hash = ? WHERE id = ?",
            (legacy, user["id"]),
        )

    assert auth.authenticate("operator", "correct-horse-9") is not None

    with db.connection() as conn:
        stored = conn.execute(
            "SELECT password_hash FROM auth_users WHERE id = ?", (user["id"],)
        ).fetchone()["password_hash"]

    assert int(stored.split("$")[1]) == auth.PBKDF2_ITERATIONS


def test_unknown_username_does_not_generate_a_hash(monkeypatch):
    db.init_db()
    auth.init_db()

    def fail(*args, **kwargs):
        raise AssertionError("unknown users must reuse the dummy hash")

    monkeypatch.setattr(auth, "_hash_password", fail)

    assert auth.authenticate("nobody", "wrong-password-1") is None
