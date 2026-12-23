"""Conservative intent detection: turn explicit chat wording into suggestions.

Suggestions are never executed on their own; the UI shows them and the user
still has to choose one and type its confirmation phrase.
"""

import re
from urllib.parse import urlsplit

from .. import automations
from .registry import FIXED_ACTIONS

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def _clean_target(target: str | None) -> str:
    target = (target or "").strip()

    if not target:
        return ""

    parts = urlsplit(target if "://" in target else f"https://{target}")

    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Enter a valid http:// or https:// address.")

    return target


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
            spec = FIXED_ACTIONS.get(item["action"])
            if spec:
                item.setdefault("risk", spec["risk"])
            elif item["action"] == "automation":
                item.setdefault("risk", "automation")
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
