"""Authorization boundary tests: host/CSRF guard, route auth gate, WebAuthn throttle."""

import asyncio

import httpx

from app import auth, db, main


def make_client():
    transport = httpx.ASGITransport(app=main.app)
    return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1")


def run(scenario):
    return asyncio.run(scenario())


def test_local_guard_rejects_unknown_host(monkeypatch):
    monkeypatch.setattr(main, "ALLOWED_HOSTS", {"127.0.0.1", "localhost"})

    async def scenario():
        async with make_client() as client:
            return await client.get(
                "/api/auth/status", headers={"host": "evil.example"}
            )

    response = run(scenario)
    assert response.status_code == 403
    assert response.json()["detail"] == "Host not allowed."


def test_local_guard_blocks_cross_site_state_changes(monkeypatch):
    monkeypatch.setattr(main, "ALLOWED_HOSTS", {"127.0.0.1", "localhost"})

    async def scenario():
        async with make_client() as client:
            bad_origin = await client.post(
                "/api/auth/logout", headers={"origin": "http://evil.example"}
            )
            cross_site = await client.post(
                "/api/auth/logout", headers={"sec-fetch-site": "cross-site"}
            )
            same_origin = await client.post(
                "/api/auth/logout", headers={"origin": "http://127.0.0.1"}
            )
            return bad_origin, cross_site, same_origin

    bad_origin, cross_site, same_origin = run(scenario)
    for response in (bad_origin, cross_site):
        assert response.status_code == 403
        assert response.json()["detail"] == "Cross-site request blocked."
    assert same_origin.status_code == 200


def test_local_guard_wildcard_is_the_documented_opt_out(monkeypatch):
    monkeypatch.setattr(main, "ALLOWED_HOSTS", {"*"})
    db.init_db()
    auth.init_db()

    async def scenario():
        async with make_client() as client:
            return await client.get(
                "/api/auth/status", headers={"host": "evil.example"}
            )

    assert run(scenario).status_code == 200


def _routes_requiring_auth():
    for path, operations in main.app.openapi()["paths"].items():
        if not main._needs_auth(path):
            continue

        for method in operations:
            if method.upper() not in {"HEAD", "OPTIONS"}:
                yield method.upper(), path


def test_every_protected_route_requires_a_session(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", True)
    db.init_db()
    auth.init_db()

    routes = list(_routes_requiring_auth())
    # Guard against the list silently shrinking to nothing.
    assert any(path == "/api/health" for _, path in routes)
    assert any(path.startswith("/api/trading/") for _, path in routes)

    async def scenario():
        failures = []

        async with make_client() as client:
            for method, path in routes:
                url = path
                while "{" in url:
                    start = url.index("{")
                    end = url.index("}", start)
                    url = url[:start] + "1" + url[end + 1 :]

                response = await client.request(method, url)
                if response.status_code != 401:
                    failures.append((method, path, response.status_code))

        return failures

    assert run(scenario) == []


def test_webauthn_login_is_throttled(monkeypatch):
    monkeypatch.setattr(main.auth, "ENABLED", True)
    db.init_db()
    auth.init_db()
    auth.reset_throttle()

    async def scenario():
        async with make_client() as client:
            statuses = []

            for _ in range(auth.MAX_FAILURES + 1):
                response = await client.post(
                    "/api/auth/webauthn/login/verify",
                    json={"challenge_id": "x" * 12, "credential": {}},
                )
                statuses.append(response.status_code)

            return statuses

    statuses = run(scenario)
    auth.reset_throttle()
    assert statuses[: auth.MAX_FAILURES] == [422] * auth.MAX_FAILURES
    assert statuses[-1] == 429
