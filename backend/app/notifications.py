"""Best-effort Windows desktop notifications for NEXUS background events.

Uses the built-in Windows toast API through PowerShell, so there is no extra
Python dependency. Notifications are advisory only: every failure is swallowed
and logged, and the underlying action has already completed or been recorded in
SQLite. Set NOTIFICATIONS_ENABLED=false to turn them off.
"""

import logging
import os
import platform
import shutil
import subprocess
import threading
import time

logger = logging.getLogger("nexus.notifications")

ENABLED = os.getenv("NOTIFICATIONS_ENABLED", "true").strip().lower() not in {
    "0", "false", "no", "off"
}
APP_ID = os.getenv("NEXUS_TOAST_APP_ID", "NEXUS").strip() or "NEXUS"
DUPLICATE_WINDOW_SECONDS = 20.0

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


def _is_duplicate(title: str, body: str) -> bool:
    key = (title, body)
    now = time.monotonic()

    with _lock:
        last = _recent.get(key, 0.0)

        if now - last < DUPLICATE_WINDOW_SECONDS:
            return True

        _recent[key] = now

        if len(_recent) > 100:
            cutoff = now - DUPLICATE_WINDOW_SECONDS * 3

            for old_key, seen in list(_recent.items()):
                if seen < cutoff:
                    _recent.pop(old_key, None)

    return False


def notify(title: str, message: str) -> bool:
    """Show a Windows toast. Returns True only when the shell command succeeded."""
    if not ENABLED:
        return False

    title = " ".join(str(title).split())[:60] or "NEXUS"
    message = " ".join(str(message).split())[:220] or "Notification"

    if _is_duplicate(title, message):
        return False

    powershell = _powershell()

    if powershell is None:
        logger.debug("Desktop notifications need Windows PowerShell; skipped.")
        return False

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
        return False

    if completed.returncode != 0:
        detail = (completed.stderr or "").strip().splitlines()
        logger.warning(
            "Desktop notification failed: %s",
            detail[-1] if detail else f"exit {completed.returncode}",
        )
        return False

    return True
