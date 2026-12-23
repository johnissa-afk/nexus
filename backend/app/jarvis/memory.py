"""Durable decision history for confirmed JARVIS actions.

Only actions that actually ran are recorded. Rows are stored in the same
local SQLite database as conversations, so backups and restores include them.
"""

from datetime import datetime, timezone

from .. import db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record_decision(
    action: str,
    title: str,
    output: str,
    module: str | None = None,
) -> int:
    summary = " ".join(str(output or "").split())[:500]

    with db.connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO jarvis_decisions (action, title, module, output, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (action, str(title or action)[:120], module or "system", summary, _now()),
        )
        return cursor.lastrowid


def recent_decisions(limit: int = 5) -> list[dict]:
    try:
        count = max(1, min(int(limit), 20))
    except (TypeError, ValueError):
        count = 5

    with db.connection() as conn:
        rows = conn.execute(
            """
            SELECT id, action, title, module, output, created_at
              FROM jarvis_decisions
             ORDER BY id DESC
             LIMIT ?
            """,
            (count,),
        ).fetchall()

    return [dict(row) for row in rows]
