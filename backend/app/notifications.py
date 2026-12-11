"""Best-effort Windows desktop notifications for NEXUS background events.

Uses the built-in Windows toast API through PowerShell, so there is no extra
Python dependency. Notifications are advisory only: every failure is swallowed
and logged, and the underlying action has already completed or been recorded in
SQLite.

Settings and history live in SQLite so the UI can toggle modules, set quiet
hours, and show what was sent or suppressed. The toast path never raises.
"""

import logging
import os
import platform
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime

import httpx

from .db import connection

logger = logging.getLogger("nexus.notifications")

ENABLED = os.getenv("NOTIFICATIONS_ENABLED", "true").strip().lower() not in {
    "0", "false", "no", "off"
}
TRADING_ENABLED = os.getenv("TRADING_NOTIFICATIONS", "true").strip().lower() not in {
    "0", "false", "no", "off"
}
APP_ID = os.getenv("NEXUS_TOAST_APP_ID", "NEXUS").strip() or "NEXUS"
DUPLICATE_WINDOW_SECONDS = 20.0
HISTORY_LIMIT = 200

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
TELEGRAM_ENABLED = bool(TELEGRAM_TOKEN and TELEGRAM_CHAT_ID) and os.getenv(
    "TELEGRAM_NOTIFICATIONS", "true"
).strip().lower() not in {"0", "false", "no", "off"}
TELEGRAM_TIMEOUT_SECONDS = max(3, int(os.getenv("TELEGRAM_TIMEOUT_SECONDS", "10")))

MODULES = ("automation", "security", "qa", "trading", "system")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS notification_settings (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    master        INTEGER NOT NULL DEFAULT 1,
    automation    INTEGER NOT NULL DEFAULT 1,
    security      INTEGER NOT NULL DEFAULT 1,
    qa            INTEGER NOT NULL DEFAULT 1,
    trading       INTEGER NOT NULL DEFAULT 1,
    system        INTEGER NOT NULL DEFAULT 1,
    quiet_enabled INTEGER NOT NULL DEFAULT 0,
    quiet_start   TEXT NOT NULL DEFAULT '22:00',
    quiet_end     TEXT NOT NULL DEFAULT '07:00',
    telegram_enabled INTEGER NOT NULL DEFAULT 0,
    telegram_token   TEXT NOT NULL DEFAULT '',
    telegram_chat_id TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS notification_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    body       TEXT NOT NULL,
    module     TEXT NOT NULL DEFAULT 'system',
    level      TEXT NOT NULL DEFAULT 'info',
    delivered  INTEGER NOT NULL DEFAULT 0,
    channels   TEXT NOT NULL DEFAULT '',
    reason     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""

SHELL_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
$template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$texts = $template.GetElementsByTagName('text')
$null = $texts.Item(0).AppendChild($template.CreateTextNode($env:NEXUS_TOAST_TITLE))
$null = $texts.Item(1).AppendChild($template.CreateTextNode($env:NEXUS_TOAST_BODY))
$toast = [Windows.UI.Notifications.ToastNotification]::new($template)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:NEXUS_TOAST_APPID).Show($toast)
"""

_lock = threading.Lock()
_recent: dict[tuple[str, str], float] = {}


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(notification_settings)")
        }

        if "telegram_enabled" not in columns:
            conn.execute(
                "ALTER TABLE notification_settings "
                "ADD COLUMN telegram_enabled INTEGER NOT NULL DEFAULT 0"
            )

        for name in ("telegram_token", "telegram_chat_id"):
            if name not in columns:
                conn.execute(
                    f"ALTER TABLE notification_settings "
                    f"ADD COLUMN {name} TEXT NOT NULL DEFAULT ''"
                )

        log_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(notification_log)")
        }

        if "channels" not in log_columns:
            conn.execute(
                "ALTER TABLE notification_log "
                "ADD COLUMN channels TEXT NOT NULL DEFAULT ''"
            )


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _powershell() -> str | None:
    if platform.system() != "Windows":
        return None

    found = shutil.which("powershell")

    if found:
        return found

    fallback = os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"),
        "System32",
        "WindowsPowerShell",
        "v1.0",
        "powershell.exe",
    )

    return fallback if os.path.exists(fallback) else None


def _default_settings() -> dict:
    return {
        "master": ENABLED,
        "automation": True,
        "security": True,
        "qa": True,
        "trading": TRADING_ENABLED,
        "system": True,
        "quiet_enabled": False,
        "quiet_start": "22:00",
        "quiet_end": "07:00",
        "telegram_enabled": TELEGRAM_ENABLED,
        "telegram_token": TELEGRAM_TOKEN,
        "telegram_chat_id": TELEGRAM_CHAT_ID,
    }


def settings() -> dict:
    merged = _default_settings()

    try:
        with connection() as conn:
            row = conn.execute(
                "SELECT * FROM notification_settings WHERE id = 1"
            ).fetchone()
    except Exception:
        row = None

    if row:
        for key in merged:
            if key in row.keys():
                value = row[key]
                merged[key] = bool(value) if isinstance(merged[key], bool) else value

    # Environment values are the fallback when the database has none stored.
    merged["telegram_token"] = (merged.get("telegram_token") or TELEGRAM_TOKEN).strip()
    merged["telegram_chat_id"] = (
        merged.get("telegram_chat_id") or TELEGRAM_CHAT_ID
    ).strip()

    merged["available"] = _powershell() is not None
    merged["telegram_ready"] = bool(
        merged["telegram_token"] and merged["telegram_chat_id"]
    )
    merged["env_enabled"] = ENABLED
    return merged


def update_settings(patch: dict) -> dict:
    current = settings()

    for key, value in (patch or {}).items():
        if key not in current or key in ("available", "env_enabled", "telegram_ready"):
            continue

        if value is None:
            continue

        if key in ("quiet_start", "quiet_end"):
            if not (isinstance(value, str) and TIME_RE.match(value)):
                raise ValueError("Quiet hours must look like 22:00.")
            current[key] = value
        elif key in ("telegram_token", "telegram_chat_id"):
            current[key] = str(value).strip()
        else:
            current[key] = bool(value)

    with connection() as conn:
        conn.execute(
            """
            INSERT INTO notification_settings
                (id, master, automation, security, qa, trading, system,
                 quiet_enabled, quiet_start, quiet_end,
                 telegram_enabled, telegram_token, telegram_chat_id)
            VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                master = excluded.master,
                automation = excluded.automation,
                security = excluded.security,
                qa = excluded.qa,
                trading = excluded.trading,
                system = excluded.system,
                quiet_enabled = excluded.quiet_enabled,
                quiet_start = excluded.quiet_start,
                quiet_end = excluded.quiet_end,
                telegram_enabled = excluded.telegram_enabled,
                telegram_token = excluded.telegram_token,
                telegram_chat_id = excluded.telegram_chat_id
            """,
            (
                int(current["master"]),
                int(current["automation"]),
                int(current["security"]),
                int(current["qa"]),
                int(current["trading"]),
                int(current["system"]),
                int(current["quiet_enabled"]),
                current["quiet_start"],
                current["quiet_end"],
                int(current["telegram_enabled"]),
                current["telegram_token"],
                current["telegram_chat_id"],
            ),
        )

    return settings()


def _minutes(value: str) -> int:
    hour, minute = value.split(":")
    return int(hour) * 60 + int(minute)


def in_quiet_hours(config: dict, now: datetime | None = None) -> bool:
    if not config.get("quiet_enabled"):
        return False

    now = now or datetime.now()
    current = now.hour * 60 + now.minute
    start = _minutes(config["quiet_start"])
    end = _minutes(config["quiet_end"])

    if start == end:
        return False

    if start < end:
        return start <= current < end

    return current >= start or current < end


def _log(title: str, body: str, module: str, delivered: bool,
         reason: str, level: str = "info", channels: str = "") -> None:
    try:
        with connection() as conn:
            conn.execute(
                """
                INSERT INTO notification_log
                    (title, body, module, level, delivered, channels, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title, body, module, level,
                    1 if delivered else 0, channels, reason, _now(),
                ),
            )
            conn.execute(
                """
                DELETE FROM notification_log WHERE id NOT IN (
                    SELECT id FROM notification_log ORDER BY id DESC LIMIT ?
                )
                """,
                (HISTORY_LIMIT,),
            )
    except Exception:
        logger.debug("Could not record notification history", exc_info=True)


def history(limit: int = 50) -> list[dict]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT * FROM notification_log ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, HISTORY_LIMIT)),),
        ).fetchall()

    return [dict(row) | {"delivered": bool(row["delivered"])} for row in rows]


def clear_history() -> int:
    with connection() as conn:
        cursor = conn.execute("DELETE FROM notification_log")
        return cursor.rowcount


def _is_duplicate(title: str, body: str) -> bool:
    key = (title, body)
    now = time.monotonic()

    with _lock:
        last = _recent.get(key)

        # A missing entry means "never seen", not "seen at monotonic zero".
        # time.monotonic() starts near zero on a freshly booted machine, so a
        # numeric default of 0.0 made the first toast after boot look recent
        # and silently dropped it.
        if last is not None and now - last < DUPLICATE_WINDOW_SECONDS:
            return True

        _recent[key] = now

        if len(_recent) > 100:
            cutoff = now - DUPLICATE_WINDOW_SECONDS * 3

            for old_key, seen in list(_recent.items()):
                if seen < cutoff:
                    _recent.pop(old_key, None)

    return False


def _send_telegram(token: str, chat_id: str, title: str, message: str) -> bool:
    """Best-effort Telegram message via the Bot API. Never raises."""
    if not token or not chat_id:
        return False

    try:
        response = httpx.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={
                "chat_id": chat_id,
                "text": f"{title}\n{message}",
                "disable_web_page_preview": True,
            },
            timeout=TELEGRAM_TIMEOUT_SECONDS,
        )
        payload = response.json() if response.content else {}
    except Exception as exc:  # network, DNS, TLS, timeout, bad JSON
        logger.warning("Telegram notification failed: %s", exc)
        return False

    if response.status_code == 200 and (payload or {}).get("ok"):
        return True

    logger.warning(
        "Telegram notification failed: HTTP %s %s",
        response.status_code,
        (payload or {}).get("description", ""),
    )
    return False


def notify(title: str, message: str, module: str = "system",
           level: str = "info", force: bool = False,
           channel: str | None = None) -> bool:
    """Deliver an advisory notification to the enabled channels.

    Channels are the Windows desktop toast and Telegram. Returns True when at
    least one channel accepted the message. `force` is used by the test button:
    it bypasses module switches, quiet hours, and duplicate suppression.
    `channel` limits delivery to one channel for testing ("desktop" or
    "telegram"); None means all enabled channels.
    """
    title = " ".join(str(title).split())[:60] or "NEXUS"
    message = " ".join(str(message).split())[:220] or "Notification"
    module = module if module in MODULES else "system"

    if not force and _is_duplicate(title, message):
        return False

    config = settings()

    if not force:
        if not config.get("master") or not config.get(module, True):
            _log(title, message, module, False, "disabled", level)
            return False

        if in_quiet_hours(config):
            _log(title, message, module, False, "quiet_hours", level)
            return False

    desktop_ok = False
    telegram_ok = False
    attempted = False

    if channel in (None, "desktop"):
        powershell = _powershell()

        if powershell is not None:
            attempted = True
            env = {
                **os.environ,
                "NEXUS_TOAST_TITLE": title,
                "NEXUS_TOAST_BODY": message,
                "NEXUS_TOAST_APPID": APP_ID,
            }

            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

            try:
                completed = subprocess.run(
                    [
                        powershell,
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        SHELL_SCRIPT,
                    ],
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    creationflags=creation_flags,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                logger.warning("Desktop notification failed: %s", exc)
            else:
                if completed.returncode == 0:
                    desktop_ok = True
                else:
                    detail = (completed.stderr or "").strip().splitlines()
                    logger.warning(
                        "Desktop notification failed: %s",
                        detail[-1] if detail else f"exit {completed.returncode}",
                    )

    if channel in (None, "telegram") and config.get("telegram_enabled"):
        token = config.get("telegram_token") or ""
        chat_id = config.get("telegram_chat_id") or ""

        if token and chat_id:
            attempted = True
            telegram_ok = _send_telegram(token, chat_id, title, message)

    delivered_channels = [
        name
        for name, ok in (("desktop", desktop_ok), ("telegram", telegram_ok))
        if ok
    ]

    if delivered_channels:
        _log(
            title,
            message,
            module,
            True,
            "delivered",
            level,
            "+".join(delivered_channels),
        )
        return True

    _log(
        title,
        message,
        module,
        False,
        "failed" if attempted else "unavailable",
        level,
    )
    return False
