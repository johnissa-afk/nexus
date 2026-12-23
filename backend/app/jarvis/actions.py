"""Allowlisted JARVIS action listing, preview, confirmation, and suggestions.

Nothing here executes work. `jarvis.execution` turns a validated preview into
a run, so the confirmation phrase and authorization checks live in one place
and can be tested without starting the API.
"""

import re
from urllib.parse import urlsplit

from .. import automations
from . import intent
from .registry import AUTOMATION_RISK, FIXED_ACTIONS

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
            "risk": AUTOMATION_RISK,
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
            "risk": AUTOMATION_RISK,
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
        "risk": info["risk"],
        "target": clean_target,
    }


def confirmed(preview_action: dict, confirm: str | None) -> bool:
    phrase = " ".join(str(confirm or "").split()).upper()
    return bool(phrase) and phrase == preview_action["confirm"]


def suggestions(message: str) -> list[dict]:
    return intent.suggestions(message)
