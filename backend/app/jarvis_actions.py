"""Allowlisted actions JARVIS may trigger after explicit confirmation.

Nothing here executes work. `main` turns a validated preview into a run, so the
confirmation phrase and authorization checks live in one place and can be
tested without starting the API.
"""

import re
from urllib.parse import urlsplit

from . import automations

FIXED_ACTIONS = {
    "security_scan": {
        "title": "Run a security scan",
        "description": "Read-only ports, devices, posture, and startup check.",
        "confirm": "SCAN",
        "module": "security",
    },
    "qa_scan": {
        "title": "Run an authorized QA scan",
        "description": "Passive GET/HEAD scan of a site you own or may test.",
        "confirm": "SCAN",
        "module": "qa",
        "needs_target": True,
    },
    "backup": {
        "title": "Save a local database backup",
        "description": "Write a consistent snapshot to the local backup folder.",
        "confirm": "BACKUP",
        "module": "system",
    },
    "backup_verify": {
        "title": "Verify the newest backup",
        "description": "Integrity-check and test-restore the latest snapshot.",
        "confirm": "VERIFY",
        "module": "system",
    },
    "monitor_report": {
        "title": "Generate a system report",
        "description": "Read CPU, memory, disks, and top processes now.",
        "confirm": "REPORT",
        "module": "system",
    },
}

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def _clean_target(target: str | None) -> str:
    target = (target or "").strip()

    if not target:
        return ""

    parts = urlsplit(target if "://" in target else f"https://{target}")

    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter a valid http:// or https:// address.")

    return target


def list_actions() -> dict:
    jobs = [
        job for job in automations.list_automations()
        if job["authorized"]
    ]
    actions = []

    for job in jobs:
        actions.append({
            "action": "automation",
            "automation_id": job["id"],
            "title": job["name"],
            "description": f"Authorized automation · {job['action']}",
            "confirm": "RUN",
            "module": "automation",
            "needs_target": False,
        })

    for key, info in FIXED_ACTIONS.items():
        actions.append({"action": key, **info})

    return {"actions": actions, "count": len(actions)}


def preview(
    action: str | None,
    automation_id: str | None = None,
    target: str | None = None,
) -> dict:
    action = (action or "").strip()

    if action.startswith("automation:") and not automation_id:
        automation_id = action.split(":", 1)[1]
        action = "automation"

    if action == "automation":
        job = automations.get_automation(automation_id or "")

        if job is None:
            raise ValueError("Choose an automation job.")
        if not job["authorized"]:
            raise ValueError("That automation is not authorized yet.")

        return {
            "action": "automation",
            "automation_id": job["id"],
            "title": job["name"],
            "description": f"Run the authorized '{job['action']}' automation now.",
            "confirm": "RUN",
            "module": "automation",
            "target": (job.get("target") or "").strip(),
        }

    if action not in FIXED_ACTIONS:
        raise ValueError("Choose one of the allowlisted JARVIS actions.")

    info = FIXED_ACTIONS[action]
    clean_target = _clean_target(target) if info.get("needs_target") else ""

    if info.get("needs_target") and not clean_target:
        raise ValueError("A QA scan needs a target URL.")

    return {
        "action": action,
        "automation_id": None,
        "title": info["title"],
        "description": info["description"],
        "confirm": info["confirm"],
        "module": info["module"],
        "target": clean_target,
    }


def confirmed(preview_action: dict, confirm: str | None) -> bool:
    phrase = " ".join(str(confirm or "").split()).upper()
    return bool(phrase) and phrase == preview_action["confirm"]


def suggestions(message: str) -> list[dict]:
    """Conservative action suggestions from an explicit chat request."""
    text = (message or "").strip()

    if not text:
        return []

    lowered = text.lower()
    found = []

    def add(item):
        key = (item["action"], item.get("automation_id"))
        if key not in {(entry["action"], entry.get("automation_id")) for entry in found}:
            found.append(item)

    for job in automations.list_automations():
        name = (job.get("name") or "").strip().lower()

        if (
            job["authorized"]
            and name
            and name in lowered
            and re.search(r"\b(run|start|trigger|execute|launch)\b", lowered)
        ):
            add({
                "action": "automation",
                "automation_id": job["id"],
                "title": job["name"],
                "confirm": "RUN",
            })

    if re.search(r"\b(scan|check)\b", lowered) and re.search(
        r"\b(network|security|ports?|devices?|lan)\b", lowered
    ):
        add({"action": "security_scan", "title": "Run a security scan", "confirm": "SCAN"})

    url = URL_RE.search(text)

    if url and re.search(r"\b(scan|check|audit|test)\b", lowered):
        try:
            target = _clean_target(url.group(0))
        except ValueError:
            target = ""
        if target:
            add({
                "action": "qa_scan",
                "title": f"QA scan {urlsplit(target).hostname}",
                "target": target,
                "confirm": "SCAN",
            })

    if "backup" in lowered or "snapshot" in lowered:
        if "verify" in lowered or "check" in lowered:
            add({
                "action": "backup_verify",
                "title": "Verify the newest backup",
                "confirm": "VERIFY",
            })
        elif re.search(r"\b(run|create|save|make|take)\b", lowered):
            add({"action": "backup", "title": "Save a local backup", "confirm": "BACKUP"})

    if re.search(r"\b(system|monitor|health)\b", lowered) and re.search(
        r"\b(report|status|snapshot)\b", lowered
    ):
        add({"action": "monitor_report", "title": "Generate a system report", "confirm": "REPORT"})

    return found
