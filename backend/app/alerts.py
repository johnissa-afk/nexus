"""One alert-rule engine for system, security, QA, and trading signals.

A rule watches either a sampled metric (for example CPU above 90% for five
minutes) or a discrete event (a new LAN device or a stop-loss hit). Threshold
rules must stay true for their duration before firing, and every rule has a
cooldown so a sustained condition does not spam toasts.

Actions are deliberately narrow: a desktop notification, or one authorized
automation job. The actual automation runner is registered by `main` so this
module never imports the API layer.
"""

import asyncio
import logging
from datetime import datetime, timezone

from .db import connection

logger = logging.getLogger("nexus.alerts")

MODULES = ("system", "security", "qa", "trading")

# metric -> (module, label, unit, is_event)
METRIC_INFO = {
    "cpu_percent": ("system", "CPU", "%", False),
    "memory_percent": ("system", "Memory", "%", False),
    "disk_percent": ("system", "Busiest disk", "%", False),
    "open_findings": ("security", "Open findings", "", False),
    "high_findings": ("security", "High findings", "", False),
    "untrusted_devices": ("security", "Untrusted devices", "", False),
    "qa_score": ("qa", "Latest QA score", "", False),
    "qa_delta": ("qa", "QA score change", "", False),
    "portfolio_equity": ("trading", "Portfolio equity", "$", False),
    "day_pnl_pct": ("trading", "Day P/L", "%", False),
    "new_lan_device": ("security", "New LAN device", "", True),
    "stop_loss_hit": ("trading", "Stop-loss hit", "", True),
}

OPERATORS = {
    ">": lambda left, right: left > right,
    ">=": lambda left, right: left >= right,
    "<": lambda left, right: left < right,
    "<=": lambda left, right: left <= right,
}

BUILTIN_RULES = (
    {
        "builtin_key": "high-cpu",
        "name": "High CPU for 5 minutes",
        "metric": "cpu_percent",
        "operator": ">",
        "threshold": 90.0,
        "duration_seconds": 300,
        "action": "notify",
        "cooldown_seconds": 1800,
    },
    {
        "builtin_key": "new-lan-device",
        "name": "New LAN device",
        "metric": "new_lan_device",
        "operator": "event",
        "threshold": 0.0,
        "duration_seconds": 0,
        "action": "notify",
        "cooldown_seconds": 0,
    },
    {
        "builtin_key": "stop-loss-hit",
        "name": "Stop-loss hit",
        "metric": "stop_loss_hit",
        "operator": "event",
        "threshold": 0.0,
        "duration_seconds": 0,
        "action": "notify",
        "cooldown_seconds": 0,
    },
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS alert_rules (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    metric           TEXT NOT NULL,
    operator         TEXT NOT NULL,
    threshold        REAL NOT NULL DEFAULT 0,
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    action           TEXT NOT NULL DEFAULT 'notify'
                     CHECK (action IN ('notify', 'automation')),
    automation_id    TEXT,
    enabled          INTEGER NOT NULL DEFAULT 1,
    cooldown_seconds INTEGER NOT NULL DEFAULT 1800,
    builtin_key      TEXT UNIQUE,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS alert_state (
    rule_id           INTEGER PRIMARY KEY REFERENCES alert_rules(id) ON DELETE CASCADE,
    condition_since   TEXT,
    last_triggered_at TEXT
);

CREATE TABLE IF NOT EXISTS alert_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id    INTEGER,
    rule_name  TEXT NOT NULL,
    module     TEXT NOT NULL,
    metric     TEXT NOT NULL,
    value      REAL,
    message    TEXT NOT NULL,
    action     TEXT NOT NULL,
    delivered  INTEGER NOT NULL DEFAULT 0,
    detail     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_alert_events_time
    ON alert_events (id DESC);
"""

_runner = None


def set_automation_runner(runner) -> None:
    """Register an async callable(automation_id) used for automation actions."""
    global _runner
    _runner = runner


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None

    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None

    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)


def _validate(
    name: str,
    metric: str,
    operator: str,
    threshold: float,
    duration_seconds: int,
    cooldown_seconds: int,
    action: str,
    automation_id: str | None,
) -> None:
    if not (name or "").strip():
        raise ValueError("Give the rule a name.")

    if metric not in METRIC_INFO:
        raise ValueError("Choose a known metric or event.")

    is_event = METRIC_INFO[metric][3]

    if is_event:
        operator = "event"
    elif operator not in OPERATORS:
        raise ValueError("Operator must be >, >=, <, or <=.")

    try:
        threshold = float(threshold)
        duration_seconds = int(duration_seconds)
        cooldown_seconds = int(cooldown_seconds)
    except (TypeError, ValueError) as exc:
        raise ValueError("Thresholds and durations must be numbers.") from exc

    if duration_seconds < 0 or duration_seconds > 86400:
        raise ValueError("Duration must be between 0 and 86400 seconds.")

    if cooldown_seconds < 0 or cooldown_seconds > 604800:
        raise ValueError("Cooldown must be between 0 and 604800 seconds.")

    if action not in ("notify", "automation"):
        raise ValueError("Action must be 'notify' or 'automation'.")

    if action == "automation":
        from . import automations

        job = automations.get_automation(automation_id or "")

        if job is None:
            raise ValueError("Choose an automation job for this rule.")
        if not job["authorized"]:
            raise ValueError("That automation is not authorized yet.")


def create_rule(
    name: str,
    metric: str,
    operator: str = ">",
    threshold: float = 0,
    duration_seconds: int = 0,
    action: str = "notify",
    automation_id: str | None = None,
    enabled: bool = True,
    cooldown_seconds: int = 1800,
    builtin_key: str | None = None,
) -> dict:
    _validate(
        name, metric, operator, threshold, duration_seconds,
        cooldown_seconds, action, automation_id,
    )
    operator = "event" if METRIC_INFO[metric][3] else operator
    now = _iso(_now())

    with connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO alert_rules (
                name, metric, operator, threshold, duration_seconds, action,
                automation_id, enabled, cooldown_seconds, builtin_key,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name.strip(), metric, operator, float(threshold),
                int(duration_seconds), action, automation_id or None,
                int(bool(enabled)), int(cooldown_seconds), builtin_key,
                now, now,
            ),
        )
        rule_id = cursor.lastrowid

    return get_rule(rule_id)


def get_rule(rule_id: int) -> dict | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT * FROM alert_rules WHERE id = ?", (rule_id,)
        ).fetchone()

    return _as_rule(row) if row else None


def _as_rule(row) -> dict:
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    module, label, unit, is_event = METRIC_INFO.get(
        item["metric"], ("system", item["metric"], "", False)
    )
    item["module"] = module
    item["label"] = label
    item["unit"] = unit
    item["event"] = is_event
    return item


def list_rules() -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM alert_rules ORDER BY id"
        ).fetchall()

    return [_as_rule(row) for row in rows]


def update_rule(rule_id: int, changes: dict) -> dict | None:
    current = get_rule(rule_id)

    if current is None:
        return None

    merged = {**current, **(changes or {})}
    _validate(
        merged["name"], merged["metric"], merged["operator"],
        merged["threshold"], merged["duration_seconds"],
        merged["cooldown_seconds"], merged["action"],
        merged.get("automation_id"),
    )

    if METRIC_INFO[merged["metric"]][3]:
        merged["operator"] = "event"

    with connection() as conn:
        conn.execute(
            """
            UPDATE alert_rules
               SET name = ?, metric = ?, operator = ?, threshold = ?,
                   duration_seconds = ?, action = ?, automation_id = ?,
                   enabled = ?, cooldown_seconds = ?, updated_at = ?
             WHERE id = ?
            """,
            (
                merged["name"].strip(), merged["metric"], merged["operator"],
                float(merged["threshold"]), int(merged["duration_seconds"]),
                merged["action"],
                merged.get("automation_id") or None,
                int(bool(merged["enabled"])),
                int(merged["cooldown_seconds"]), _iso(_now()), rule_id,
            ),
        )

    return get_rule(rule_id)


def delete_rule(rule_id: int) -> bool:
    with connection() as conn:
        deleted = conn.execute(
            "DELETE FROM alert_rules WHERE id = ?", (rule_id,)
        ).rowcount > 0

    return deleted


def ensure_defaults() -> int:
    """Insert the safe starter rules once. Existing user rules are untouched."""
    created = 0

    with connection() as conn:
        existing = {
            row["builtin_key"]
            for row in conn.execute(
                "SELECT builtin_key FROM alert_rules WHERE builtin_key IS NOT NULL"
            )
        }

    for rule in BUILTIN_RULES:
        if rule["builtin_key"] in existing:
            continue

        create_rule(**rule)
        created += 1

    return created


def _value_label(rule: dict, value: float | None) -> str:
    _, label, unit, _ = METRIC_INFO.get(
        rule["metric"], ("system", rule["metric"], "", False)
    )

    if value is None:
        return label
    if unit == "$":
        return f"{label} ${float(value):,.2f}"

    return f"{label} {float(value):g}{unit}"


def evaluate(metrics: dict, now: datetime | None = None) -> list[dict]:
    """Evaluate threshold rules. Returns the rules that just fired."""
    now = now or _now()
    triggered = []

    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM alert_rules WHERE enabled = 1 AND operator != 'event'"
        ).fetchall()
        states = {
            row["rule_id"]: dict(row)
            for row in conn.execute("SELECT * FROM alert_state")
        }

        for row in rows:
            rule = _as_rule(row)
            value = metrics.get(rule["metric"])

            if value is None:
                continue

            try:
                value = float(value)
                condition = OPERATORS[rule["operator"]](
                    value, float(rule["threshold"])
                )
            except (KeyError, TypeError, ValueError):
                continue

            state = states.get(rule["id"], {})
            since = _parse(state.get("condition_since"))
            last = _parse(state.get("last_triggered_at"))

            if not condition:
                if since is not None:
                    conn.execute(
                        "UPDATE alert_state SET condition_since = NULL WHERE rule_id = ?",
                        (rule["id"],),
                    )
                continue

            if since is None:
                since = now
                conn.execute(
                    """
                    INSERT INTO alert_state (rule_id, condition_since)
                    VALUES (?, ?)
                    ON CONFLICT(rule_id) DO UPDATE SET condition_since = excluded.condition_since
                    """,
                    (rule["id"], _iso(now)),
                )

            if (now - since).total_seconds() < rule["duration_seconds"]:
                continue

            if last and (now - last).total_seconds() < rule["cooldown_seconds"]:
                continue

            message = (
                f"{rule['name']}: {_value_label(rule, value)} "
                f"(threshold {rule['operator']} {rule['threshold']:g}"
                f"{METRIC_INFO[rule['metric']][2]})"
            )
            conn.execute(
                "UPDATE alert_state SET last_triggered_at = ? WHERE rule_id = ?",
                (_iso(now), rule["id"]),
            )
            triggered.append({
                "rule": rule,
                "value": value,
                "message": message,
            })

    return triggered


def _event_rules(metric: str) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM alert_rules WHERE enabled = 1 AND metric = ?",
            (metric,),
        ).fetchall()
        states = {
            row["rule_id"]: dict(row)
            for row in conn.execute("SELECT * FROM alert_state")
        }

    rules = []
    now = _now()

    for row in rows:
        rule = _as_rule(row)

        if not METRIC_INFO.get(metric, ("", "", "", False))[3]:
            continue

        last = _parse(states.get(rule["id"], {}).get("last_triggered_at"))

        if last and (now - last).total_seconds() < rule["cooldown_seconds"]:
            continue

        rules.append(rule)

    return rules


async def _dispatch(rule: dict, message: str, value: float | None) -> bool:
    delivered = False
    detail = ""

    try:
        if rule["action"] == "automation" and rule.get("automation_id"):
            if _runner is None:
                detail = "Automation runner is not available."
            else:
                result = await _runner(rule["automation_id"])
                delivered = True
                detail = str(result)[:500]
        else:
            from . import notifications

            delivered = await asyncio.to_thread(
                notifications.notify,
                f"Alert: {rule['name']}",
                message,
                rule["module"],
                "warning",
            )
            detail = "notification delivered" if delivered else "notification suppressed or failed"
    except Exception as exc:
        logger.warning("Alert rule '%s' failed: %s", rule.get("name"), exc)
        detail = f"{type(exc).__name__}: {exc}"[:500]

    try:
        with connection() as conn:
            conn.execute(
                """
                INSERT INTO alert_events (
                    rule_id, rule_name, module, metric, value, message,
                    action, delivered, detail, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule["id"], rule["name"], rule["module"], rule["metric"],
                    value, message, rule["action"], int(delivered), detail,
                    _iso(_now()),
                ),
            )
            conn.execute(
                """
                DELETE FROM alert_events WHERE id NOT IN (
                    SELECT id FROM alert_events ORDER BY id DESC LIMIT 500
                )
                """
            )
    except Exception:
        logger.debug("Could not record alert event", exc_info=True)

    return delivered


async def dispatch_triggered(triggered: list[dict]) -> None:
    for item in triggered:
        await _dispatch(item["rule"], item["message"], item["value"])


async def fire_event(metric: str, message: str, value: float | None = None) -> int:
    """Fire a discrete event such as a new device or a stop-loss hit."""
    rules = await asyncio.to_thread(_event_rules, metric)

    if not rules:
        return 0

    now = _iso(_now())

    with connection() as conn:
        for rule in rules:
            conn.execute(
                """
                INSERT INTO alert_state (rule_id, condition_since, last_triggered_at)
                VALUES (?, ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET
                    condition_since = excluded.condition_since,
                    last_triggered_at = excluded.last_triggered_at
                """,
                (rule["id"], now, now),
            )

    for rule in rules:
        await _dispatch(rule, message, value)

    return len(rules)


def history(limit: int = 50) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM alert_events ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 500)),),
        ).fetchall()

    return [dict(row) | {"delivered": bool(row["delivered"])} for row in rows]
