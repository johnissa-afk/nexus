"""Single-user local authentication for NEXUS.

The dashboard controls trading, scans, files, and local telemetry, so nothing
is served until the operator has signed in. This module keeps that gate local:
credentials and sessions live in the same SQLite file as the rest of NEXUS,
passwords are salted PBKDF2-SHA256 hashes, and session tokens are stored only
as SHA-256 digests. No auth data leaves the machine.
"""

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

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

PBKDF2_ITERATIONS = 260_000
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
    expires_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_auth_sessions_user
    ON auth_sessions (user_id);
"""

_attempts: dict[str, tuple[int, float, float]] = {}
_attempts_lock = threading.Lock()


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)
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

    if has_user():
        raise ValueError("An account already exists.")

    now = _now()

    try:
        with connection() as conn:
            cursor = conn.execute(
                """
                INSERT INTO auth_users (username, password_hash, created_at)
                VALUES (?, ?, ?)
                """,
                (username, _hash_password(password), now),
            )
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
        # Still burn a hash so a missing user is not obviously faster.
        _check_password(password, _hash_password("timing-equalizer"))
        return None

    if not _check_password(password, row["password_hash"]):
        return None

    return {"id": row["id"], "username": row["username"]}


def start_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO auth_sessions (token_hash, user_id, created_at, expires_at)
            VALUES (?, ?, ?, ?)
            """,
            (_token_hash(token), user_id, now, _expiry()),
        )
        conn.execute("DELETE FROM auth_sessions WHERE expires_at <= ?", (now,))

    return token


def session_user(token: str | None) -> dict | None:
    if not token:
        return None

    now = _now()

    with connection() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username, s.expires_at
            FROM auth_sessions AS s
            JOIN auth_users AS u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (_token_hash(token),),
        ).fetchone()

        if row is None:
            return None

        if row["expires_at"] <= now:
            conn.execute(
                "DELETE FROM auth_sessions WHERE token_hash = ?",
                (_token_hash(token),),
            )
            return None

    return {"id": row["id"], "username": row["username"]}


def end_session(token: str | None) -> None:
    if not token:
        return

    with connection() as conn:
        conn.execute(
            "DELETE FROM auth_sessions WHERE token_hash = ?", (_token_hash(token),)
        )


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
        conn.execute("DELETE FROM auth_sessions")
        conn.execute("DELETE FROM auth_users")

    print(
        f"Removed {users} account(s) and {sessions} session(s). "
        "The next page load will ask for first-run setup."
    )
