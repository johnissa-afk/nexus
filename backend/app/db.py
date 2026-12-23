"""SQLite persistence for NEXUS conversations.

Local-first by design: a single file on disk, no server, no ORM.
Every public function opens its own short-lived connection so calls are
safe to run from FastAPI's thread pool.
"""

import base64
import os
import secrets
import sqlite3
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

try:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
except ImportError:  # Encryption stays optional when the package is absent.
    hashes = AESGCM = PBKDF2HMAC = None

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "nexus.db"
DB_PATH = Path(os.getenv("NEXUS_DB_PATH", str(DEFAULT_DB_PATH))).expanduser()
BACKUP_DIR = Path(
    os.getenv("NEXUS_BACKUP_DIR", str(DB_PATH.parent / "backups"))
).expanduser()
MAX_LOCAL_BACKUPS = max(1, int(os.getenv("NEXUS_BACKUP_KEEP", "10")))
BACKUP_ENCRYPTION = os.getenv(
    "NEXUS_BACKUP_ENCRYPTION", "false"
).strip().lower() in {"1", "true", "yes", "on", "aes"}
BACKUP_KEY_FILE = Path(
    os.getenv("NEXUS_BACKUP_KEY_FILE", str(BACKUP_DIR / "backup.key"))
).expanduser()
BACKUP_MAGIC = b"NEXUSENC1"
BACKUP_KDF_ITERATIONS = 200_000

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

CREATE TABLE IF NOT EXISTS jarvis_decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action      TEXT NOT NULL,
    title       TEXT NOT NULL,
    module      TEXT NOT NULL DEFAULT 'system',
    output      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jarvis_decisions_created
    ON jarvis_decisions (id DESC);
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


def encrypted_name(path: str | Path) -> Path:
    path = Path(path)
    return path if path.name.endswith(".enc") else Path(f"{path}.enc")


def is_encrypted(path: str | Path) -> bool:
    return str(path).lower().endswith(".enc")


def _key_material() -> bytes:
    """Return key material from the env, or a locally generated key file."""
    explicit = os.getenv("NEXUS_BACKUP_KEY", "").strip()

    if explicit:
        return base64.urlsafe_b64decode(explicit)

    passphrase = os.getenv("NEXUS_BACKUP_PASSPHRASE", "").strip()

    if passphrase:
        return passphrase.encode("utf-8")

    BACKUP_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)

    if not BACKUP_KEY_FILE.exists():
        BACKUP_KEY_FILE.write_text(
            base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii"),
            encoding="ascii",
        )

        try:
            os.chmod(BACKUP_KEY_FILE, 0o600)
        except OSError:
            pass

    return BACKUP_KEY_FILE.read_text(encoding="ascii").strip().encode("ascii")


def _derive_key(salt: bytes) -> bytes:
    if PBKDF2HMAC is None:
        raise RuntimeError(
            "Backup encryption needs the 'cryptography' package. "
            "Install backend requirements and try again."
        )

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=BACKUP_KDF_ITERATIONS,
    )
    return kdf.derive(_key_material())


def encrypt_file(source: str | Path, destination: str | Path) -> dict:
    """Encrypt a file with AES-256-GCM and a per-file salt."""
    if AESGCM is None:
        raise RuntimeError("Backup encryption needs the 'cryptography' package.")

    source = Path(source)
    destination = Path(destination)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_derive_key(salt)).encrypt(
        nonce, source.read_bytes(), BACKUP_MAGIC
    )
    destination.write_bytes(BACKUP_MAGIC + salt + nonce + ciphertext)
    return {
        "encrypted": True,
        "name": destination.name,
        "path": str(destination),
        "size": destination.stat().st_size,
    }


def decrypt_file(source: str | Path, destination: str | Path) -> Path:
    if AESGCM is None:
        raise RuntimeError("Backup decryption needs the 'cryptography' package.")

    source = Path(source)
    destination = Path(destination)
    blob = source.read_bytes()
    prefix = len(BACKUP_MAGIC)

    if not blob.startswith(BACKUP_MAGIC) or len(blob) < prefix + 28:
        raise ValueError("That file is not a NEXUS encrypted backup.")

    salt = blob[prefix:prefix + 16]
    nonce = blob[prefix + 16:prefix + 28]
    ciphertext = blob[prefix + 28:]

    try:
        plaintext = AESGCM(_derive_key(salt)).decrypt(
            nonce, ciphertext, BACKUP_MAGIC
        )
    except Exception as exc:
        raise ValueError(
            "Could not decrypt this backup. Check NEXUS_BACKUP_KEY or "
            "NEXUS_BACKUP_PASSPHRASE."
        ) from exc

    destination.write_bytes(plaintext)
    return destination


def _backup_files() -> list[Path]:
    if not BACKUP_DIR.exists():
        return []

    return sorted(
        list(BACKUP_DIR.glob("nexus-*.db"))
        + list(BACKUP_DIR.glob("nexus-*.db.enc")),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )


def backup_database(destination: str | Path, encrypt: bool | None = None) -> dict:
    """Write a consistent snapshot of the live database using SQLite's backup API.

    When encryption is enabled the snapshot is written as AES-256-GCM ciphertext
    with a `.db.enc` suffix. The plaintext temporary copy is removed immediately.
    """
    encrypt = BACKUP_ENCRYPTION if encrypt is None else bool(encrypt)
    destination = encrypted_name(destination) if encrypt else Path(destination)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    plaintext = destination

    if encrypt:
        handle, temporary = tempfile.mkstemp(
            prefix="nexus-encrypt-", suffix=".db", dir=destination.parent
        )
        os.close(handle)
        plaintext = Path(temporary)

    try:
        source = sqlite3.connect(DB_PATH, timeout=10.0)
        target = sqlite3.connect(plaintext)

        try:
            source.backup(target)
        finally:
            target.close()
            source.close()

        if encrypt:
            encrypt_file(plaintext, destination)
    finally:
        if encrypt:
            plaintext.unlink(missing_ok=True)

    stat = destination.stat()

    return {
        "name": destination.name,
        "path": str(destination),
        "size": stat.st_size,
        "encrypted": bool(encrypt),
        "created_at": datetime.fromtimestamp(
            stat.st_mtime, timezone.utc
        ).isoformat(timespec="seconds"),
    }


def list_backups(limit: int = MAX_LOCAL_BACKUPS) -> list[dict]:
    files = _backup_files()

    return [
        {
            "name": path.name,
            "path": str(path),
            "size": path.stat().st_size,
            "encrypted": is_encrypted(path),
            "created_at": datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc
            ).isoformat(timespec="seconds"),
        }
        for path in files[:limit]
    ]


def prune_backups(keep: int = MAX_LOCAL_BACKUPS) -> None:
    for old in _backup_files()[max(keep, 1):]:
        try:
            old.unlink()
        except OSError:
            pass


def resolve_backup(name: str) -> Path:
    name = Path(str(name)).name.strip()
    plain = Path(name).match("nexus-*.db")
    sealed = Path(name).match("nexus-*.db.enc")

    if not name or not (plain or sealed):
        raise ValueError("Choose a NEXUS backup file.")

    if not BACKUP_DIR.exists():
        raise FileNotFoundError("No local backups are available.")

    source = BACKUP_DIR / name

    if not source.is_file():
        raise FileNotFoundError(f"Backup {name} was not found.")

    return source


def _plain_backup(source: Path) -> tuple[Path, Path | None]:
    """Return a readable database path, decrypting to a temporary file if needed."""
    if not is_encrypted(source):
        return source, None

    handle, temporary = tempfile.mkstemp(
        prefix="nexus-verify-", suffix=".db", dir=BACKUP_DIR
    )
    os.close(handle)
    path = Path(temporary)

    try:
        decrypt_file(source, path)
    except Exception:
        path.unlink(missing_ok=True)
        raise

    return path, path


def verify_backup(name: str) -> dict:
    """Verify a snapshot and prove it can be restored into a fresh database.

    This does not touch the live database. The candidate is copied through
    SQLite's backup API into a throwaway file, then checked for integrity and
    expected tables, which exercises the same path a real restore uses.
    """
    source = resolve_backup(name)
    path, temporary = _plain_backup(source)

    try:
        inspection = inspect_database(path)
        handle, target_path = tempfile.mkstemp(
            prefix="nexus-restore-test-", suffix=".db", dir=BACKUP_DIR
        )
        os.close(handle)

        try:
            reader = sqlite3.connect(
                f"{path.as_uri()}?mode=ro&immutable=1", uri=True, timeout=10.0
            )
            target = sqlite3.connect(target_path)

            try:
                reader.backup(target)
                integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
                counts = {}

                for table in RESTORE_TABLES:
                    try:
                        counts[table] = target.execute(
                            f'SELECT COUNT(*) FROM "{table}"'
                        ).fetchone()[0]
                    except sqlite3.Error:
                        pass
            finally:
                target.close()
                reader.close()

            if integrity != "ok":
                raise ValueError(
                    f"Restore test failed its integrity check: {integrity}"
                )

            if "conversations" not in inspection["tables"]:
                raise ValueError("That file does not look like a NEXUS database.")
        finally:
            Path(target_path).unlink(missing_ok=True)

        return {
            "name": source.name,
            "encrypted": is_encrypted(source),
            "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "integrity": inspection["integrity"],
            "restore_test": "ok",
            "tables": inspection["tables"],
            "counts": counts,
        }
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def verify_latest_backup() -> dict:
    backups = list_backups(1)

    if not backups:
        raise FileNotFoundError("No local backups are available to verify.")

    return verify_backup(backups[0]["name"])


RESTORE_TABLES = (
    "conversations",
    "messages",
    "automations",
    "automation_runs",
    "security_devices",
    "security_findings",
    "trading_orders",
    "trading_events",
    "trading_journal",
    "qa_scans",
    "alert_rules",
    "alert_events",
    "trend_points",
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
    source = resolve_backup(name)
    name = source.name
    verification = verify_backup(name)
    path, temporary = _plain_backup(source)

    try:
        inspection = inspect_database(path)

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
            f"{path.as_uri()}?mode=ro&immutable=1", uri=True, timeout=10.0
        )
        live = sqlite3.connect(DB_PATH, timeout=10.0)

        try:
            live.execute("PRAGMA busy_timeout=5000")
            reader.backup(live)
            live.commit()
        finally:
            live.close()
            reader.close()
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

    prune_backups()

    return {
        "restored": name,
        "pre_restore": safety,
        "verified": verification,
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
