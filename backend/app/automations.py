"""Storage and scheduling state for NEXUS automations.

Safety model:
- Only an allowlisted set of actions can be stored. Anything else (notably
  shell commands) is rejected before it reaches the database.
- An automation cannot be enabled unless it has been explicitly authorized.
- Every execution is recorded, including failures, so nothing runs silently.
"""

import re
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .db import connection

ALLOWED_ACTIONS = (
    "chat",
    "monitor_report",
    "security_scan",
    "qa_scan",
    "backup",
    "backup_verify",
    "trading_digest",
)
MAX_RUNS_PER_AUTOMATION = 50
SCHEDULE_TYPES = ("interval", "time", "once")
ALL_DAYS = "0,1,2,3,4,5,6"
# A fixed-time job that is later than this when the scheduler wakes up (for
# example because the PC was off) is skipped and logged, not run late.
MISSED_GRACE_MINUTES = 15
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

_ACTION_CHECK = (
    "'chat', 'monitor_report', 'security_scan', 'qa_scan', 'backup', "
    "'backup_verify', 'trading_digest'"
)

_AUTOMATION_COLUMNS = f"""
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    action           TEXT NOT NULL CHECK (action IN ({_ACTION_CHECK})),
    prompt           TEXT NOT NULL DEFAULT '',
    target           TEXT NOT NULL DEFAULT '',
    provider         TEXT NOT NULL DEFAULT 'ollama'
                     CHECK (provider IN ('ollama', 'openai', 'gemini')),
    interval_minutes INTEGER NOT NULL DEFAULT 60,
    schedule_type    TEXT NOT NULL DEFAULT 'interval',
    time_of_day      TEXT,
    days_of_week     TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',
    run_at           TEXT,
    enabled          INTEGER NOT NULL DEFAULT 0,
    authorized       INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    last_run_at      TEXT,
    next_run_at      TEXT,
    then_automation_id TEXT
"""

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS automations ({_AUTOMATION_COLUMNS});

CREATE TABLE IF NOT EXISTS automation_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    automation_id   TEXT NOT NULL REFERENCES automations(id) ON DELETE CASCADE,
    trigger         TEXT NOT NULL,
    status          TEXT NOT NULL,
    output          TEXT,
    error           TEXT,
    started_at      TEXT NOT NULL,
    finished_at     TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_automation
    ON automation_runs (automation_id, id DESC);

CREATE INDEX IF NOT EXISTS idx_automations_due
    ON automations (enabled, next_run_at);
"""


def _migrate_action_check(conn) -> None:
    """Widen the action CHECK constraint and add columns on older databases."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'automations'"
    ).fetchone()
    sql = (row["sql"] if row else "") or ""

    if all(f"'{action}'" in sql for action in ALLOWED_ACTIONS) and "target" in sql:
        return

    conn.commit()
    conn.execute("PRAGMA foreign_keys=OFF")

    try:
        conn.executescript(
            "BEGIN;"
            f"CREATE TABLE automations_new ({_AUTOMATION_COLUMNS});"
            """
            INSERT INTO automations_new (
                id, name, action, prompt, target, provider, interval_minutes,
                schedule_type, time_of_day, days_of_week, run_at, enabled,
                authorized, created_at, updated_at, last_run_at, next_run_at,
                then_automation_id
            )
            SELECT
                id, name, action, COALESCE(prompt, ''),
                COALESCE(target, ''), provider, interval_minutes, schedule_type,
                time_of_day, days_of_week, run_at, enabled, authorized,
                created_at, updated_at, last_run_at, next_run_at,
                then_automation_id
              FROM automations;
            DROP TABLE automations;
            ALTER TABLE automations_new RENAME TO automations;
            CREATE INDEX IF NOT EXISTS idx_automations_due
                ON automations (enabled, next_run_at);
            COMMIT;
            """
        )
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


def has_running_runs() -> bool:
    with connection() as conn:
        return conn.execute(
            "SELECT 1 FROM automation_runs WHERE status = 'running' LIMIT 1"
        ).fetchone() is not None


def recover_interrupted_runs() -> int:
    """Close runs left 'running' by a crash or restart.

    They are not retried automatically: scheduled actions can send messages,
    start scans, or back up files, so a retry must be an explicit user choice.
    """
    now = _iso(_now())

    with connection() as conn:
        running = conn.execute(
            "SELECT COUNT(*) FROM automation_runs WHERE status = 'running'"
        ).fetchone()[0]

        if running:
            conn.execute(
                """
                UPDATE automation_runs
                   SET status = 'error',
                       error = 'Interrupted by a backend restart. Not retried automatically; run it again if needed.',
                       finished_at = ?
                 WHERE status = 'running'
                """,
                (now,),
            )

    return running


def init_db() -> int:
    with connection() as conn:
        conn.executescript(SCHEMA)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(automations)")}

        for name, definition in (
            ("schedule_type", "TEXT NOT NULL DEFAULT 'interval'"),
            ("time_of_day", "TEXT"),
            ("days_of_week", "TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6'"),
            ("run_at", "TEXT"),
            ("target", "TEXT NOT NULL DEFAULT ''"),
            ("then_automation_id", "TEXT"),
        ):
            if name not in columns:
                conn.execute(f"ALTER TABLE automations ADD COLUMN {name} {definition}")

        _migrate_action_check(conn)

    recovered = recover_interrupted_runs()

    with connection() as conn:
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS idx_automation_runs_active
                ON automation_runs (automation_id)
             WHERE status = 'running'
            """
        )

    return recovered


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _as_automation(row) -> dict:
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    item["authorized"] = bool(item["authorized"])
    return item


def _parse_run_at(value: str) -> datetime:
    """Parse a one-off timestamp. A value without an offset is this PC's local time."""
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "The one-off time must look like 2026-12-05T14:00."
        ) from exc

    if parsed.tzinfo is None:
        parsed = parsed.astimezone()

    return parsed.astimezone(timezone.utc)


def normalize_schedule(
    schedule_type: str,
    time_of_day: str | None,
    days_of_week: str | list | None,
    run_at: str | None = None,
    require_future: bool = True,
) -> tuple[str, str | None, str, str | None]:
    if schedule_type not in SCHEDULE_TYPES:
        raise ValueError("Schedule type must be 'interval', 'time', or 'once'.")

    if isinstance(days_of_week, (list, tuple)):
        days_of_week = ",".join(str(day) for day in days_of_week)

    days = sorted({int(day) for day in (ALL_DAYS if days_of_week is None else days_of_week).split(",") if day.strip().isdigit()})

    if not days or any(day not in range(7) for day in days):
        raise ValueError("Choose at least one weekday.")

    if schedule_type == "time" and not (time_of_day and TIME_RE.match(time_of_day)):
        raise ValueError("Time of day must look like 08:30 (24-hour, this PC's clock).")

    if schedule_type == "once":
        if not run_at:
            raise ValueError("Choose the date and time for this one-off run.")

        moment = _parse_run_at(run_at)

        if require_future and moment <= _now() + timedelta(seconds=30):
            raise ValueError(
                "That one-off time has already passed. Choose a future date and time."
            )

        return schedule_type, None, ALL_DAYS, _iso(moment)

    return (
        schedule_type,
        (time_of_day if schedule_type == "time" else None),
        ",".join(str(day) for day in days),
        None,
    )


def compute_next_run(item: dict, after: datetime) -> str | None:
    """Next run as a UTC ISO string. Fixed-time schedules use this PC's local clock (DST-aware)."""
    schedule_type = item.get("schedule_type", "interval")

    if schedule_type == "once":
        if not item.get("run_at"):
            return None

        moment = datetime.fromisoformat(item["run_at"])
        return _iso(moment) if moment > after else None

    if schedule_type != "time":
        return _iso(after + timedelta(minutes=item["interval_minutes"]))

    hour, minute = (int(part) for part in item["time_of_day"].split(":"))
    days = {int(day) for day in (item.get("days_of_week") or ALL_DAYS).split(",")}
    local_after = after.astimezone()

    for offset in range(0, 9):
        day = local_after.date() + timedelta(days=offset)

        if day.weekday() not in days:
            continue

        candidate = datetime(day.year, day.month, day.day, hour, minute).astimezone()

        if candidate > after:
            return _iso(candidate.astimezone(timezone.utc))

    raise ValueError("Could not compute the next run time.")


def local_timezone_label() -> str:
    offset = datetime.now().astimezone().utcoffset()
    minutes = int(offset.total_seconds() // 60) if offset else 0
    sign = "+" if minutes >= 0 else "-"
    return f"UTC{sign}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"


def _validate_action_fields(action: str, prompt: str, target: str) -> None:
    if action == "chat" and not (prompt or "").strip():
        raise ValueError("A chat automation needs a prompt.")

    if action == "qa_scan":
        target = (target or "").strip()

        if not target:
            raise ValueError("A QA scan automation needs a target URL.")

        parts = urlsplit(target if "://" in target else f"https://{target}")

        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Enter a valid http:// or https:// address.")


def _validate_chain(automation_id: str, then_id: str | None) -> None:
    """Reject self-links, missing targets, and loops in the success chain."""
    if not then_id:
        return

    if then_id == automation_id:
        raise ValueError("An automation cannot chain to itself.")

    seen = {automation_id}
    cursor = then_id

    for _ in range(20):
        if cursor in seen:
            raise ValueError("That chain would create a loop.")

        seen.add(cursor)
        item = get_automation(cursor)

        if item is None:
            raise ValueError("The chained automation does not exist.")

        cursor = item.get("then_automation_id")

        if not cursor:
            return

    raise ValueError("The chain is too long (maximum 20 steps).")


def create_automation(
    name: str,
    action: str,
    prompt: str,
    provider: str,
    interval_minutes: int,
    authorized: bool,
    enabled: bool,
    schedule_type: str = "interval",
    time_of_day: str | None = None,
    days_of_week: str | list | None = None,
    run_at: str | None = None,
    target: str = "",
    then_automation_id: str | None = None,
) -> dict:
    schedule_type, time_of_day, days_of_week, run_at = normalize_schedule(
        schedule_type, time_of_day, days_of_week, run_at
    )

    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Action '{action}' is not permitted.")

    _validate_action_fields(action, prompt, target)
    then_automation_id = (then_automation_id or "").strip() or None
    _validate_chain("", then_automation_id)

    if enabled and not authorized:
        raise ValueError("An automation must be authorized before it can run.")

    now = _now()

    automation = {
        "id": uuid.uuid4().hex,
        "name": name,
        "action": action,
        "prompt": prompt,
        "target": (target or "").strip(),
        "provider": provider,
        "interval_minutes": interval_minutes,
        "schedule_type": schedule_type,
        "time_of_day": time_of_day,
        "days_of_week": days_of_week,
        "run_at": run_at,
        "enabled": int(enabled),
        "authorized": int(authorized),
        "created_at": _iso(now),
        "updated_at": _iso(now),
        "last_run_at": None,
        "next_run_at": None,
        "then_automation_id": then_automation_id,
    }
    automation["next_run_at"] = compute_next_run(automation, now) if enabled and authorized else None

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO automations (
                id, name, action, prompt, target, provider, interval_minutes,
                schedule_type, time_of_day, days_of_week, run_at,
                enabled, authorized, created_at, updated_at,
                last_run_at, next_run_at, then_automation_id
            ) VALUES (
                :id, :name, :action, :prompt, :target, :provider, :interval_minutes,
                :schedule_type, :time_of_day, :days_of_week, :run_at,
                :enabled, :authorized, :created_at, :updated_at,
                :last_run_at, :next_run_at, :then_automation_id
            )
            """,
            automation,
        )

    return get_automation(automation["id"])


def list_automations() -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT a.*,
                   (SELECT COUNT(*)
                      FROM automation_runs r
                     WHERE r.automation_id = a.id) AS run_count,
                   (SELECT status
                      FROM automation_runs r
                     WHERE r.automation_id = a.id
                     ORDER BY r.id DESC LIMIT 1) AS last_status,
                   (SELECT error
                      FROM automation_runs r
                     WHERE r.automation_id = a.id
                     ORDER BY r.id DESC LIMIT 1) AS last_error
              FROM automations a
             ORDER BY a.created_at DESC
            """
        ).fetchall()

    return [_as_automation(row) for row in rows]


def get_automation(automation_id: str) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM automations WHERE id = ?",
            (automation_id,),
        ).fetchone()

    return _as_automation(row) if row else None


def update_automation(automation_id: str, changes: dict) -> dict | None:
    current = get_automation(automation_id)

    if current is None:
        return None

    merged = {**current, **changes}

    if merged["action"] not in ALLOWED_ACTIONS:
        raise ValueError(f"Action '{merged['action']}' is not permitted.")

    merged["target"] = (merged.get("target") or "").strip()
    merged["then_automation_id"] = (
        merged.get("then_automation_id") or ""
    ).strip() or None
    _validate_action_fields(merged["action"], merged["prompt"], merged["target"])
    _validate_chain(automation_id, merged["then_automation_id"])

    if not merged["authorized"]:
        merged["enabled"] = False

    if merged["enabled"] and not merged["authorized"]:
        raise ValueError("An automation must be authorized before it can run.")

    (
        merged["schedule_type"],
        merged["time_of_day"],
        merged["days_of_week"],
        merged["run_at"],
    ) = normalize_schedule(
        merged["schedule_type"],
        merged.get("time_of_day"),
        merged.get("days_of_week"),
        merged.get("run_at"),
        require_future=bool(merged["enabled"]),
    )

    now = _now()
    schedule_keys = (
        "interval_minutes", "schedule_type", "time_of_day",
        "days_of_week", "run_at",
    )
    schedule_changed = any(merged[key] != current[key] for key in schedule_keys)
    becoming_enabled = merged["enabled"] and not current["enabled"]

    if merged["enabled"]:
        if becoming_enabled or schedule_changed or not current["next_run_at"]:
            merged["next_run_at"] = compute_next_run(merged, now)

            if merged["schedule_type"] == "once" and not merged["next_run_at"]:
                raise ValueError(
                    "That one-off time has already passed. Choose a future date and time."
                )
    else:
        merged["next_run_at"] = None

    with connection() as conn:
        conn.execute(
            """
            UPDATE automations
               SET name = ?, action = ?, prompt = ?, target = ?, provider = ?,
                   interval_minutes = ?, schedule_type = ?, time_of_day = ?,
                   days_of_week = ?, run_at = ?, enabled = ?, authorized = ?,
                   updated_at = ?, next_run_at = ?, then_automation_id = ?
             WHERE id = ?
            """,
            (
                merged["name"],
                merged["action"],
                merged["prompt"],
                merged["target"],
                merged["provider"],
                merged["interval_minutes"],
                merged["schedule_type"],
                merged["time_of_day"],
                merged["days_of_week"],
                merged["run_at"],
                int(merged["enabled"]),
                int(merged["authorized"]),
                _iso(now),
                merged["next_run_at"],
                merged["then_automation_id"],
                automation_id,
            ),
        )

    return get_automation(automation_id)


def delete_automation(automation_id: str) -> bool:
    with connection() as conn:
        conn.execute(
            "UPDATE automations SET then_automation_id = NULL "
            "WHERE then_automation_id = ?",
            (automation_id,),
        )
        cursor = conn.execute(
            "DELETE FROM automations WHERE id = ?",
            (automation_id,),
        )
        deleted = cursor.rowcount > 0

    return deleted


def due_automations() -> list[dict]:
    now = _now()

    with connection() as conn:
        rows = conn.execute(
            """
            SELECT *
              FROM automations
             WHERE enabled = 1
               AND authorized = 1
               AND next_run_at IS NOT NULL
               AND next_run_at <= ?
             ORDER BY next_run_at
            """,
            (_iso(now),),
        ).fetchall()

    due = []

    for row in rows:
        item = _as_automation(row)
        scheduled = datetime.fromisoformat(item["next_run_at"])

        if item["schedule_type"] in ("time", "once") and now - scheduled > timedelta(minutes=MISSED_GRACE_MINUTES):
            _skip_missed(item, scheduled, now)
            continue

        due.append(item)

    return due


def _skip_missed(item: dict, scheduled: datetime, now: datetime) -> None:
    """Record that a fixed-time run was missed (PC off or backend stopped) and move on."""
    if item["schedule_type"] == "once":
        message = (
            f"Missed the {scheduled.astimezone():%Y-%m-%d %H:%M} one-off run "
            "(NEXUS was not running). Not run late; the job is now paused."
        )
        update = (
            "UPDATE automations SET enabled = 0, next_run_at = NULL, updated_at = ? "
            "WHERE id = ?"
        )
        params = (_iso(now), item["id"])
    else:
        message = (
            f"Missed the {scheduled.astimezone():%H:%M} run "
            "(NEXUS was not running). Not run late."
        )
        update = (
            "UPDATE automations SET next_run_at = ?, updated_at = ? WHERE id = ?"
        )
        params = (compute_next_run(item, now), _iso(now), item["id"])

    with connection() as conn:
        conn.execute(update, params)
        conn.execute(
            "INSERT INTO automation_runs (automation_id, trigger, status, error, started_at, finished_at) "
            "VALUES (?, 'schedule', 'skipped', ?, ?, ?)",
            (item["id"], message, _iso(now), _iso(now)),
        )


def start_run(automation_id: str, trigger: str) -> int:
    """Reserve a run, advance the schedule, and record a 'running' entry."""
    now = _now()

    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM automations WHERE id = ?",
            (automation_id,),
        ).fetchone()

        if row is None:
            raise ValueError("Automation not found.")

        is_one_off = row["schedule_type"] == "once"
        fires_schedule = is_one_off and trigger == "schedule"

        if fires_schedule:
            next_run_at = None
            enabled = 0
        elif is_one_off:
            # A manual run does not consume the scheduled one-off slot.
            next_run_at = row["next_run_at"]
            enabled = row["enabled"]
        else:
            next_run_at = compute_next_run(dict(row), now) if row["enabled"] else None
            enabled = row["enabled"]

        conn.execute(
            """
            UPDATE automations
               SET last_run_at = ?, next_run_at = ?, updated_at = ?,
                   enabled = ?
             WHERE id = ?
            """,
            (_iso(now), next_run_at, _iso(now), enabled, automation_id),
        )

        try:
            cursor = conn.execute(
                """
                INSERT INTO automation_runs (
                    automation_id, trigger, status, started_at
                ) VALUES (?, ?, 'running', ?)
                """,
                (automation_id, trigger, _iso(now)),
            )
        except sqlite3.IntegrityError as error:
            raise ValueError(
                "That automation is already running; wait for it to finish."
            ) from error

        run_id = cursor.lastrowid

        conn.execute(
            """
            DELETE FROM automation_runs
             WHERE automation_id = ?
               AND id NOT IN (
                   SELECT id FROM automation_runs
                    WHERE automation_id = ?
                    ORDER BY id DESC
                    LIMIT ?
               )
            """,
            (automation_id, automation_id, MAX_RUNS_PER_AUTOMATION),
        )

    return run_id


def finish_run(
    run_id: int,
    status: str,
    output: str | None = None,
    error: str | None = None,
) -> None:
    with connection() as conn:
        conn.execute(
            """
            UPDATE automation_runs
               SET status = ?, output = ?, error = ?, finished_at = ?
             WHERE id = ?
            """,
            (status, output, error, _iso(_now()), run_id),
        )


def get_run(run_id: int) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM automation_runs WHERE id = ?",
            (run_id,),
        ).fetchone()

    return dict(row) if row else None


def list_runs(automation_id: str, limit: int = 10) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            """
            SELECT id, automation_id, trigger, status, output, error,
                   started_at, finished_at
              FROM automation_runs
             WHERE automation_id = ?
             ORDER BY id DESC
             LIMIT ?
            """,
            (automation_id, limit),
        ).fetchall()

    return [dict(row) for row in rows]


def next_scheduled() -> dict | None:
    """The enabled job that will run next, or None."""
    with connection() as conn:
        row = conn.execute(
            """
            SELECT id, name, action, next_run_at
              FROM automations
             WHERE enabled = 1 AND authorized = 1 AND next_run_at IS NOT NULL
             ORDER BY next_run_at
             LIMIT 1
            """
        ).fetchone()

    return dict(row) if row else None


def stats() -> dict:
    with connection() as conn:
        automations = conn.execute(
            "SELECT COUNT(*) AS total FROM automations"
        ).fetchone()["total"]
        enabled = conn.execute(
            "SELECT COUNT(*) AS total FROM automations WHERE enabled = 1"
        ).fetchone()["total"]
        runs = conn.execute(
            "SELECT COUNT(*) AS total FROM automation_runs"
        ).fetchone()["total"]

    return {"automations": automations, "enabled": enabled, "runs": runs}
