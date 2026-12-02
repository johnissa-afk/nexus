"""SQLite persistence for NEXUS conversations.

Local-first by design: a single file on disk, no server, no ORM.
Every public function opens its own short-lived connection so calls are
safe to run from FastAPI's thread pool.
"""

import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "nexus.db"
DB_PATH = Path(os.getenv("NEXUS_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()
BACKUP_DIR = Path(
    os.getenv("NEXUS_BACKUP_DIR", str(DB_PATH.parent / "backups"))
).expanduser()
MAX_LOCAL_BACKUPS = max(1, int(os.getenv("NEXUS_BACKUP_KEEP", "10")))

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    provider    TEXT NOT NULL DEFAULT 'ollama',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content         TEXT NOT NULL,
    model           TEXT,
    created_at      TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation
    ON messages (conversation_id, id);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def connection():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)


def database_size() -> int:
    """Bytes used by the database, including its WAL sidecar files."""
    total = 0

    for suffix in ("", "-wal", "-shm"):
        path = Path(f"{DB_PATH}{suffix}")

        if path.exists():
            total += path.stat().st_size

    return total


def backup_database(destination: str | Path) -> dict:
    """Write a consistent snapshot of the live database using SQLite's backup API."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    source = sqlite3.connect(DB_PATH, timeout=10.0)
    target = sqlite3.connect(destination)

    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    stat = destination.stat()

    return {
        "name": destination.name,
        "path": str(destination),
        "size": stat.st_size,
        "created_at": datetime.fromtimestamp(
            stat.st_mtime, timezone.utc
        ).isoformat(timespec="seconds"),
    }


def list_backups(limit: int = MAX_LOCAL_BACKUPS) -> list[dict]:
    if not BACKUP_DIR.exists():
        return []

    files = sorted(
        BACKUP_DIR.glob("nexus-*.db"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )

    return [
        {
            "name": path.name,
            "path": str(path),
            "size": path.stat().st_size,
            "created_at": datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc
            ).isoformat(timespec="seconds"),
        }
        for path in files[:limit]
    ]


def prune_backups(keep: int = MAX_LOCAL_BACKUPS) -> None:
    if not BACKUP_DIR.exists():
        return

    files = sorted(
        BACKUP_DIR.glob("nexus-*.db"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )

    for old in files[max(keep, 1):]:
        try:
            old.unlink()
        except OSError:
            pass


RESTORE_TABLES = (
    "conversations",
    "messages",
    "automations",
    "automation_runs",
    "security_devices",
    "security_findings",
    "trading_orders",
    "trading_events",
    "qa_scans",
)


def inspect_database(path: str | Path) -> dict:
    """Read-only integrity check and row counts for a candidate backup."""
    path = Path(path)
    conn = sqlite3.connect(
        f"{path.as_uri()}?mode=ro&immutable=1", uri=True, timeout=10.0
    )

    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        counts = {}

        for table in RESTORE_TABLES:
            if table in tables:
                counts[table] = conn.execute(
                    f'SELECT COUNT(*) FROM "{table}"'
                ).fetchone()[0]
    finally:
        conn.close()

    return {
        "integrity": integrity,
        "tables": sorted(tables),
        "counts": counts,
    }


def restore_database(name: str) -> dict:
    """Replace the live database with a verified local snapshot.

    A pre-restore snapshot is always written first. SQLite's backup API copies
    page-by-page, so readers never observe a half-written database; callers
    should re-run the module migrations afterwards.
    """
    name = Path(name).name.strip()

    if not name or not name.endswith(".db") or not Path(name).match("nexus-*.db"):
        raise ValueError("Choose a NEXUS backup file.")

    if not BACKUP_DIR.exists():
        raise FileNotFoundError("No local backups are available.")

    source = BACKUP_DIR / name

    if not source.is_file():
        raise FileNotFoundError(f"Backup {name} was not found.")

    inspection = inspect_database(source)

    if inspection["integrity"] != "ok":
        raise ValueError(
            f"Backup failed its integrity check: {inspection['integrity']}"
        )

    if "conversations" not in inspection["tables"] or "messages" not in inspection["tables"]:
        raise ValueError("That file does not look like a NEXUS database.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    safety = backup_database(
        BACKUP_DIR / f"nexus-prerestore-{stamp}-{uuid.uuid4().hex[:6]}.db"
    )

    reader = sqlite3.connect(
        f"{source.as_uri()}?mode=ro&immutable=1", uri=True, timeout=10.0
    )
    live = sqlite3.connect(DB_PATH, timeout=10.0)

    try:
        live.execute("PRAGMA busy_timeout=5000")
        reader.backup(live)
        live.commit()
    finally:
        live.close()
        reader.close()

    prune_backups()

    return {
        "restored": name,
        "pre_restore": safety,
        "verified": inspection,
    }


def _row_to_conversation(row: sqlite3.Row) -> dict:
    data = dict(row)
    data["message_count"] = data.get("message_count", 0)
    return data


def create_conversation(title: str, provider: str) -> dict:
    now = _now()
    conversation = {
        "id": uuid.uuid4().hex,
        "title": title,
        "provider": provider,
        "created_at": now,
        "updated_at": now,
    }

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO conversations (id, title, provider, created_at, updated_at)
            VALUES (:id, :title, :provider, :created_at, :updated_at)
            """,
            conversation,
        )

    conversation["message_count"] = 0
    return conversation


def list_conversations(limit: int = 50) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.title, c.provider, c.created_at, c.updated_at,
                   COUNT(m.id) AS message_count
            FROM conversations AS c
            LEFT JOIN messages AS m ON m.conversation_id = c.id
            GROUP BY c.id
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    return [_row_to_conversation(row) for row in rows]


def get_conversation(conversation_id: str) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            """
            SELECT id, title, provider, created_at, updated_at
            FROM conversations
            WHERE id = ?
            """,
            (conversation_id,),
        ).fetchone()

        if row is None:
            return None

        message_rows = conn.execute(
            """
            SELECT role, content, model, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id
            """,
            (conversation_id,),
        ).fetchall()

    conversation = dict(row)
    conversation["messages"] = [dict(message) for message in message_rows]
    return conversation


def get_recent_messages(conversation_id: str, limit: int = 20) -> list[dict]:
    """Return the newest `limit` messages in chronological order."""
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT role, content
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (conversation_id, limit),
        ).fetchall()

    return [dict(row) for row in reversed(rows)]


def add_exchange(
    conversation_id: str,
    user_message: str,
    assistant_message: str,
    provider: str,
    model: str | None = None,
) -> None:
    """Persist one user/assistant pair and touch the conversation."""
    now = _now()

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, model, created_at)
            VALUES (?, 'user', ?, NULL, ?)
            """,
            (conversation_id, user_message, now),
        )
        conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, model, created_at)
            VALUES (?, 'assistant', ?, ?, ?)
            """,
            (conversation_id, assistant_message, model, now),
        )
        conn.execute(
            """
            UPDATE conversations
            SET updated_at = ?, provider = ?
            WHERE id = ?
            """,
            (now, provider, conversation_id),
        )


def delete_conversation(conversation_id: str) -> bool:
    with connection() as conn:
        cursor = conn.execute(
            "DELETE FROM conversations WHERE id = ?",
            (conversation_id,),
        )
        deleted = cursor.rowcount > 0

    return deleted
