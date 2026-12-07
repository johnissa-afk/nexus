"""Single-user local authentication for NEXUS.

The dashboard controls trading, scans, files, and local telemetry, so nothing
is served until the operator has signed in. This module keeps that gate local:
credentials and sessions live in the same SQLite file as the rest of NEXUS,
passwords are salted PBKDF2-SHA256 hashes, and session tokens are stored only
as SHA-256 digests. No auth data leaves the machine.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import options_to_json
from webauthn.helpers.structs import (
    AuthenticatorAttachment,
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from .db import connection

ENABLED = os.getenv("NEXUS_AUTH_ENABLED", "true").strip().lower() not in {
    "0", "false", "no", "off"
}
COOKIE_NAME = "nexus_session"
COOKIE_SECURE = os.getenv("NEXUS_COOKIE_SECURE", "false").strip().lower() in {
    "1", "true", "yes", "on"
}
SESSION_HOURS = max(1, int(os.getenv("NEXUS_SESSION_HOURS", "24")))
SESSION_SECONDS = SESSION_HOURS * 3600
IDLE_MINUTES = max(0, int(os.getenv("NEXUS_IDLE_MINUTES", "15")))
SESSION_TOUCH_SECONDS = 60

WEBAUTHN_ENABLED = os.getenv("NEXUS_WEBAUTHN_ENABLED", "true").strip().lower() not in {
    "0", "false", "no", "off"
}
RP_ID = os.getenv("NEXUS_WEBAUTHN_RP_ID", "localhost").strip() or "localhost"
RP_NAME = os.getenv("NEXUS_WEBAUTHN_RP_NAME", "NEXUS").strip() or "NEXUS"
ORIGINS = [
    value.strip().rstrip("/")
    for value in os.getenv(
        "NEXUS_WEBAUTHN_ORIGINS",
        "http://localhost:5173,http://localhost:8000",
    ).split(",")
    if value.strip()
]
CHALLENGE_TTL_SECONDS = 300.0

PBKDF2_ITERATIONS = 600_000
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
MIN_PASSWORD = 8
MAX_PASSWORD = 128

MAX_FAILURES = 5
FAILURE_WINDOW = 300.0
LOCKOUT_SECONDS = 60.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS auth_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash TEXT PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    last_seen_at TEXT,
    user_agent TEXT,
    ip         TEXT
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_user
    ON auth_sessions (user_id);

CREATE TABLE IF NOT EXISTS auth_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER,
    kind       TEXT NOT NULL,
    detail     TEXT,
    ip         TEXT,
    user_agent TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_events_created
    ON auth_events (created_at);

CREATE TABLE IF NOT EXISTS auth_credentials (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL REFERENCES auth_users(id) ON DELETE CASCADE,
    credential_id TEXT NOT NULL UNIQUE,
    public_key    BLOB NOT NULL,
    sign_count    INTEGER NOT NULL DEFAULT 0,
    transports    TEXT,
    label         TEXT,
    created_at    TEXT NOT NULL,
    last_used_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_auth_credentials_user
    ON auth_credentials (user_id);
"""

_attempts: dict[str, tuple[int, float, float]] = {}
_attempts_lock = threading.Lock()

_challenges: dict[str, tuple[str, int | None, bytes, float]] = {}
_challenges_lock = threading.Lock()


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)

        session_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(auth_sessions)")
        }

        for column in ("last_seen_at TEXT", "user_agent TEXT", "ip TEXT"):
            if column.split(" ")[0] not in session_columns:
                conn.execute(f"ALTER TABLE auth_sessions ADD COLUMN {column}")

        conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (_now(),))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _expiry() -> str:
    return (
        datetime.now(timezone.utc) + timedelta(seconds=SESSION_SECONDS)
    ).isoformat(timespec="seconds")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


# A single fixed hash for the unknown-user path, so a missing username costs
# exactly the same PBKDF2 work as a real user with a wrong password.
_DUMMY_HASH = _hash_password("nexus-timing-equalizer")


def _needs_rehash(stored: str) -> bool:
    try:
        return int(stored.split("$")[1]) < PBKDF2_ITERATIONS
    except (IndexError, ValueError):
        return False


def _set_password_hash(user_id: int, password: str) -> None:
    with connection() as conn:
        conn.execute(
            "UPDATE auth_users SET password_hash = ? WHERE id = ?",
            (_hash_password(password), user_id),
        )


def _check_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$")
        if scheme != "pbkdf2_sha256":
            return False

        expected = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            int(iterations),
        )
        return hmac.compare_digest(expected.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def has_user() -> bool:
    with connection() as conn:
        return conn.execute("SELECT 1 FROM auth_users LIMIT 1").fetchone() is not None


def _validate(username: str, password: str) -> tuple[str, str]:
    username = username.strip()

    if not USERNAME_RE.match(username):
        raise ValueError(
            "Use 3-32 characters: letters, numbers, dots, dashes, underscores."
        )

    if not (MIN_PASSWORD <= len(password) <= MAX_PASSWORD):
        raise ValueError(
            f"Password must be {MIN_PASSWORD}-{MAX_PASSWORD} characters."
        )

    return username, password


def create_user(username: str, password: str) -> dict:
    username, password = _validate(username, password)
    now = _now()
    password_hash = _hash_password(password)

    try:
        with connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO auth_users (username, password_hash, created_at)
                SELECT ?, ?, ?
                WHERE NOT EXISTS (SELECT 1 FROM auth_users)
                """,
                (username, password_hash, now),
            )

            if cursor.rowcount == 0:
                raise ValueError("An account already exists.")

            user_id = cursor.lastrowid
    except sqlite3.IntegrityError as error:
        raise ValueError("An account already exists.") from error

    return {"id": user_id, "username": username}


def authenticate(username: str, password: str) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT id, username, password_hash FROM auth_users WHERE username = ?",
            (username.strip(),),
        ).fetchone()

    if row is None:
        # One PBKDF2 run, exactly like a known user with a wrong password.
        _check_password(password, _DUMMY_HASH)
        return None

    if not _check_password(password, row["password_hash"]):
        return None

    if _needs_rehash(row["password_hash"]):
        _set_password_hash(row["id"], password)

    return {"id": row["id"], "username": row["username"]}


def get_user(user_id: int) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT id, username FROM auth_users WHERE id = ?", (user_id,)
        ).fetchone()

    return {"id": row["id"], "username": row["username"]} if row else None


def start_session(
    user_id: int,
    user_agent: str | None = None,
    ip: str | None = None,
) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO auth_sessions
                (token_hash, user_id, created_at, expires_at, last_seen_at,
                 user_agent, ip)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _token_hash(token),
                user_id,
                now,
                _expiry(),
                now,
                (user_agent or "")[:300] or None,
                (ip or "")[:64] or None,
            ),
        )
        conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))

    return token


def _seconds_since(timestamp: str | None) -> float | None:
    if not timestamp:
        return None

    try:
        then = datetime.fromisoformat(timestamp)
    except ValueError:
        return None

    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)

    return (datetime.now(timezone.utc) - then).total_seconds()


def session_user(token: str | None) -> dict | None:
    if not token:
        return None

    token_hash = _token_hash(token)
    now = _now()

    with connection() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username, s.expires_at, s.last_seen_at
            FROM auth_sessions AS s
            JOIN auth_users AS u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()

        if row is None:
            return None

        if row["expires_at"] <= now:
            conn.execute(
                "DELETE FROM auth_sessions WHERE token_hash = ?",
                (token_hash,),
            )
            return None

        seen = _seconds_since(row["last_seen_at"])

        if IDLE_MINUTES > 0 and seen is not None:
            if seen >= IDLE_MINUTES * 60:
                conn.execute(
                    "DELETE FROM auth_sessions WHERE token_hash = ?",
                    (token_hash,),
                )
                return None

        if seen is None or seen >= SESSION_TOUCH_SECONDS:
            conn.execute(
                "UPDATE auth_sessions SET last_seen_at = ? WHERE token_hash = ?",
                (now, token_hash),
            )

    return {"id": row["id"], "username": row["username"]}


def end_session(token: str | None) -> None:
    if not token:
        return

    with connection() as conn:
        conn.execute(
            "DELETE FROM auth_sessions WHERE token_hash = ?", (_token_hash(token),)
        )


def _describe_agent(user_agent: str | None) -> str:
    agent = (user_agent or "").lower()

    if not agent:
        return "Unknown device"

    if "edg/" in agent or "edga/" in agent:
        browser = "Edge"
    elif "firefox/" in agent:
        browser = "Firefox"
    elif "chrome/" in agent or "crios/" in agent:
        browser = "Chrome"
    elif "safari/" in agent:
        browser = "Safari"
    else:
        browser = "Browser"

    if "windows" in agent:
        system = "Windows"
    elif "android" in agent:
        system = "Android"
    elif "iphone" in agent or "ipad" in agent or "ios" in agent:
        system = "iOS"
    elif "mac os x" in agent or "macintosh" in agent:
        system = "macOS"
    elif "linux" in agent:
        system = "Linux"
    else:
        system = "this device"

    return f"{browser} on {system}"


def list_sessions(user_id: int, current_token: str | None) -> list[dict]:
    now = _now()
    current_hash = _token_hash(current_token) if current_token else None

    with connection() as conn:
        rows = conn.execute(
            """
            SELECT rowid AS session_id, token_hash, created_at, expires_at,
                   last_seen_at, user_agent, ip
            FROM auth_sessions
            WHERE user_id = ? AND expires_at > ?
            ORDER BY COALESCE(last_seen_at, created_at) DESC
            """,
            (user_id, now),
        ).fetchall()

    return [
        {
            "id": row["session_id"],
            "current": current_hash is not None
            and hmac.compare_digest(row["token_hash"], current_hash),
            "label": _describe_agent(row["user_agent"]),
            "created_at": row["created_at"],
            "last_seen_at": row["last_seen_at"] or row["created_at"],
            "expires_at": row["expires_at"],
            "ip": row["ip"] or "local",
        }
        for row in rows
    ]


def revoke_session(
    user_id: int, session_id: int, current_token: str | None
) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT token_hash FROM auth_sessions
            WHERE rowid = ? AND user_id = ?
            """,
            (session_id, user_id),
        ).fetchone()

        if row is None:
            return None

        conn.execute(
            "DELETE FROM auth_sessions WHERE rowid = ? AND user_id = ?",
            (session_id, user_id),
        )

    current_hash = _token_hash(current_token) if current_token else None
    is_current = current_hash is not None and hmac.compare_digest(
        row["token_hash"], current_hash
    )

    return {"current": is_current}


def revoke_other_sessions(user_id: int, current_token: str | None) -> int:
    current_hash = _token_hash(current_token) if current_token else ""

    with connection() as conn:
        cursor = conn.execute(
            """
            DELETE FROM auth_sessions
            WHERE user_id = ? AND token_hash != ?
            """,
            (user_id, current_hash),
        )

    return max(0, cursor.rowcount)


def record_event(
    kind: str,
    detail: str | None = None,
    user_id: int | None = None,
    ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            INSERT INTO auth_events
                (user_id, kind, detail, ip, user_agent, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                kind[:40],
                (detail or "")[:180] or None,
                (ip or "")[:64] or None,
                (user_agent or "")[:300] or None,
                _now(),
            ),
        )
        conn.execute(
            """
            DELETE FROM auth_events
            WHERE id <= (SELECT MAX(id) - 500 FROM auth_events)
            """
        )


def list_events(user_id: int, limit: int = 40) -> list[dict]:
    limit = max(1, min(limit, 100))

    with connection() as conn:
        rows = conn.execute(
            """
            SELECT kind, detail, ip, created_at
            FROM auth_events
            WHERE user_id = ? OR user_id IS NULL
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()

    return [
        {
            "kind": row["kind"],
            "detail": row["detail"],
            "ip": row["ip"] or "local",
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def update_password(user_id: int, password: str) -> None:
    if not (MIN_PASSWORD <= len(password) <= MAX_PASSWORD):
        raise ValueError(
            f"Password must be {MIN_PASSWORD}-{MAX_PASSWORD} characters."
        )

    with connection() as conn:
        conn.execute(
            "UPDATE auth_users SET password_hash = ? WHERE id = ?",
            (_hash_password(password), user_id),
        )
        conn.execute("DELETE FROM auth_sessions WHERE user_id = ?", (user_id,))


def retry_after(key: str) -> float:
    """Seconds until this key may try again, or 0 when allowed."""
    now = time.monotonic()

    with _attempts_lock:
        entry = _attempts.get(key)

        if entry is None:
            return 0.0

        _, first_at, locked_until = entry

        if locked_until > now:
            return locked_until - now

        if now - first_at > FAILURE_WINDOW:
            _attempts.pop(key, None)

        return 0.0


def record_failure(key: str) -> None:
    now = time.monotonic()

    with _attempts_lock:
        count, first_at, _ = _attempts.get(key, (0, now, 0.0))

        if now - first_at > FAILURE_WINDOW:
            count, first_at = 0, now

        count += 1
        locked_until = now + LOCKOUT_SECONDS if count >= MAX_FAILURES else 0.0
        _attempts[key] = (count, first_at, locked_until)


def clear_failures(key: str) -> None:
    with _attempts_lock:
        _attempts.pop(key, None)


# ------------------------------------------------------- Windows Hello / WebAuthn


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64url(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _store_challenge(kind: str, user_id: int | None, challenge: bytes) -> str:
    now = time.monotonic()
    challenge_id = secrets.token_urlsafe(16)

    with _challenges_lock:
        for key, (_, _, _, expires) in list(_challenges.items()):
            if expires <= now:
                _challenges.pop(key, None)

        _challenges[challenge_id] = (
            kind,
            user_id,
            challenge,
            now + CHALLENGE_TTL_SECONDS,
        )

    return challenge_id


def _pop_challenge(challenge_id: str, kind: str) -> tuple[int | None, bytes] | None:
    with _challenges_lock:
        entry = _challenges.pop(challenge_id, None)

    if entry is None:
        return None

    stored_kind, user_id, challenge, expires = entry

    if stored_kind != kind or expires <= time.monotonic():
        return None

    return user_id, challenge


def list_credentials(user_id: int) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT id, credential_id, transports, label, created_at, last_used_at
            FROM auth_credentials
            WHERE user_id = ?
            ORDER BY id
            """,
            (user_id,),
        ).fetchall()

    return [
        {
            "id": row["id"],
            "label": row["label"] or "Windows Hello",
            "transports": json.loads(row["transports"] or "[]"),
            "created_at": row["created_at"],
            "last_used_at": row["last_used_at"],
        }
        for row in rows
    ]


def credential_count() -> int:
    with connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM auth_credentials").fetchone()[0]


def _all_credentials() -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT id, user_id, credential_id, public_key, sign_count, transports
            FROM auth_credentials
            ORDER BY id
            """
        ).fetchall()

    return [dict(row) for row in rows]


def _get_credential(credential_id: str) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT id, user_id, credential_id, public_key, sign_count, transports
            FROM auth_credentials
            WHERE credential_id = ?
            """,
            (credential_id,),
        ).fetchone()

    return dict(row) if row else None


def _add_credential(
    user_id: int,
    credential_id: str,
    public_key: bytes,
    sign_count: int,
    transports: list[str],
    label: str | None,
) -> None:
    now = _now()

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO auth_credentials
                (user_id, credential_id, public_key, sign_count, transports,
                 label, created_at, last_used_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                credential_id,
                public_key,
                sign_count,
                json.dumps(transports),
                (label or "Windows Hello")[:40],
                now,
                now,
            ),
        )


def delete_credential(user_id: int, credential_row_id: int) -> bool:
    with connection() as conn:
        cursor = conn.execute(
            "DELETE FROM auth_credentials WHERE id = ? AND user_id = ?",
            (credential_row_id, user_id),
        )

    return cursor.rowcount > 0


def begin_registration(user: dict) -> dict:
    if not WEBAUTHN_ENABLED:
        raise ValueError("Windows Hello is disabled on this server.")

    options = generate_registration_options(
        rp_id=RP_ID,
        rp_name=RP_NAME,
        user_id=f"nexus:{user['id']}".encode("utf-8"),
        user_name=user["username"],
        user_display_name=user["username"],
        authenticator_selection=AuthenticatorSelectionCriteria(
            authenticator_attachment=AuthenticatorAttachment.PLATFORM,
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=_unb64url(item["credential_id"]))
            for item in _all_credentials()
        ],
    )
    challenge_id = _store_challenge("register", user["id"], options.challenge)

    return {
        "challenge_id": challenge_id,
        "options": json.loads(options_to_json(options)),
    }


def finish_registration(
    user: dict, challenge_id: str, credential: dict, label: str | None
) -> list[dict]:
    entry = _pop_challenge(challenge_id, "register")

    if entry is None or entry[0] != user["id"]:
        raise ValueError("That registration expired. Try again.")

    verification = verify_registration_response(
        credential=credential,
        expected_challenge=entry[1],
        expected_rp_id=RP_ID,
        expected_origin=ORIGINS,
        require_user_verification=True,
    )

    credential_id = _b64url(verification.credential_id)
    transports = credential.get("response", {}).get("transports") or []

    if not isinstance(transports, list):
        transports = []

    try:
        _add_credential(
            user["id"],
            credential_id,
            verification.credential_public_key,
            verification.sign_count,
            [str(item)[:20] for item in transports],
            label,
        )
    except sqlite3.IntegrityError as error:
        raise ValueError("That Windows Hello credential is already registered.") from error

    return list_credentials(user["id"])


def begin_authentication() -> dict:
    if not WEBAUTHN_ENABLED:
        raise ValueError("Windows Hello is disabled on this server.")

    credentials = _all_credentials()

    if not credentials:
        raise ValueError("No Windows Hello credential is registered.")

    options = generate_authentication_options(
        rp_id=RP_ID,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=_unb64url(item["credential_id"]))
            for item in credentials
        ],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    challenge_id = _store_challenge("login", None, options.challenge)

    return {
        "challenge_id": challenge_id,
        "options": json.loads(options_to_json(options)),
    }


def finish_authentication(challenge_id: str, credential: dict) -> dict:
    entry = _pop_challenge(challenge_id, "login")

    if entry is None:
        raise ValueError("That sign-in attempt expired. Try again.")

    raw_id = credential.get("rawId") or credential.get("id")

    if not raw_id:
        raise ValueError("Malformed Windows Hello response.")

    stored = _get_credential(_b64url(_unb64url(raw_id)))

    if stored is None:
        raise ValueError("That Windows Hello credential is not registered.")

    verification = verify_authentication_response(
        credential=credential,
        expected_challenge=entry[1],
        expected_rp_id=RP_ID,
        expected_origin=ORIGINS,
        credential_public_key=stored["public_key"],
        credential_current_sign_count=stored["sign_count"],
        require_user_verification=True,
    )

    now = _now()

    with connection() as conn:
        conn.execute(
            "UPDATE auth_credentials SET sign_count = ?, last_used_at = ? WHERE id = ?",
            (verification.new_sign_count, now, stored["id"]),
        )

    user = get_user(stored["user_id"])

    if user is None:
        raise ValueError("The account for this credential no longer exists.")

    return user


def reset_throttle() -> None:
    with _attempts_lock:
        _attempts.clear()


if __name__ == "__main__":
    import sys

    arguments = sys.argv[1:]

    if arguments[:1] != ["reset"] or "--yes" not in arguments:
        print("Usage: python -m app.auth reset --yes")
        raise SystemExit(2)

    init_db()

    with connection() as conn:
        users = conn.execute("SELECT COUNT(*) FROM auth_users").fetchone()[0]
        sessions = conn.execute("SELECT COUNT(*) FROM auth_sessions").fetchone()[0]
        conn.execute("DELETE FROM auth_credentials")
        conn.execute("DELETE FROM auth_sessions")
        conn.execute("DELETE FROM auth_events")
        conn.execute("DELETE FROM auth_users")

    print(
        f"Removed {users} account(s) and {sessions} session(s). "
        "The next page load will ask for first-run setup."
    )
