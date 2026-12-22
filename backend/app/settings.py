"""Portable platform settings: notifications, thresholds, alert rules, automations.

Exports are plain JSON. Telegram credentials are omitted unless explicitly
requested. Imports merge instead of replacing: matching alert rules are updated,
missing ones are created, and automations are only ever added as unauthorized
drafts so a file can never arm a job on its own.
"""

from __future__ import annotations

from datetime import datetime, timezone

from . import alerts, automations, monitor, notifications

FORMAT = "nexus-settings"
VERSION = 1
MAX_ITEMS = 200

NOTIFICATION_FIELDS = (
    "master",
    "automation",
    "security",
    "qa",
    "trading",
    "system",
    "quiet_enabled",
    "quiet_start",
    "quiet_end",
    "telegram_enabled",
)
NOTIFICATION_BOOLS = {
    "master",
    "automation",
    "security",
    "qa",
    "trading",
    "system",
    "quiet_enabled",
    "telegram_enabled",
}
SECRET_FIELDS = ("telegram_token", "telegram_chat_id")


def _text(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _clean(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _automation_payload(item: dict, names: dict[str, str]) -> dict:
    return {
        "id": item["id"],
        "name": item["name"],
        "action": item["action"],
        "prompt": item.get("prompt") or "",
        "target": item.get("target") or "",
        "provider": item.get("provider") or "ollama",
        "interval_minutes": item.get("interval_minutes") or 60,
        "schedule_type": item.get("schedule_type") or "interval",
        "time_of_day": item.get("time_of_day"),
        "days_of_week": item.get("days_of_week") or "0,1,2,3,4,5,6",
        "run_at": item.get("run_at"),
        "cron_expression": item.get("cron_expression"),
        "then_automation_name": names.get(item.get("then_automation_id") or ""),
        "enabled": bool(item.get("enabled")),
        "authorized": bool(item.get("authorized")),
        "max_retries": int(item.get("max_retries") or 0),
        "notify_recovery": bool(item.get("notify_recovery", True)),
    }


def _rule_payload(item: dict, names: dict[str, str]) -> dict:
    return {
        "name": item["name"],
        "metric": item["metric"],
        "operator": item["operator"],
        "threshold": item.get("threshold", 0),
        "duration_seconds": item.get("duration_seconds", 0),
        "cooldown_seconds": item.get("cooldown_seconds", 1800),
        "action": item.get("action") or "notify",
        "automation_id": item.get("automation_id"),
        "automation_name": names.get(item.get("automation_id") or ""),
        "enabled": bool(item.get("enabled")),
        "builtin_key": item.get("builtin_key"),
    }


def export_settings(include_secrets: bool = False) -> dict:
    config = notifications.settings()
    exported_notifications = {name: config.get(name) for name in NOTIFICATION_FIELDS}

    if include_secrets:
        exported_notifications.update(
            {name: config.get(name) or "" for name in SECRET_FIELDS}
        )

    jobs = automations.list_automations()
    names = {job["id"]: job["name"] for job in jobs}

    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": _now(),
        "includes_secrets": bool(include_secrets),
        "notifications": exported_notifications,
        "monitor_thresholds": monitor.get_thresholds(),
        "alert_rules": [_rule_payload(rule, names) for rule in alerts.list_rules()],
        "automations": [_automation_payload(job, names) for job in jobs],
    }


def _import_automations(items, warnings: list[str]) -> tuple[int, dict[str, str]]:
    if len(items) > MAX_ITEMS:
        warnings.append(f"Only the first {MAX_ITEMS} automations were considered.")

    existing = {
        job["name"].strip().lower(): job
        for job in automations.list_automations()
    }
    created: list[tuple[dict, dict]] = []
    id_map: dict[str, str] = {}

    for raw in items[:MAX_ITEMS]:
        if not isinstance(raw, dict):
            warnings.append("Skipped an automation entry that was not an object.")
            continue

        name = _text(raw.get("name"), 80)

        if not name:
            warnings.append("Skipped an automation with no name.")
            continue

        if name.lower() in existing:
            warnings.append(
                f"Automation '{name}' already exists here; left the existing job untouched."
            )
            continue

        try:
            job = automations.create_automation(
                name=name,
                action=str(raw.get("action") or ""),
                prompt=_clean(raw.get("prompt"), 4000),
                provider=str(raw.get("provider") or "ollama"),
                interval_minutes=int(raw.get("interval_minutes") or 60),
                authorized=False,
                enabled=False,
                schedule_type=str(raw.get("schedule_type") or "interval"),
                time_of_day=raw.get("time_of_day"),
                days_of_week=raw.get("days_of_week"),
                run_at=raw.get("run_at"),
                cron_expression=raw.get("cron_expression"),
                target=_text(raw.get("target"), 500),
                max_retries=int(raw.get("max_retries") or 0),
                notify_recovery=(
                    True
                    if raw.get("notify_recovery") is None
                    else bool(raw.get("notify_recovery"))
                ),
            )
        except (TypeError, ValueError) as exc:
            warnings.append(f"Skipped automation '{name}': {exc}")
            continue

        created.append((raw, job))
        existing[name.lower()] = job

        if raw.get("id"):
            id_map[str(raw["id"])] = job["id"]

    for raw, job in created:
        then_name = _text(raw.get("then_automation_name"), 80)

        if not then_name:
            continue

        target = existing.get(then_name.lower())

        if target is None:
            warnings.append(
                f"Automation '{job['name']}' had a chain to '{then_name}', which is not here; chain cleared."
            )
            continue

        try:
            automations.update_automation(
                job["id"], {"then_automation_id": target["id"]}
            )
        except ValueError as exc:
            warnings.append(f"Could not restore a chain for '{job['name']}': {exc}")

    return len(created), id_map


def _resolve_automation(
    raw: dict, id_map: dict[str, str], warnings: list[str]
) -> dict | None:
    job_id = id_map.get(str(raw.get("automation_id") or ""))
    job = automations.get_automation(job_id) if job_id else None

    if job is None:
        target_name = _text(raw.get("automation_name"), 80)

        if target_name:
            matches = [
                item
                for item in automations.list_automations()
                if item["name"].strip().lower() == target_name.lower()
            ]
            job = matches[0] if len(matches) == 1 else None

    return job


def _import_rules(
    items, id_map: dict[str, str], warnings: list[str]
) -> tuple[int, int]:
    if len(items) > MAX_ITEMS:
        warnings.append(f"Only the first {MAX_ITEMS} alert rules were considered.")

    existing_rules = alerts.list_rules()
    by_builtin = {
        rule["builtin_key"]: rule
        for rule in existing_rules
        if rule.get("builtin_key")
    }
    by_name = {rule["name"].strip().lower(): rule for rule in existing_rules}
    created = updated = 0

    for raw in items[:MAX_ITEMS]:
        if not isinstance(raw, dict):
            warnings.append("Skipped an alert rule entry that was not an object.")
            continue

        name = _text(raw.get("name"), 80)

        if not name:
            warnings.append("Skipped an alert rule with no name.")
            continue

        action = raw.get("action") if raw.get("action") in ("notify", "automation") else "notify"
        automation_id = None

        if action == "automation":
            job = _resolve_automation(raw, id_map, warnings)

            if job is None:
                action = "notify"
                warnings.append(
                    f"Rule '{name}' pointed at an automation that is not here; it now only notifies."
                )
            elif not job["authorized"]:
                action = "notify"
                warnings.append(
                    f"Rule '{name}' pointed at the imported draft '{job['name']}', which is not authorized; it now only notifies."
                )
            else:
                automation_id = job["id"]

        builtin_key = _text(raw.get("builtin_key"), 60) or None
        existing = by_builtin.get(builtin_key) if builtin_key else None
        existing = existing or by_name.get(name.lower())
        changes = {
            "name": name,
            "metric": str(raw.get("metric") or ""),
            "operator": str(raw.get("operator") or ">"),
            "threshold": raw.get("threshold", 0),
            "duration_seconds": raw.get("duration_seconds", 0),
            "cooldown_seconds": raw.get("cooldown_seconds", 1800),
            "action": action,
            "automation_id": automation_id,
            "enabled": bool(raw.get("enabled", True)),
        }

        try:
            if existing:
                alerts.update_rule(existing["id"], changes)
                by_name[name.lower()] = alerts.get_rule(existing["id"]) or existing
                updated += 1
            else:
                rule = alerts.create_rule(
                    **changes,
                    builtin_key=None if builtin_key in by_builtin else builtin_key,
                )
                by_name[name.lower()] = rule

                if rule.get("builtin_key"):
                    by_builtin[rule["builtin_key"]] = rule

                created += 1
        except (TypeError, ValueError) as exc:
            warnings.append(f"Skipped rule '{name}': {exc}")

    return created, updated


def _import_notifications(
    section, include_secrets: bool, warnings: list[str]
) -> int:
    if not isinstance(section, dict):
        warnings.append("Notification settings were not an object; skipped.")
        return 0

    patch = {
        name: section[name]
        for name in NOTIFICATION_FIELDS
        if name in section and section[name] is not None
    }

    for name in NOTIFICATION_BOOLS & set(patch):
        patch[name] = bool(patch[name])

    if include_secrets:
        for name in SECRET_FIELDS:
            if name in section:
                patch[name] = _text(section[name], 200)
    elif any(name in section for name in SECRET_FIELDS):
        warnings.append(
            "Telegram credentials in the file were ignored. Re-import with secrets enabled to apply them."
        )

    if not patch:
        return 0

    try:
        notifications.update_settings(patch)
    except (TypeError, ValueError) as exc:
        warnings.append(f"Notification settings were not applied: {exc}")
        return 0

    return len(patch)


def import_settings(payload, include_secrets: bool = False) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("Choose a NEXUS settings JSON file.")

    if payload.get("format") != FORMAT:
        raise ValueError("That file is not a NEXUS settings export.")

    version = payload.get("version")

    if not isinstance(version, int) or version < 1:
        raise ValueError("The settings file has no valid version.")

    if version > VERSION:
        raise ValueError(
            "That settings file was made by a newer NEXUS version and cannot be imported here."
        )

    warnings: list[str] = []
    automations_section = payload.get("automations") or []
    rules_section = payload.get("alert_rules") or []

    if not isinstance(automations_section, list):
        warnings.append("Automations were not a list; skipped.")
        automations_section = []

    if not isinstance(rules_section, list):
        warnings.append("Alert rules were not a list; skipped.")
        rules_section = []

    automations_created, id_map = _import_automations(automations_section, warnings)
    rules_created, rules_updated = _import_rules(rules_section, id_map, warnings)
    notifications_applied = _import_notifications(
        payload.get("notifications"), include_secrets, warnings
    )
    thresholds_applied = False
    thresholds_section = payload.get("monitor_thresholds")

    if isinstance(thresholds_section, dict) and thresholds_section:
        try:
            monitor.set_thresholds(thresholds_section)
            thresholds_applied = True
        except (TypeError, ValueError) as exc:
            warnings.append(f"Monitor thresholds were not applied: {exc}")
    elif thresholds_section:
        warnings.append("Monitor thresholds were not an object; skipped.")

    return {
        "ok": True,
        "version": VERSION,
        "secrets_imported": bool(include_secrets),
        "automations_created": automations_created,
        "rules_created": rules_created,
        "rules_updated": rules_updated,
        "notifications_updated": notifications_applied,
        "thresholds_updated": thresholds_applied,
        "warnings": warnings[:50],
    }
