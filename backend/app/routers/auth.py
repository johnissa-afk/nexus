"""Authentication, session, activity, and Windows Hello (WebAuthn) routes."""

import asyncio
import ipaddress
import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import auth

logger = logging.getLogger("nexus")

router = APIRouter(tags=["auth"])


class AuthSetupBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)


class AuthLoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class AuthPasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class WebAuthnVerifyBody(BaseModel):
    challenge_id: str = Field(min_length=8, max_length=128)
    credential: dict
    label: str | None = Field(default=None, max_length=40)


def _bad_request(error: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(error))


def _webauthn_failure(error: Exception) -> HTTPException:
    message = str(error) or "verification failed"
    lowered = message.lower()
    logger.warning("Windows Hello verification failed: %s", message)

    if "origin" in lowered:
        message = (
            "Origin mismatch. Open NEXUS at http://localhost:5173 "
            "(not 127.0.0.1) and try again."
        )
    elif "rp id" in lowered or "relying party" in lowered:
        message = (
            "Relying-party mismatch. Open NEXUS at http://localhost:5173 "
            "and try again."
        )
    else:
        message = "Windows Hello verification failed. Try again."

    return HTTPException(status_code=400, detail=message)


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=auth.COOKIE_SECURE,
        path="/",
    )


def _auth_payload(token: str | None) -> dict:
    user = auth.session_user(token)

    return {
        "auth_enabled": auth.ENABLED,
        "setup_required": auth.ENABLED and not auth.has_user(),
        "authenticated": bool(user) or not auth.ENABLED,
        "username": user["username"] if user else ("local" if not auth.ENABLED else None),
        "session_hours": auth.SESSION_HOURS,
        "idle_minutes": auth.IDLE_MINUTES,
        "webauthn_enabled": auth.ENABLED and auth.WEBAUTHN_ENABLED,
        "webauthn_credentials": auth.credential_count(),
    }


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "local"


def _is_loopback_request(request: Request) -> bool:
    client = request.client.host if request.client else None

    if not client:
        return False

    try:
        address = ipaddress.ip_address(client.split("%", 1)[0])
    except ValueError:
        return client.lower() in {"localhost", "testclient"}

    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped

    return address.is_loopback


def _request_meta(request: Request) -> tuple[str | None, str]:
    return request.headers.get("user-agent"), _client_ip(request)


def _start_session(request: Request, user_id: int) -> str:
    agent, ip = _request_meta(request)
    return auth.start_session(user_id, agent, ip)


def _log_event(
    request: Request,
    kind: str,
    detail: str | None = None,
    user_id: int | None = None,
) -> None:
    agent, ip = _request_meta(request)
    auth.record_event(kind, detail, user_id, ip, agent)


def _client_key(request: Request, username: str) -> str:
    return f"{_client_ip(request)}:{username.strip().lower()}"


@router.get("/api/auth/status")
async def auth_status(request: Request):
    return await asyncio.to_thread(
        _auth_payload, request.cookies.get(auth.COOKIE_NAME)
    )


@router.post("/api/auth/setup")
async def auth_setup(body: AuthSetupBody, request: Request, response: Response):
    if not auth.ENABLED:
        raise _bad_request(ValueError("Authentication is disabled."))

    if not _is_loopback_request(request):
        raise HTTPException(
            status_code=403,
            detail="Create the first account from this PC using localhost.",
        )

    if await asyncio.to_thread(auth.has_user):
        raise HTTPException(status_code=409, detail="An account already exists.")

    try:
        user = await asyncio.to_thread(
            auth.create_user, body.username, body.password
        )
    except ValueError as error:
        raise _bad_request(error) from error

    token = await asyncio.to_thread(_start_session, request, user["id"])
    _set_session_cookie(response, token)
    await asyncio.to_thread(
        _log_event, request, "setup", "Account created", user["id"]
    )
    return {
        "username": user["username"],
        "session_hours": auth.SESSION_HOURS,
    }


@router.post("/api/auth/login")
async def auth_login(body: AuthLoginBody, request: Request, response: Response):
    if not auth.ENABLED:
        raise _bad_request(ValueError("Authentication is disabled."))

    if not await asyncio.to_thread(auth.has_user):
        raise HTTPException(
            status_code=409,
            detail="Account setup required.",
            headers={"X-NEXUS-Setup": "required"},
        )

    key = _client_key(request, body.username)
    remaining = auth.retry_after(key)

    if remaining > 0:
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Try again in {int(remaining) + 1}s.",
            headers={"Retry-After": str(int(remaining) + 1)},
        )

    user = await asyncio.to_thread(auth.authenticate, body.username, body.password)

    if user is None:
        auth.record_failure(key)
        await asyncio.to_thread(
            _log_event,
            request,
            "login_failed",
            f"Failed password sign-in for {body.username.strip()[:32]}",
        )
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    auth.clear_failures(key)
    token = await asyncio.to_thread(_start_session, request, user["id"])
    _set_session_cookie(response, token)
    await asyncio.to_thread(
        _log_event, request, "login", "Password sign-in", user["id"]
    )
    return {
        "username": user["username"],
        "session_hours": auth.SESSION_HOURS,
    }


@router.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    token = request.cookies.get(auth.COOKIE_NAME)
    user = await asyncio.to_thread(auth.session_user, token)
    await asyncio.to_thread(auth.end_session, token)

    if user is not None:
        await asyncio.to_thread(
            _log_event, request, "logout", "Signed out", user["id"]
        )

    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@router.post("/api/auth/password")
async def auth_password(body: AuthPasswordBody, request: Request, response: Response):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    checked = await asyncio.to_thread(
        auth.authenticate, user["username"], body.current_password
    )

    if checked is None:
        raise HTTPException(status_code=401, detail="Current password is incorrect.")

    try:
        await asyncio.to_thread(auth.update_password, user["id"], body.new_password)
    except ValueError as error:
        raise _bad_request(error) from error

    token = await asyncio.to_thread(_start_session, request, user["id"])
    _set_session_cookie(response, token)
    await asyncio.to_thread(
        _log_event,
        request,
        "password_changed",
        "Password changed; other sessions signed out",
        user["id"],
    )
    return {"ok": True}


@router.get("/api/auth/sessions")
async def auth_sessions(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = request.cookies.get(auth.COOKIE_NAME)
    sessions = await asyncio.to_thread(auth.list_sessions, user["id"], token)
    return {"sessions": sessions, "idle_minutes": auth.IDLE_MINUTES}


@router.delete("/api/auth/sessions/{session_id}")
async def auth_session_revoke(
    session_id: int, request: Request, response: Response
):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = request.cookies.get(auth.COOKIE_NAME)
    result = await asyncio.to_thread(
        auth.revoke_session, user["id"], session_id, token
    )

    if result is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    if result["current"]:
        response.delete_cookie(auth.COOKIE_NAME, path="/")

    await asyncio.to_thread(
        _log_event,
        request,
        "session_revoked",
        "Current session signed out" if result["current"] else "Another session signed out",
        user["id"],
    )
    return {"ok": True, "current": result["current"]}


@router.post("/api/auth/sessions/revoke-others")
async def auth_sessions_revoke_others(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = request.cookies.get(auth.COOKIE_NAME)
    revoked = await asyncio.to_thread(
        auth.revoke_other_sessions, user["id"], token
    )

    if revoked:
        await asyncio.to_thread(
            _log_event,
            request,
            "sessions_revoked",
            f"{revoked} other session(s) signed out",
            user["id"],
        )

    return {"revoked": revoked}


@router.get("/api/auth/activity")
async def auth_activity(request: Request, limit: int = 40):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    return {
        "events": await asyncio.to_thread(auth.list_events, user["id"], limit)
    }


@router.get("/api/auth/webauthn/credentials")
async def webauthn_credentials(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    return {
        "enabled": auth.WEBAUTHN_ENABLED,
        "rp_id": auth.RP_ID,
        "credentials": await asyncio.to_thread(auth.list_credentials, user["id"]),
    }


@router.post("/api/auth/webauthn/register/options")
async def webauthn_register_options(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        return await asyncio.to_thread(auth.begin_registration, user)
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error


@router.post("/api/auth/webauthn/register/verify")
async def webauthn_register_verify(
    body: WebAuthnVerifyBody, request: Request
):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        credentials = await asyncio.to_thread(
            auth.finish_registration,
            user,
            body.challenge_id,
            body.credential,
            body.label,
        )
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error

    await asyncio.to_thread(
        _log_event,
        request,
        "hello_enrolled",
        f"Windows Hello enrolled ({body.label or 'Windows Hello'})",
        user["id"],
    )
    return {"credentials": credentials}


@router.delete("/api/auth/webauthn/credentials/{credential_row_id}")
async def webauthn_credential_delete(credential_row_id: int, request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    removed = await asyncio.to_thread(
        auth.delete_credential, user["id"], credential_row_id
    )

    if not removed:
        raise HTTPException(status_code=404, detail="Credential not found.")

    await asyncio.to_thread(
        _log_event,
        request,
        "hello_removed",
        "Windows Hello credential removed",
        user["id"],
    )
    return {"ok": True}


@router.get("/api/auth/webauthn/login/options")
async def webauthn_login_options():
    try:
        return await asyncio.to_thread(auth.begin_authentication)
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error


@router.post("/api/auth/webauthn/login/verify")
async def webauthn_login_verify(
    body: WebAuthnVerifyBody, request: Request, response: Response
):
    if not auth.ENABLED:
        raise _bad_request(ValueError("Authentication is disabled."))

    key = f"webauthn:{_client_ip(request)}"
    remaining = auth.retry_after(key)

    if remaining > 0:
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Try again in {int(remaining) + 1}s.",
            headers={"Retry-After": str(int(remaining) + 1)},
        )

    try:
        user = await asyncio.to_thread(
            auth.finish_authentication, body.challenge_id, body.credential
        )
    except ValueError as error:
        auth.record_failure(key)
        raise _bad_request(error) from error
    except Exception as error:
        auth.record_failure(key)
        raise _webauthn_failure(error) from error

    auth.clear_failures(key)
    token = await asyncio.to_thread(auth.start_session, user["id"])
    _set_session_cookie(response, token)
    return {
        "username": user["username"],
        "session_hours": auth.SESSION_HOURS,
    }
