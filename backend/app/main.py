import asyncio
import ipaddress
import json
import logging
import os
import sqlite3
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Literal

import httpx
from dotenv import load_dotenv
from urllib.parse import urlsplit

# Load backend/.env before importing local modules, which bind configuration
# (database path, backup encryption, OUI, notifications) at import time.
load_dotenv()

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from openai import AsyncOpenAI
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import (
    alerts, auth, automations, db, jarvis_actions, marketdata, monitor,
    notifications, oui, providers, qa, security, settings, trading, trends,
)

logger = logging.getLogger("nexus")

APP_NAME = os.getenv("APP_NAME", "NEXUS")
APP_VERSION = "0.11.0"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", providers.DEFAULT_GEMINI_MODEL)
GEMINI_BASE_URL = os.getenv(
    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta"
).rstrip("/")
OLLAMA_BASE_URL = os.getenv(
    "OLLAMA_BASE_URL", "http://localhost:11434"
).rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")

HISTORY_LIMIT = int(os.getenv("JARVIS_HISTORY_LIMIT", "20"))
LIVE_CONTEXT_ENABLED = os.getenv(
    "JARVIS_LIVE_CONTEXT", "true"
).strip().lower() not in {"0", "false", "no", "off"}
LIVE_CONTEXT_TTL_SECONDS = float(
    os.getenv("JARVIS_CONTEXT_TTL_SECONDS", "60")
)

AUTOMATIONS_ENABLED = os.getenv(
    "AUTOMATIONS_ENABLED", "true"
).strip().lower() not in {"0", "false", "no", "off"}
AUTOMATION_TICK_SECONDS = float(
    os.getenv("AUTOMATION_TICK_SECONDS", "15")
)

ALERTS_ENABLED = os.getenv(
    "ALERTS_ENABLED", "true"
).strip().lower() not in {"0", "false", "no", "off"}
ALERT_TICK_SECONDS = float(os.getenv("ALERT_TICK_SECONDS", "30"))
TRENDS_ENABLED = os.getenv(
    "TRENDS_ENABLED", "true"
).strip().lower() not in {"0", "false", "no", "off"}
TREND_TICK_SECONDS = float(os.getenv("TREND_TICK_SECONDS", "300"))
AUTO_VERIFY_BACKUPS = os.getenv(
    "NEXUS_AUTO_VERIFY_BACKUPS", "true"
).strip().lower() not in {"0", "false", "no", "off"}

DEFAULT_SYSTEM_PROMPT = """\
You are JARVIS, the central AI assistant inside NEXUS, a local-first personal \
command center running on the user's Windows 11 machine.

Be concise, accurate, and practical. Prefer short answers with concrete steps. \
Explain technical terms when they matter, and ask a clarifying question instead \
of guessing when a request is ambiguous.

Current NEXUS status: six modules are active: JARVIS chat, Automation, \
Cybersecurity Center, AI QA Scanner, Trading Intelligence, and System Monitor. \
The System Monitor samples CPU, memory, disk, network throughput, and top \
processes from the local machine. Automation runs allowlisted jobs (AI prompts, \
system reports, security scans, QA scans, local backups, and trading digests) \
every N minutes, on chosen weekdays at a set time, or once at a specific date \
and time; every job must be explicitly authorized by the \
user, and only the user can create or enable one through the UI. Cybersecurity \
checks are read-only and QA scans are passive; both require the user's explicit \
authorization. Trading defaults to a simulator, with paper and live modes gated. \
You may trigger only the allowlisted JARVIS actions: run an already-authorized \
automation, run a read-only security scan, run an authorized passive QA scan, \
save a local backup, verify the newest backup, or generate a system report. \
Every action requires the user to type the exact confirmation phrase in the UI. \
You cannot place trades, read arbitrary files, run shell commands, or create or \
change automations. Never claim an action ran unless its result is included in \
this conversation.

The user is in control of this system. Warn clearly before suggesting anything \
destructive or irreversible, and never present a guess as a verified fact."""

SYSTEM_PROMPT = os.getenv(
    "JARVIS_SYSTEM_PROMPT", DEFAULT_SYSTEM_PROMPT
).strip()

_running_jobs: set[str] = set()
_job_tasks: set[asyncio.Task] = set()
_restore_lock = asyncio.Lock()


def _format_monitor_report(snapshot: dict) -> str:
    cpu = snapshot["cpu"]
    memory = snapshot["memory"]
    disks = ", ".join(
        f"{disk['device']} {disk['percent']:.0f}%"
        for disk in snapshot["disks"]
    ) or "none"
    alerts = "; ".join(
        f"{alert['title']} ({alert['detail']})"
        for alert in snapshot["health"]["alerts"]
    ) or "none"
    top = "; ".join(
        f"{proc['name']} {proc['cpu']:.0f}%"
        for proc in snapshot["processes"][:5]
    ) or "none"
    hours, remainder = divmod(snapshot["uptime"], 3600)
    minutes = remainder // 60

    return (
        f"System report — {snapshot['hostname']} ({snapshot['platform']})\n"
        f"Uptime: {hours}h {minutes}m\n"
        f"CPU: {cpu['percent']:.1f}% | "
        f"Memory: {memory['percent']:.1f}% "
        f"({memory['used'] / 1024 ** 3:.1f} of "
        f"{memory['total'] / 1024 ** 3:.1f} GB)\n"
        f"Disks: {disks}\n"
        f"Top processes: {top}\n"
        f"Alerts: {alerts}"
    )


def _format_trading_digest(data: dict) -> str:
    account = data.get("account") or {}
    positions = data.get("positions") or []
    kill = data.get("kill") or {}
    auto = data.get("auto") or {}
    mode = (data.get("mode") or "sim").upper()
    lines = [f"Trading digest - {mode} mode"]

    if data.get("error"):
        lines.append(f"Broker error: {data['error']}")

    if account:
        lines.append(
            f"Equity: ${float(account.get('equity') or 0):,.2f} | "
            f"Day P&L: ${float(account.get('day_pnl') or 0):,.2f}"
        )
    else:
        lines.append("Account: unavailable")

    lines.append(f"Open positions: {len(positions)}")

    for position in positions[:8]:
        lines.append(
            f"  {position.get('symbol', '?')} "
            f"{position.get('qty', 0)} @ "
            f"${float(position.get('avg_price') or 0):,.2f} "
            f"(P&L ${float(position.get('unrealized_pl') or 0):,.2f})"
        )

    lines.append(f"Kill switch: {'ENGAGED' if kill.get('engaged') else 'clear'}")
    lines.append(f"Auto-trader: {'ON' if auto.get('enabled') else 'off'}")
    return "\n".join(lines)


async def _provider_reply(
    provider: str, messages: list[dict]
) -> tuple[str, str]:
    if provider == "openai":
        if not OPENAI_API_KEY:
            raise RuntimeError("OpenAI API key is missing.")

        client = AsyncOpenAI(api_key=OPENAI_API_KEY)
        response = await client.responses.create(
            model=OPENAI_MODEL, input=messages
        )
        return response.output_text or "", OPENAI_MODEL

    if provider == "gemini":
        if not GEMINI_API_KEY:
            raise RuntimeError("Gemini API key is missing.")

        client = AsyncOpenAI(
            api_key=GEMINI_API_KEY,
            base_url=f"{GEMINI_BASE_URL}/openai/",
        )
        response = await client.chat.completions.create(
            model=GEMINI_MODEL,
            messages=messages,
        )
        return response.choices[0].message.content or "", GEMINI_MODEL

    async with httpx.AsyncClient(timeout=180.0) as client:
        response = await client.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json={
                "model": OLLAMA_MODEL,
                "messages": messages,
                "stream": False,
                # Keep factual dashboard answers stable; writing tasks still work.
                "options": {"temperature": 0.2},
            },
        )
        response.raise_for_status()
        payload = response.json()

    return payload.get("message", {}).get("content", ""), OLLAMA_MODEL


class ProviderFailure(Exception):
    def __init__(self, provider: str, info: dict):
        self.provider = provider
        self.info = info
        super().__init__(info.get("detail") or info.get("title") or "Provider failed.")


async def _reply_with_fallback(
    provider: str, messages: list[dict]
) -> tuple[str, str, str, str | None]:
    """Reply plus the provider actually used and an optional fallback notice.

    A cloud provider failure never leaves the user with a dead end while a
    local model is available. The original error is preserved if fallback
    also fails.
    """
    label = providers.LABELS.get(provider, provider)

    try:
        reply, model = await _provider_reply(provider, messages)
        return reply, model, provider, None
    except Exception as exc:
        info = providers.classify_error(exc)
        logger.warning("%s failed (%s): %s", label, info["kind"], info["detail"])

        if provider != "ollama" and providers.FALLBACK_ENABLED:
            try:
                reply, model = await _provider_reply("ollama", messages)

                if reply.strip():
                    return (
                        reply,
                        model,
                        "ollama",
                        f"{label} unavailable ({info['title']}). "
                        "Answered by Ollama instead.",
                    )
            except Exception:
                logger.exception("Ollama fallback failed")

        raise ProviderFailure(provider, info) from exc


async def _run_action(job: dict) -> str:
    if job["action"] == "monitor_report":
        snapshot = await asyncio.to_thread(monitor.snapshot)
        return _format_monitor_report(snapshot)

    if job["action"] == "chat":
        prompt = (job.get("prompt") or "").strip()

        if not prompt:
            raise ValueError("This automation has no prompt.")

        system_prompt, _ = await _system_prompt_with_context()
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
        reply, _model, used, notice = await _reply_with_fallback(
            job["provider"], messages
        )

        if notice:
            logger.info("Automation %s: %s", job.get("id"), notice)

        if not reply.strip():
            raise ValueError("The provider returned an empty response.")

        return reply

    if job["action"] == "security_scan":
        if security.scan_lock.locked():
            raise ValueError("A security scan is already running; skipped.")

        async with security.scan_lock:
            result = await security.run_quick_scan()

        return f"Security scan complete: {result['summary']}"

    if job["action"] == "qa_scan":
        target = (job.get("target") or "").strip()

        if not target:
            raise ValueError("This QA scan automation has no target URL.")

        started = await qa.start_scan(
            target, authorized=True, max_pages=10, check_external=True
        )
        return (
            f"QA scan started for {started['url']} "
            f"(scan {started['scan_id']}). Results appear in the QA Scanner "
            "module, and a notification is sent when it finishes."
        )

    if job["action"] == "backup":
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        destination = (
            db.BACKUP_DIR / f"nexus-{stamp}-{uuid.uuid4().hex[:6]}.db"
        )
        result = await asyncio.to_thread(db.backup_database, destination)
        await asyncio.to_thread(db.prune_backups)
        return (
            f"Backup saved: {result['name']} "
            f"({result['size'] / 1024:.1f} KB) in {db.BACKUP_DIR}"
        )

    if job["action"] == "backup_verify":
        result = await asyncio.to_thread(db.verify_latest_backup)
        counts = result.get("counts") or {}
        return (
            f"Backup verified: {result['name']} "
            f"({result['integrity']}, restore test {result['restore_test']}, "
            f"{counts.get('conversations', 0)} conversations, "
            f"{'encrypted' if result['encrypted'] else 'plain'})."
        )

    if job["action"] == "trading_digest":
        data = await trading.status()
        return _format_trading_digest(data)

    raise ValueError(f"Action '{job['action']}' is not permitted.")


async def _run_authorized_job(job: dict, trigger: str) -> dict | None:
    """Run a job once with the shared in-flight guard."""
    automation_id = job["id"]

    if automation_id in _running_jobs:
        raise HTTPException(409, "Automation is already running.")

    _running_jobs.add(automation_id)

    try:
        return await _execute_job(job, trigger)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    finally:
        _running_jobs.discard(automation_id)


async def _execute_job(job: dict, trigger: str, chain: tuple[str, ...] = ()) -> dict | None:
    run_id = await asyncio.to_thread(
        automations.start_run, job["id"], trigger
    )

    try:
        output = await _run_action(job)
    except Exception as exc:
        logger.warning(
            "Automation '%s' failed: %s", job.get("name"), exc
        )
        await asyncio.to_thread(
            automations.finish_run,
            run_id,
            "error",
            None,
            str(exc)[:2000],
        )
    else:
        await asyncio.to_thread(
            automations.finish_run,
            run_id,
            "success",
            output[:8000],
            None,
        )

    run = await asyncio.to_thread(automations.get_run, run_id)

    if run and run["status"] == "success":
        outcome = await asyncio.to_thread(
            automations.record_success, job["id"]
        )
        summary = " ".join((run.get("output") or "Completed.").split())[:160]

        if outcome["recovered"] and outcome["notify_recovery"]:
            attempt = int(run.get("attempt") or 1)
            message = (
                f"Succeeded on attempt {attempt}. {summary}"
                if attempt > 1 else summary
            )
            await asyncio.to_thread(
                notifications.notify,
                f"Automation recovered: {job['name']}",
                message,
                "automation",
            )
        elif trigger == "schedule":
            await asyncio.to_thread(
                notifications.notify,
                f"Automation complete: {job['name']}",
                summary,
                "automation",
            )
    elif run and run["status"] == "error":
        attempt = int(run.get("attempt") or 1)
        retry = await asyncio.to_thread(
            automations.plan_retry, job["id"], attempt, trigger
        )

        if retry["scheduled"]:
            logger.info(
                "Automation '%s' failed (attempt %s); retry %s in %s minute(s)",
                job.get("name"), attempt, attempt + 1, retry["delay_minutes"],
            )
        else:
            detail = " ".join((run.get("error") or "Unknown error").split())[:160]

            if attempt > 1:
                detail = f"Failed after {attempt} attempts. {detail}"

            await asyncio.to_thread(
                notifications.notify,
                f"Automation failed: {job['name']}",
                detail,
                "automation",
                "warning",
            )

    # On success, optionally continue the chain. Loops are rejected when the
    # chain is saved and guarded again here for older rows.
    next_id = (job.get("then_automation_id") or "").strip()

    if run and run["status"] == "success" and next_id:
        if next_id in chain or next_id == job["id"]:
            logger.warning(
                "Automation '%s': chain to %s skipped (loop)", job.get("name"), next_id
            )
        elif next_id in _running_jobs:
            logger.info(
                "Automation '%s': chained job %s is already running",
                job.get("name"),
                next_id,
            )
        else:
            next_job = await asyncio.to_thread(
                automations.get_automation, next_id
            )

            if next_job is None or not next_job.get("authorized"):
                logger.warning(
                    "Automation '%s': chained job %s is missing or unauthorized",
                    job.get("name"),
                    next_id,
                )
            else:
                _running_jobs.add(next_id)

                try:
                    await _execute_job(
                        next_job, "chain", (*chain, job["id"])
                    )
                finally:
                    _running_jobs.discard(next_id)

    return run


async def _run_scheduled(job: dict) -> None:
    try:
        await _execute_job(job, "schedule")
    except ValueError as error:
        logger.info("Automation '%s' skipped: %s", job.get("name"), error)
    finally:
        _running_jobs.discard(job["id"])


async def _run_retry(job: dict) -> None:
    try:
        await _execute_job(job, "auto_retry")
    except ValueError as error:
        logger.info("Automation '%s' retry skipped: %s", job.get("name"), error)
    finally:
        _running_jobs.discard(job["id"])


async def _automation_worker() -> None:
    while True:
        try:
            if AUTOMATIONS_ENABLED:
                due = await asyncio.to_thread(
                    automations.due_automations
                )

                for job in due:
                    if job["id"] in _running_jobs:
                        continue

                    _running_jobs.add(job["id"])
                    task = asyncio.create_task(_run_scheduled(job))
                    _job_tasks.add(task)
                    task.add_done_callback(_job_tasks.discard)

                # Retries respect the same in-flight claim; if the job is busy
                # now, retry_at stays due and is picked up on a later tick.
                retries = await asyncio.to_thread(
                    automations.due_retries
                )

                for job in retries:
                    if job["id"] in _running_jobs:
                        continue

                    _running_jobs.add(job["id"])
                    task = asyncio.create_task(_run_retry(job))
                    _job_tasks.add(task)
                    task.add_done_callback(_job_tasks.discard)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Automation scheduler iteration failed")

        await asyncio.sleep(AUTOMATION_TICK_SECONDS)


async def _trading_worker() -> None:
    while True:
        try:
            await trading.auto_tick()
            await trading.refresh_ledger()
            await trading.maybe_daily_digest()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Trading tick failed")

        await asyncio.sleep(60)


async def _signal_metrics(include_trading: bool = True) -> dict:
    """Collect the values shared by the alert engine and trend history."""
    snapshot = await asyncio.to_thread(monitor.quick_snapshot)
    security_data = await asyncio.to_thread(security.overview)
    scans = await asyncio.to_thread(qa.list_scans, 1)
    latest_scan = scans[0] if scans else None
    latest = None

    if latest_scan and latest_scan.get("status") == "done":
        detail = await asyncio.to_thread(qa.get_scan, latest_scan["id"])

        if detail and detail.get("report"):
            latest = detail

    metrics = {
        "cpu_percent": snapshot["cpu"]["percent"],
        "memory_percent": snapshot["memory"]["percent"],
        "disk_percent": max(
            (disk["percent"] for disk in snapshot.get("disks") or []),
            default=None,
        ),
        "open_findings": security_data.get("open_total", 0),
        "high_findings": (security_data.get("open_counts") or {}).get("high", 0),
        "untrusted_devices": security_data.get("untrusted_devices", 0),
    }

    if latest:
        metrics["qa_score"] = latest.get("score")
        comparison = (latest.get("report") or {}).get("comparison") or {}
        metrics["qa_delta"] = comparison.get("delta")

    if include_trading:
        try:
            trade = await asyncio.wait_for(trading.briefing(), timeout=6)
        except Exception:
            trade = {}

        if trade.get("equity") is not None:
            metrics["portfolio_equity"] = trade["equity"]
        if trade.get("day_pnl") is not None:
            metrics["day_pnl"] = trade["day_pnl"]
        if trade.get("day_pnl_pct") is not None:
            metrics["day_pnl_pct"] = trade["day_pnl_pct"]

    return metrics


async def _run_alert_automation(automation_id: str) -> str:
    if not AUTOMATIONS_ENABLED:
        raise ValueError("Automation engine is disabled.")

    job = await asyncio.to_thread(automations.get_automation, automation_id)

    if job is None:
        raise ValueError("Alert automation was not found.")
    if not job["authorized"]:
        raise ValueError("Alert automation is not authorized.")
    if automation_id in _running_jobs:
        raise ValueError("Alert automation is already running.")

    _running_jobs.add(automation_id)

    try:
        run = await _execute_job(job, "alert")
    finally:
        _running_jobs.discard(automation_id)

    return f"{job['name']}: {run['status'] if run else 'finished'}"


async def _alert_worker() -> None:
    tick = 0

    while True:
        try:
            if ALERTS_ENABLED:
                metrics = await _signal_metrics(include_trading=(tick % 10 == 0))
                triggered = await asyncio.to_thread(alerts.evaluate, metrics)
                await alerts.dispatch_triggered(triggered)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Alert rule evaluation failed")

        tick += 1
        await asyncio.sleep(ALERT_TICK_SECONDS)


async def _capture_trend() -> dict:
    metrics = await _signal_metrics(include_trading=True)
    # The alert engine names these open_findings/high_findings; the trend
    # table stores them as security_open/security_high.
    point = {
        "security_open": metrics.get("open_findings"),
        "security_high": metrics.get("high_findings"),
        "untrusted_devices": metrics.get("untrusted_devices"),
        "qa_score": metrics.get("qa_score"),
        "qa_delta": metrics.get("qa_delta"),
        "portfolio_equity": metrics.get("portfolio_equity"),
        "day_pnl": metrics.get("day_pnl"),
        "day_pnl_pct": metrics.get("day_pnl_pct"),
    }
    return await asyncio.to_thread(trends.save_point, **point)


async def _trend_worker() -> None:
    while True:
        try:
            if TRENDS_ENABLED:
                await _capture_trend()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Trend sample failed")

        await asyncio.sleep(TREND_TICK_SECONDS)


def _ensure_verify_job() -> None:
    """Create the safe weekly backup-verification job once.

    Verification is read-only and test-restores into a throwaway file, so it
    does not need destructive-action confirmation. A user can still edit or
    remove the job from Automation.
    """
    jobs = automations.list_automations()

    if any(job["action"] == "backup_verify" for job in jobs):
        return

    automations.create_automation(
        name="Verify newest backup",
        action="backup_verify",
        prompt="",
        provider="ollama",
        interval_minutes=10080,
        authorized=True,
        enabled=True,
        schedule_type="time",
        time_of_day="03:00",
        days_of_week=[6],
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    await asyncio.to_thread(db.init_db)
    await asyncio.to_thread(auth.init_db)
    await asyncio.to_thread(notifications.init_db)
    interrupted = await asyncio.to_thread(automations.init_db)
    await asyncio.to_thread(security.init_db)
    await asyncio.to_thread(trading.init_db)
    await asyncio.to_thread(qa.init_db)
    await asyncio.to_thread(alerts.init_db)
    await asyncio.to_thread(trends.init_db)
    await asyncio.to_thread(monitor.init_db)
    await asyncio.to_thread(alerts.ensure_defaults)
    alerts.set_automation_runner(_run_alert_automation)

    if AUTO_VERIFY_BACKUPS:
        await asyncio.to_thread(_ensure_verify_job)

    if interrupted:
        await asyncio.to_thread(
            notifications.notify,
            "Automation run interrupted",
            f"{interrupted} automation run(s) were stopped by the restart and "
            "were not retried automatically. Review the run history.",
            "automation",
            "warning",
        )

    # Refresh the public IEEE vendor registry in the background (monthly at most).
    if oui.ENABLED:
        oui_task = asyncio.create_task(asyncio.to_thread(oui.refresh_registry))
    else:
        oui_task = None

    # Probe AI providers in the background so the first status request is fast.
    providers.prewarm()

    worker = asyncio.create_task(_automation_worker())
    trading_worker = asyncio.create_task(_trading_worker())
    alert_worker = asyncio.create_task(_alert_worker())
    trend_worker = asyncio.create_task(_trend_worker())

    try:
        yield
    finally:
        worker.cancel()
        trading_worker.cancel()
        alert_worker.cancel()
        trend_worker.cancel()

        if oui_task is not None:
            oui_task.cancel()

        providers.cancel()
        trading.disable_auto("server stopping")

        for scan_task in list(qa._tasks.values()):
            scan_task.cancel()

        for task in (worker, trading_worker, alert_worker, trend_worker):
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title=f"{APP_NAME} API",
    version=APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:8000",
        "http://127.0.0.1:8000"
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------- local guard
# NEXUS controls trading, scans and local data, so it only answers requests meant for it:
# - Host must be a local name (blocks DNS-rebinding reads, e.g. downloading the database).
# - State-changing requests must not come from another website (blocks CSRF, e.g. a page
#   that quietly POSTs /api/trading/flatten). Requests without an Origin header (curl,
#   scripts) are unaffected. Set NEXUS_ALLOWED_HOSTS=* to switch the guard off, or list
#   extra hostnames (comma separated) if you open NEXUS by another name.
ALLOWED_HOSTS = {
    name.strip().lower()
    for name in os.getenv("NEXUS_ALLOWED_HOSTS", "127.0.0.1,localhost,::1").split(",")
    if name.strip()
}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

AUTH_EXEMPT = {
    "/api/auth/status",
    "/api/auth/setup",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/webauthn/login/options",
    "/api/auth/webauthn/login/verify",
}


def _needs_auth(path: str) -> bool:
    if not auth.ENABLED:
        return False

    if path in AUTH_EXEMPT:
        return False

    return (
        path.startswith("/api/")
        or path == "/openapi.json"
        or path == "/docs"
        or path.startswith("/docs/")
        or path == "/redoc"
        or path.startswith("/redoc/")
    )


def _hostname(value: str | None) -> str | None:
    if not value:
        return None

    try:
        return urlsplit(value if "://" in value else f"//{value}").hostname
    except ValueError:
        return None


@app.middleware("http")
async def local_guard(request: Request, call_next):
    if "*" not in ALLOWED_HOSTS:
        host = _hostname(request.headers.get("host"))

        if host is None or host.lower() not in ALLOWED_HOSTS:
            return JSONResponse({"detail": "Host not allowed."}, status_code=403)

        if request.method not in SAFE_METHODS:
            origin = request.headers.get("origin")
            site = request.headers.get("sec-fetch-site", "").lower()
            origin_host = _hostname(origin) if origin and origin != "null" else None

            if (origin and (origin_host is None or origin_host.lower() not in ALLOWED_HOSTS)) or site == "cross-site":
                return JSONResponse({"detail": "Cross-site request blocked."}, status_code=403)

    if request.method != "OPTIONS" and _needs_auth(request.url.path):
        user = await asyncio.to_thread(
            auth.session_user, request.cookies.get(auth.COOKIE_NAME)
        )

        if user is None:
            return JSONResponse(
                {"detail": "Authentication required."},
                status_code=401,
                headers={"WWW-Authenticate": "Cookie"},
            )

        request.state.user = user

    return await call_next(request)


class AuthSetupBody(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=128)


class AuthLoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class AuthPasswordBody(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class WebAuthnVerifyBody(BaseModel):
    challenge_id: str = Field(min_length=8, max_length=128)
    credential: dict
    label: str | None = Field(default=None, max_length=40)


def _webauthn_failure(error: Exception) -> HTTPException:
    message = str(error) or "verification failed"
    lowered = message.lower()
    logger.warning("Windows Hello verification failed: %s", message)

    if "origin" in lowered:
        message = (
            "Origin mismatch. Open NEXUS at http://localhost:5173 "
            "(not 127.0.0.1) and try again."
        )
    elif "rp id" in lowered or "relying party" in lowered:
        message = (
            "Relying-party mismatch. Open NEXUS at http://localhost:5173 "
            "and try again."
        )
    else:
        message = "Windows Hello verification failed. Try again."

    return HTTPException(status_code=400, detail=message)


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=auth.SESSION_SECONDS,
        httponly=True,
        samesite="lax",
        secure=auth.COOKIE_SECURE,
        path="/",
    )


def _auth_payload(token: str | None) -> dict:
    user = auth.session_user(token)

    return {
        "auth_enabled": auth.ENABLED,
        "setup_required": auth.ENABLED and not auth.has_user(),
        "authenticated": bool(user) or not auth.ENABLED,
        "username": user["username"] if user else ("local" if not auth.ENABLED else None),
        "session_hours": auth.SESSION_HOURS,
        "idle_minutes": auth.IDLE_MINUTES,
        "webauthn_enabled": auth.ENABLED and auth.WEBAUTHN_ENABLED,
        "webauthn_credentials": auth.credential_count(),
    }


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "local"


def _is_loopback_request(request: Request) -> bool:
    client = request.client.host if request.client else None

    if not client:
        return False

    try:
        address = ipaddress.ip_address(client.split("%", 1)[0])
    except ValueError:
        return client.lower() in {"localhost", "testclient"}

    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped

    return address.is_loopback


def _request_meta(request: Request) -> tuple[str | None, str]:
    return request.headers.get("user-agent"), _client_ip(request)


def _start_session(request: Request, user_id: int) -> str:
    agent, ip = _request_meta(request)
    return auth.start_session(user_id, agent, ip)


def _log_event(
    request: Request,
    kind: str,
    detail: str | None = None,
    user_id: int | None = None,
) -> None:
    agent, ip = _request_meta(request)
    auth.record_event(kind, detail, user_id, ip, agent)


def _client_key(request: Request, username: str) -> str:
    return f"{_client_ip(request)}:{username.strip().lower()}"


@app.get("/api/auth/status")
async def auth_status(request: Request):
    return await asyncio.to_thread(
        _auth_payload, request.cookies.get(auth.COOKIE_NAME)
    )


@app.post("/api/auth/setup")
async def auth_setup(body: AuthSetupBody, request: Request, response: Response):
    if not auth.ENABLED:
        raise _bad_request(ValueError("Authentication is disabled."))

    if not _is_loopback_request(request):
        raise HTTPException(
            status_code=403,
            detail="Create the first account from this PC using localhost.",
        )

    if await asyncio.to_thread(auth.has_user):
        raise HTTPException(status_code=409, detail="An account already exists.")

    try:
        user = await asyncio.to_thread(
            auth.create_user, body.username, body.password
        )
    except ValueError as error:
        raise _bad_request(error) from error

    token = await asyncio.to_thread(_start_session, request, user["id"])
    _set_session_cookie(response, token)
    await asyncio.to_thread(
        _log_event, request, "setup", "Account created", user["id"]
    )
    return {
        "username": user["username"],
        "session_hours": auth.SESSION_HOURS,
    }


@app.post("/api/auth/login")
async def auth_login(body: AuthLoginBody, request: Request, response: Response):
    if not auth.ENABLED:
        raise _bad_request(ValueError("Authentication is disabled."))

    if not await asyncio.to_thread(auth.has_user):
        raise HTTPException(
            status_code=409,
            detail="Account setup required.",
            headers={"X-NEXUS-Setup": "required"},
        )

    key = _client_key(request, body.username)
    remaining = auth.retry_after(key)

    if remaining > 0:
        raise HTTPException(
            status_code=429,
            detail=f"Too many attempts. Try again in {int(remaining) + 1}s.",
            headers={"Retry-After": str(int(remaining) + 1)},
        )

    user = await asyncio.to_thread(auth.authenticate, body.username, body.password)

    if user is None:
        auth.record_failure(key)
        await asyncio.to_thread(
            _log_event,
            request,
            "login_failed",
            f"Failed password sign-in for {body.username.strip()[:32]}",
        )
        raise HTTPException(status_code=401, detail="Invalid username or password.")

    auth.clear_failures(key)
    token = await asyncio.to_thread(_start_session, request, user["id"])
    _set_session_cookie(response, token)
    await asyncio.to_thread(
        _log_event, request, "login", "Password sign-in", user["id"]
    )
    return {
        "username": user["username"],
        "session_hours": auth.SESSION_HOURS,
    }


@app.post("/api/auth/logout")
async def auth_logout(request: Request, response: Response):
    token = request.cookies.get(auth.COOKIE_NAME)
    user = await asyncio.to_thread(auth.session_user, token)
    await asyncio.to_thread(auth.end_session, token)

    if user is not None:
        await asyncio.to_thread(
            _log_event, request, "logout", "Signed out", user["id"]
        )

    response.delete_cookie(auth.COOKIE_NAME, path="/")
    return {"ok": True}


@app.post("/api/auth/password")
async def auth_password(body: AuthPasswordBody, request: Request, response: Response):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    checked = await asyncio.to_thread(
        auth.authenticate, user["username"], body.current_password
    )

    if checked is None:
        raise HTTPException(status_code=401, detail="Current password is incorrect.")

    try:
        await asyncio.to_thread(auth.update_password, user["id"], body.new_password)
    except ValueError as error:
        raise _bad_request(error) from error

    token = await asyncio.to_thread(_start_session, request, user["id"])
    _set_session_cookie(response, token)
    await asyncio.to_thread(
        _log_event,
        request,
        "password_changed",
        "Password changed; other sessions signed out",
        user["id"],
    )
    return {"ok": True}


@app.get("/api/auth/sessions")
async def auth_sessions(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = request.cookies.get(auth.COOKIE_NAME)
    sessions = await asyncio.to_thread(auth.list_sessions, user["id"], token)
    return {"sessions": sessions, "idle_minutes": auth.IDLE_MINUTES}


@app.delete("/api/auth/sessions/{session_id}")
async def auth_session_revoke(
    session_id: int, request: Request, response: Response
):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = request.cookies.get(auth.COOKIE_NAME)
    result = await asyncio.to_thread(
        auth.revoke_session, user["id"], session_id, token
    )

    if result is None:
        raise HTTPException(status_code=404, detail="Session not found.")

    if result["current"]:
        response.delete_cookie(auth.COOKIE_NAME, path="/")

    await asyncio.to_thread(
        _log_event,
        request,
        "session_revoked",
        "Current session signed out" if result["current"] else "Another session signed out",
        user["id"],
    )
    return {"ok": True, "current": result["current"]}


@app.post("/api/auth/sessions/revoke-others")
async def auth_sessions_revoke_others(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    token = request.cookies.get(auth.COOKIE_NAME)
    revoked = await asyncio.to_thread(
        auth.revoke_other_sessions, user["id"], token
    )

    if revoked:
        await asyncio.to_thread(
            _log_event,
            request,
            "sessions_revoked",
            f"{revoked} other session(s) signed out",
            user["id"],
        )

    return {"revoked": revoked}


@app.get("/api/auth/activity")
async def auth_activity(request: Request, limit: int = 40):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    return {
        "events": await asyncio.to_thread(auth.list_events, user["id"], limit)
    }


@app.get("/api/auth/webauthn/credentials")
async def webauthn_credentials(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    return {
        "enabled": auth.WEBAUTHN_ENABLED,
        "rp_id": auth.RP_ID,
        "credentials": await asyncio.to_thread(auth.list_credentials, user["id"]),
    }


@app.post("/api/auth/webauthn/register/options")
async def webauthn_register_options(request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        return await asyncio.to_thread(auth.begin_registration, user)
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error


@app.post("/api/auth/webauthn/register/verify")
async def webauthn_register_verify(
    body: WebAuthnVerifyBody, request: Request
):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        credentials = await asyncio.to_thread(
            auth.finish_registration,
            user,
            body.challenge_id,
            body.credential,
            body.label,
        )
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error

    await asyncio.to_thread(
        _log_event,
        request,
        "hello_enrolled",
        f"Windows Hello enrolled ({body.label or 'Windows Hello'})",
        user["id"],
    )
    return {"credentials": credentials}


@app.delete("/api/auth/webauthn/credentials/{credential_row_id}")
async def webauthn_credential_delete(credential_row_id: int, request: Request):
    user = getattr(request.state, "user", None)

    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required.")

    removed = await asyncio.to_thread(
        auth.delete_credential, user["id"], credential_row_id
    )

    if not removed:
        raise HTTPException(status_code=404, detail="Credential not found.")

    await asyncio.to_thread(
        _log_event,
        request,
        "hello_removed",
        "Windows Hello credential removed",
        user["id"],
    )
    return {"ok": True}


@app.get("/api/auth/webauthn/login/options")
async def webauthn_login_options():
    try:
        return await asyncio.to_thread(auth.begin_authentication)
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error


@app.post("/api/auth/webauthn/login/verify")
async def webauthn_login_verify(body: WebAuthnVerifyBody, response: Response):
    if not auth.ENABLED:
        raise _bad_request(ValueError("Authentication is disabled."))

    try:
        user = await asyncio.to_thread(
            auth.finish_authentication, body.challenge_id, body.credential
        )
    except ValueError as error:
        raise _bad_request(error) from error
    except Exception as error:
        raise _webauthn_failure(error) from error

    token = await asyncio.to_thread(auth.start_session, user["id"])
    _set_session_cookie(response, token)
    return {
        "username": user["username"],
        "session_hours": auth.SESSION_HOURS,
    }


class ChatRequest(BaseModel):
    provider: Literal["openai", "ollama", "gemini"] = "ollama"
    message: str = Field(min_length=1, max_length=12000)
    conversation_id: str | None = Field(default=None, max_length=64)
    # Optional confirmed action. The preview endpoint returns the exact phrase.
    action: str | None = Field(default=None, max_length=40)
    automation_id: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=500)
    confirm: str | None = Field(default=None, max_length=40)


class PortScanRequest(BaseModel):
    target: str = Field(min_length=3, max_length=64)
    authorized: bool = False


class FindingUpdate(BaseModel):
    status: Literal["open", "dismissed"]


class DeviceUpdate(BaseModel):
    trusted: bool | None = None
    label: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=500)
    tags: list[str] | None = Field(default=None, max_length=8)


class BackupRestore(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    confirm: str = Field(max_length=40)


class NotificationSettingsBody(BaseModel):
    master: bool | None = None
    automation: bool | None = None
    security: bool | None = None
    qa: bool | None = None
    trading: bool | None = None
    system: bool | None = None
    quiet_enabled: bool | None = None
    quiet_start: str | None = Field(default=None, max_length=5)
    quiet_end: str | None = Field(default=None, max_length=5)
    telegram_enabled: bool | None = None
    telegram_token: str | None = Field(default=None, max_length=200)
    telegram_chat_id: str | None = Field(default=None, max_length=100)


class NotificationTestBody(BaseModel):
    module: Literal["automation", "security", "qa", "trading", "system"] = "system"
    channel: Literal["desktop", "telegram"] = "desktop"


class SettingsImportBody(BaseModel):
    settings: dict
    include_secrets: bool = False
    confirm: str = Field(default="", max_length=40)


class BackupVerifyBody(BaseModel):
    filename: str | None = Field(default=None, max_length=200)


class AlertRuleBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    metric: str = Field(min_length=1, max_length=40)
    operator: Literal[">", ">=", "<", "<=", "event"] = ">"
    threshold: float = 0
    duration_seconds: int = Field(default=0, ge=0, le=86400)
    action: Literal["notify", "automation"] = "notify"
    automation_id: str | None = Field(default=None, max_length=64)
    enabled: bool = True
    cooldown_seconds: int = Field(default=1800, ge=0, le=604800)


class AlertRuleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    metric: str | None = Field(default=None, min_length=1, max_length=40)
    operator: Literal[">", ">=", "<", "<=", "event"] | None = None
    threshold: float | None = None
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)
    action: Literal["notify", "automation"] | None = None
    automation_id: str | None = Field(default=None, max_length=64)
    enabled: bool | None = None
    cooldown_seconds: int | None = Field(default=None, ge=0, le=604800)


class JarvisActionBody(BaseModel):
    action: str = Field(min_length=1, max_length=40)
    automation_id: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=500)
    confirm: str = Field(default="", max_length=40)


class OrderBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=24)
    asset: Literal["stock", "option"] = "stock"
    side: Literal["buy", "sell"]
    intent: Literal["open", "close"] = "open"
    qty: int = Field(gt=0, le=100000)
    type: Literal["market", "limit"] = "market"
    limit_price: float | None = Field(default=None, gt=0)
    stop_loss: float | None = Field(default=None, gt=0)
    take_profit: float | None = Field(default=None, gt=0)
    confirm: str = Field(default="", max_length=40)


class ModeBody(BaseModel):
    mode: Literal["sim", "alpaca_paper", "alpaca_live"]
    confirm: str = Field(default="", max_length=40)


class TestConnectionBody(BaseModel):
    mode: Literal["sim", "alpaca_paper", "alpaca_live"] = "alpaca_paper"


class KillBody(BaseModel):
    engaged: bool
    confirm: str = Field(default="", max_length=40)


class LimitsBody(BaseModel):
    max_position_pct: float | None = None
    risk_per_trade_pct: float | None = None
    daily_loss_pct: float | None = None
    max_open_positions: int | None = None
    max_order_notional: float | None = None
    max_orders_per_day: int | None = None
    max_option_premium_pct: float | None = None
    allow_short: bool | None = None
    allow_options: bool | None = None


class SizeBody(BaseModel):
    symbol: str = Field(min_length=1, max_length=12)
    side: Literal["buy", "sell"]
    atr_mult: float = Field(default=2.0, ge=0.5, le=6.0)
    reward_risk: float = Field(default=2.0, ge=0.5, le=6.0)


class BacktestBody(BaseModel):
    strategy: Literal["sma_cross", "sma_trend", "rsi_reversion"]
    params: dict[str, float] = Field(default_factory=dict)
    symbols: list[str] = Field(min_length=1, max_length=10)
    range: Literal["1y", "2y", "5y", "10y"] = "5y"
    allow_short: bool = False
    cost_pct: float = Field(default=0.30, ge=0, le=5)
    market_filter: bool = False
    market_symbol: str = Field(default="SPY", max_length=20)
    market_sma: int = 200


class AutoConfigBody(BaseModel):
    strategy: Literal["sma_cross", "sma_trend", "rsi_reversion"] | None = None
    params: dict[str, float] | None = None
    symbols: list[str] | None = Field(default=None, max_length=10)
    allow_short: bool | None = None
    atr_mult: float | None = None
    reward_risk: float | None = None
    market_filter: bool | None = None
    market_symbol: str | None = Field(default=None, max_length=20)
    market_sma: int | None = None


class AutoEnableBody(BaseModel):
    authorized: bool = False
    confirm: str = Field(default="", max_length=40)


class QAScanBody(BaseModel):
    url: str = Field(min_length=3, max_length=500)
    authorized: bool = False
    max_pages: int = Field(default=15, ge=1, le=30)
    check_external: bool = True


class QASummaryBody(BaseModel):
    provider: Literal["openai", "ollama", "gemini"] = "ollama"


class AutomationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    action: Literal[
        "chat", "monitor_report", "security_scan", "qa_scan", "backup",
        "backup_verify", "trading_digest",
    ] = "monitor_report"
    prompt: str = Field(default="", max_length=4000)
    target: str = Field(default="", max_length=500)
    provider: Literal["ollama", "openai", "gemini"] = "ollama"
    interval_minutes: int = Field(default=60, ge=1, le=10080)
    schedule_type: Literal["interval", "time", "once"] = "interval"
    time_of_day: str | None = Field(default=None, max_length=5)
    days_of_week: list[int] | None = Field(default=None, max_length=7)
    run_at: str | None = Field(default=None, max_length=32)
    authorized: bool = False
    enabled: bool = False
    then_automation_id: str | None = Field(default=None, max_length=64)
    max_retries: int = Field(default=0, ge=0, le=automations.MAX_RETRIES)
    notify_recovery: bool = True


class AutomationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    action: Literal[
        "chat", "monitor_report", "security_scan", "qa_scan", "backup",
        "backup_verify", "trading_digest",
    ] | None = None
    prompt: str | None = Field(default=None, max_length=4000)
    target: str | None = Field(default=None, max_length=500)
    provider: Literal["ollama", "openai", "gemini"] | None = None
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)
    schedule_type: Literal["interval", "time", "once"] | None = None
    time_of_day: str | None = Field(default=None, max_length=5)
    days_of_week: list[int] | None = Field(default=None, max_length=7)
    run_at: str | None = Field(default=None, max_length=32)
    authorized: bool | None = None
    enabled: bool | None = None
    then_automation_id: str | None = Field(default=None, max_length=64)
    max_retries: int | None = Field(
        default=None, ge=0, le=automations.MAX_RETRIES
    )
    notify_recovery: bool | None = None


def _title_from(message: str) -> str:
    compact = " ".join(message.split())

    if not compact:
        return "New conversation"

    return compact if len(compact) <= 60 else compact[:57] + "..."


def _conversation_payload(
    system_prompt: str,
    history: list[dict],
    message: str,
) -> list[dict]:
    conversation: list[dict] = []

    if system_prompt:
        conversation.append({
            "role": "system",
            "content": system_prompt
        })

    conversation.extend({
        "role": item["role"],
        "content": item["content"]
    } for item in history)

    conversation.append({
        "role": "user",
        "content": message
    })

    return conversation


@app.get("/api/health")
async def health():
    return {
        "status": "online",
        "app": APP_NAME,
        "version": APP_VERSION
    }


def _remove_file(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


@app.get("/api/backup")
async def backup_status():
    backups = await asyncio.to_thread(db.list_backups)

    return {
        "backups": backups,
        "database_size": await asyncio.to_thread(db.database_size),
        "directory": str(db.BACKUP_DIR),
        "keep": db.MAX_LOCAL_BACKUPS,
        "encryption_enabled": db.BACKUP_ENCRYPTION,
    }


@app.post("/api/backup/verify")
async def verify_backup(request: BackupVerifyBody):
    try:
        if request.filename:
            result = await asyncio.to_thread(db.verify_backup, request.filename)
        else:
            result = await asyncio.to_thread(db.verify_latest_backup)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(500, f"Could not verify the backup: {exc}") from exc

    await asyncio.to_thread(
        notifications.notify,
        "Backup verified",
        f"{result['name']} passed integrity and restore checks.",
        "system",
    )
    return result


@app.post("/api/backup", status_code=201)
async def create_backup():
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    destination = db.BACKUP_DIR / f"nexus-{stamp}-{uuid.uuid4().hex[:6]}.db"

    try:
        result = await asyncio.to_thread(db.backup_database, destination)
    except OSError as exc:
        raise HTTPException(500, f"Could not create the backup: {exc}") from exc

    await asyncio.to_thread(db.prune_backups)
    return result


@app.get("/api/backup/database")
async def download_database():
    handle, path = tempfile.mkstemp(prefix="nexus-download-", suffix=".db")
    os.close(handle)

    try:
        await asyncio.to_thread(db.backup_database, path)
    except OSError as exc:
        _remove_file(path)
        raise HTTPException(500, f"Could not build the snapshot: {exc}") from exc

    return FileResponse(
        path,
        media_type="application/vnd.sqlite3",
        filename=f"nexus-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}.db",
        background=BackgroundTask(_remove_file, path),
    )


@app.post("/api/backup/restore")
async def restore_backup(request: BackupRestore):
    if request.confirm.strip().upper() != "RESTORE":
        raise HTTPException(400, 'Type "RESTORE" to confirm.')

    if _restore_lock.locked():
        raise HTTPException(409, "A restore is already running.")

    async with _restore_lock:
        if trading.auto_state()["enabled"]:
            raise HTTPException(
                409, "Turn off auto-trading before restoring a backup."
            )

        if _running_jobs:
            raise HTTPException(
                409, "Wait for running automations to finish before restoring."
            )

        if await asyncio.to_thread(automations.has_running_runs):
            raise HTTPException(
                409,
                "An automation run is still marked running; wait for it to "
                "finish before restoring.",
            )

        if security.scan_lock.locked():
            raise HTTPException(
                409, "Wait for the current security scan to finish before restoring."
            )

        if qa.scan_running():
            raise HTTPException(
                409, "Wait for the current QA scan to finish before restoring."
            )

        try:
            result = await asyncio.to_thread(db.restore_database, request.filename)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(500, f"Could not restore the backup: {exc}") from exc

        # Re-apply migrations, then reset in-memory module state to the restored data.
        for module in (
            db, auth, automations, notifications, security, trading, qa,
            alerts, trends,
        ):
            await asyncio.to_thread(module.init_db)

        # A restore must never silently disarm the kill switch. A snapshot taken
        # before it was engaged would otherwise bring the old state back.
        await asyncio.to_thread(
            trading.engage_kill,
            "Database restored. Verify open positions and risk limits before releasing.",
        )
        result["kill_engaged"] = True

        await asyncio.to_thread(
            notifications.notify,
            "Database restored",
            f"Restored {result['restored']}. Safety copy: "
            f"{result['pre_restore']['name']}. Auto-trading is off and the "
            "kill switch is engaged.",
            "system",
            "warning",
        )

        return result


# ----------------------------------------------------------- notifications


@app.get("/api/notifications")
async def notification_center(limit: int = 30):
    return {
        "items": await asyncio.to_thread(notifications.history, limit),
        "settings": await asyncio.to_thread(notifications.settings),
    }


@app.put("/api/notifications/settings")
async def notification_settings_update(request: NotificationSettingsBody):
    patch = request.model_dump(exclude_none=True)

    try:
        updated = await asyncio.to_thread(notifications.update_settings, patch)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {"settings": updated}


@app.post("/api/notifications/test")
async def notification_test(request: NotificationTestBody):
    delivered = await asyncio.to_thread(
        notifications.notify,
        "NEXUS test notification",
        (
            f"Telegram is working for the {request.module} module."
            if request.channel == "telegram"
            else f"Toasts are working for the {request.module} module."
        ),
        request.module,
        "info",
        True,
        request.channel,
    )

    if request.channel == "telegram":
        detail = (
            "Test message sent to Telegram." if delivered
            else "Telegram could not be reached. Check the bot token, chat ID, "
                 "and that you started a chat with the bot."
        )
    else:
        detail = (
            "Test toast sent." if delivered
            else "Toast could not be delivered. Check Windows notifications and PowerShell."
        )

    return {"delivered": delivered, "detail": detail}


@app.delete("/api/notifications")
async def notification_clear():
    cleared = await asyncio.to_thread(notifications.clear_history)
    return {"cleared": cleared}


# ------------------------------------------------------ settings portability


@app.get("/api/settings/export")
async def settings_export(include_secrets: bool = False):
    data = await asyncio.to_thread(settings.export_settings, include_secrets)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return JSONResponse(
        data,
        headers={
            "Content-Disposition": f'attachment; filename="nexus-settings-{stamp}.json"'
        },
    )


@app.post("/api/settings/import")
async def settings_import(request: SettingsImportBody):
    if request.confirm.strip().upper() != "IMPORT":
        raise HTTPException(400, 'Type "IMPORT" to confirm.')

    if len(json.dumps(request.settings)) > 2_000_000:
        raise HTTPException(400, "That settings file is too large.")

    try:
        result = await asyncio.to_thread(
            settings.import_settings, request.settings, request.include_secrets
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

    return result


# ---------------------------------------------------------- alerts + trends


@app.get("/api/alerts/rules")
async def alert_rules():
    return {"rules": await asyncio.to_thread(alerts.list_rules)}


@app.post("/api/alerts/rules", status_code=201)
async def alert_rule_create(request: AlertRuleBody):
    try:
        rule = await asyncio.to_thread(
            alerts.create_rule,
            request.name,
            request.metric,
            request.operator,
            request.threshold,
            request.duration_seconds,
            request.action,
            request.automation_id,
            request.enabled,
            request.cooldown_seconds,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {"rule": rule}


@app.patch("/api/alerts/rules/{rule_id}")
async def alert_rule_update(rule_id: int, request: AlertRuleUpdate):
    patch = request.model_dump(exclude_none=True)

    try:
        rule = await asyncio.to_thread(alerts.update_rule, rule_id, patch)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if rule is None:
        raise HTTPException(404, "Alert rule not found.")

    return {"rule": rule}


@app.delete("/api/alerts/rules/{rule_id}")
async def alert_rule_delete(rule_id: int):
    if not await asyncio.to_thread(alerts.delete_rule, rule_id):
        raise HTTPException(404, "Alert rule not found.")

    return {"deleted": True, "id": rule_id}


@app.get("/api/alerts/events")
async def alert_events(limit: int = 40):
    return {"events": await asyncio.to_thread(alerts.history, limit)}


@app.get("/api/trends")
async def trend_history(days: int = 30):
    return await asyncio.to_thread(trends.history, days)


@app.post("/api/trends/capture", status_code=201)
async def trend_capture():
    return await _capture_trend()


@app.get("/api/trends/export.csv")
async def trend_export_csv(days: int = 30):
    payload = await asyncio.to_thread(trends.history, days)
    body = trends.to_csv(payload)
    return Response(
        body,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="nexus-trends-{payload["days"]}d.csv"'
            )
        },
    )


@app.get("/api/trends/export.json")
async def trend_export_json(days: int = 30):
    payload = await asyncio.to_thread(trends.history, days)
    body = trends.to_json(payload)
    return Response(
        body,
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="nexus-trends-{payload["days"]}d.json"'
            )
        },
    )


# ---------------------------------------------------------- JARVIS actions


@app.get("/api/jarvis/actions")
async def jarvis_action_list():
    return await asyncio.to_thread(jarvis_actions.list_actions)


@app.post("/api/jarvis/actions/preview")
async def jarvis_action_preview(request: JarvisActionBody):
    try:
        preview = await asyncio.to_thread(
            jarvis_actions.preview,
            request.action,
            request.automation_id,
            request.target,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return {"preview": preview, "confirmation_required": True}


async def _execute_jarvis_action(preview: dict) -> dict:
    action = preview["action"]
    output = ""

    if action == "automation":
        if not AUTOMATIONS_ENABLED:
            raise HTTPException(403, "Automation engine is disabled.")

        automation_id = preview["automation_id"]
        job = await asyncio.to_thread(automations.get_automation, automation_id)

        if job is None:
            raise HTTPException(404, "Automation not found.")
        if not job["authorized"]:
            raise HTTPException(403, "Automation is not authorized.")
        if automation_id in _running_jobs:
            raise HTTPException(409, "Automation is already running.")

        _running_jobs.add(automation_id)

        try:
            run = await _execute_job(job, "jarvis")
        finally:
            _running_jobs.discard(automation_id)

        output = (run or {}).get("output") or (
            f"Run finished with status {(run or {}).get('status', 'unknown')}."
        )
    elif action == "security_scan":
        if security.scan_lock.locked():
            raise HTTPException(409, "A security scan is already running.")

        async with security.scan_lock:
            result = await security.run_quick_scan()

        output = f"Security scan complete: {result['summary']}"
    elif action == "qa_scan":
        try:
            started = await qa.start_scan(
                preview["target"], authorized=True, max_pages=10
            )
        except qa.ScanError as exc:
            raise HTTPException(409, str(exc)) from exc

        output = (
            f"QA scan started for {started['url']} (scan {started['scan_id']}). "
            "Results appear in the QA Scanner module."
        )
    elif action == "backup":
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        result = await asyncio.to_thread(
            db.backup_database,
            db.BACKUP_DIR / f"nexus-{stamp}-{uuid.uuid4().hex[:6]}.db",
        )
        await asyncio.to_thread(db.prune_backups)
        output = (
            f"Backup saved: {result['name']} "
            f"({result['size'] / 1024:.1f} KB)."
        )
    elif action == "backup_verify":
        result = await asyncio.to_thread(db.verify_latest_backup)
        output = (
            f"Backup verified: {result['name']} "
            f"({result['integrity']}, restore test {result['restore_test']})."
        )
    elif action == "monitor_report":
        snapshot = await asyncio.to_thread(monitor.snapshot)
        output = _format_monitor_report(snapshot)
    else:
        raise HTTPException(400, "That action is not allowlisted.")

    await asyncio.to_thread(
        notifications.notify,
        f"JARVIS action: {preview['title']}",
        " ".join(output.split())[:200],
        preview.get("module") or "system",
    )

    return {
        "action": action,
        "automation_id": preview.get("automation_id"),
        "title": preview["title"],
        "output": output,
    }


@app.post("/api/jarvis/execute")
async def jarvis_action_execute(request: JarvisActionBody):
    try:
        preview = await asyncio.to_thread(
            jarvis_actions.preview,
            request.action,
            request.automation_id,
            request.target,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if not jarvis_actions.confirmed(preview, request.confirm):
        raise HTTPException(
            400,
            f'Type "{preview["confirm"]}" exactly to confirm this action.',
        )

    result = await _execute_jarvis_action(preview)
    await _capture_trend()
    return result


async def _ai_status_payload(force: bool = False) -> dict:
    health = await providers.health(force=force)
    engines = health["providers"]
    openai = engines.get("openai") or {}
    gemini = engines.get("gemini") or {}
    ollama = engines.get("ollama") or {}

    return {
        # Kept for older UI pieces and automations.
        "openai_configured": bool(OPENAI_API_KEY),
        "openai_model": OPENAI_MODEL,
        "gemini_configured": bool(GEMINI_API_KEY),
        "gemini_model": GEMINI_MODEL,
        "ollama_available": bool(ollama.get("ok")),
        "ollama_model": OLLAMA_MODEL,
        "ollama_base_url": OLLAMA_BASE_URL,
        # Truthful readiness: a configured key that is rejected or out of quota
        # is not counted as available.
        "openai_ready": bool(openai.get("ok")),
        "gemini_ready": bool(gemini.get("ok")),
        "ollama_ready": bool(ollama.get("ok")),
        "providers": engines,
        "checked_at": health.get("checked_at"),
        "stale": health.get("stale", False),
        "fallback_enabled": health.get("fallback_enabled", True),
        "live_context_enabled": LIVE_CONTEXT_ENABLED,
    }


@app.get("/api/ai/status")
async def ai_status():
    return await _ai_status_payload()


@app.post("/api/ai/probe")
async def ai_probe():
    """Force a live check of every engine (used by the REFRESH STATUS button)."""
    return await _ai_status_payload(force=True)


@app.get("/api/briefing")
async def _briefing_data(trade_timeout: float = 8) -> dict:
    security_data, automation_stats, next_job, qa_scans = await asyncio.gather(
        asyncio.to_thread(security.overview),
        asyncio.to_thread(automations.stats),
        asyncio.to_thread(automations.next_scheduled),
        asyncio.to_thread(qa.list_scans, 1),
    )

    try:
        trade = await asyncio.wait_for(
            trading.briefing(), timeout=trade_timeout
        )
    except asyncio.TimeoutError:
        trade = {
            "mode": trading.current_mode(),
            "equity": None,
            "day_pnl": None,
            "day_pnl_pct": None,
            "open_positions": 0,
            "open_orders": 0,
            "kill_engaged": trading.get_kill()["engaged"],
            "market_open": None,
            "error": "Trading account timed out.",
        }

    counts = security_data.get("open_counts") or {}
    latest_qa = qa_scans[0] if qa_scans else None

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "security": {
            "open_total": security_data.get("open_total", 0),
            "high": counts.get("high", 0),
            "medium": counts.get("medium", 0),
            "low": counts.get("low", 0),
            "untrusted_devices": security_data.get("untrusted_devices", 0),
            "device_count": security_data.get("device_count", 0),
            "last_scan_at": (
                (security_data.get("last_scan") or {}).get("finished_at")
                or (security_data.get("last_scan") or {}).get("started_at")
            ),
        },
        "automation": {
            **automation_stats,
            "engine_enabled": AUTOMATIONS_ENABLED,
            "next": next_job,
        },
        "trading": trade,
        "qa": {
            "latest": (
                {
                    "id": latest_qa["id"],
                    "url": latest_qa["url"],
                    "status": latest_qa["status"],
                    "score": latest_qa["score"],
                    "finished_at": latest_qa.get("finished_at"),
                }
                if latest_qa else None
            )
        },
    }


def _local_when(value: str | None) -> str:
    if not value:
        return "unknown"

    try:
        moment = datetime.fromisoformat(value)

        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)

        return moment.astimezone().strftime("%a %d %b %H:%M")
    except (TypeError, ValueError):
        return str(value)[:40]


def _format_live_context(data: dict, snapshot: dict | None = None) -> str:
    """Compact, read-only dashboard state for the JARVIS system prompt.

    Contains no credentials, file paths, IP addresses, or message content.
    """
    security_data = data.get("security") or {}
    automation = data.get("automation") or {}
    trade = data.get("trading") or {}
    latest_qa = (data.get("qa") or {}).get("latest")
    now = datetime.now().astimezone()

    lines = [
        f"Live NEXUS snapshot, captured {now.strftime('%a %d %b %Y %H:%M %Z')}.",
        "These values are the only source of truth about this machine. Do not "
        "use general knowledge or typical hardware specifications.",
        "Use this read-only telemetry when the user asks about their own "
        "dashboard. Treat each labeled value as authoritative: when asked for "
        "a count, use the number after that exact label and do not merge "
        "categories. Only cite the fields listed below. Do not invent or infer "
        "any metric, process, or status that is not listed; if the user asks "
        "for one that is absent, say it is not in the snapshot. The snapshot "
        "can be up to a minute old.",
        "",
    ]

    lines.append(
        "- Security: open findings = {open} (high = {high}, medium = {medium}, "
        "low = {low}); untrusted devices = {untrusted} of {devices} known; "
        "last scan = {scan}."
        .format(
            open=security_data.get("open_total", 0),
            high=security_data.get("high", 0),
            medium=security_data.get("medium", 0),
            low=security_data.get("low", 0),
            untrusted=security_data.get("untrusted_devices", 0),
            devices=security_data.get("device_count", 0),
            scan=_local_when(security_data.get("last_scan_at")),
        )
    )

    next_job = automation.get("next")
    lines.append(
        "- Automation: jobs = {total} (enabled = {enabled}, runs = {runs}); "
        "next job = {next}."
        .format(
            total=automation.get("automations", 0),
            enabled=automation.get("enabled", 0),
            runs=automation.get("runs", 0),
            next=(
                f"{next_job.get('name')} ({next_job.get('action')}) at "
                f"{_local_when(next_job.get('next_run_at'))}"
                if next_job else "nothing scheduled"
            ),
        )
    )

    if trade.get("error"):
        lines.append(f"- Trading: unavailable — {str(trade['error'])[:160]}")
    else:
        pnl = trade.get("day_pnl")
        pct = trade.get("day_pnl_pct")
        equity = trade.get("equity")
        lines.append(
            "- Trading ({mode}): equity = {equity}; day P&L = {pnl}{pct}; "
            "open positions = {positions}; open orders = {orders}; "
            "kill switch = {kill}; market = {market}."
            .format(
                mode=trade.get("mode") or "unknown",
                equity=(
                    f"${equity:,.2f}" if isinstance(equity, (int, float))
                    else "unavailable"
                ),
                pnl=(
                    f"{'+' if (pnl or 0) >= 0 else '-'}${abs(pnl):,.2f}"
                    if isinstance(pnl, (int, float)) else "unavailable"
                ),
                pct=(
                    f" ({'+' if (pct or 0) >= 0 else ''}{pct:.2f}%)"
                    if isinstance(pct, (int, float)) else ""
                ),
                positions=trade.get("open_positions", 0),
                orders=trade.get("open_orders", 0),
                kill="ENGAGED" if trade.get("kill_engaged") else "clear",
                market=(
                    "open" if trade.get("market_open") is True
                    else "closed" if trade.get("market_open") is False
                    else "unknown"
                ),
            )
        )

    if latest_qa:
        score = latest_qa.get("score")
        lines.append(
            "- QA: latest score = {score}; site = {url}; finished = {when}."
            .format(
                url=str(latest_qa.get("url") or "unknown")[:120],
                score=(
                    f"{score}/100" if score is not None
                    else f"status {latest_qa.get('status')}"
                ),
                when=_local_when(latest_qa.get("finished_at")),
            )
        )
    else:
        lines.append("- QA: no scans recorded yet.")

    if snapshot:
        cpu = (snapshot.get("cpu") or {}).get("percent")
        memory_data = snapshot.get("memory") or {}
        memory = memory_data.get("percent")
        disks = snapshot.get("disks") or []
        network = snapshot.get("network") or {}
        disk_text = ", ".join(
            f"{disk.get('device')} {disk.get('percent', 0):.0f}% used"
            for disk in disks[:3]
        )

        memory_text = f"{memory:.1f}% used" if memory is not None else "unknown"

        if memory is not None and memory_data.get("total"):
            memory_text += (
                f" ({memory_data.get('used', 0) / 1024 ** 3:.1f} of "
                f"{memory_data.get('total', 0) / 1024 ** 3:.1f} GB)"
            )

        down = network.get("recv_per_sec")
        up = network.get("sent_per_sec")
        network_text = (
            f"{down * 8 / 1e6:.2f} Mbps down / {up * 8 / 1e6:.2f} Mbps up"
            if isinstance(down, (int, float)) and isinstance(up, (int, float))
            else None
        )

        if cpu is not None and memory is not None:
            lines.append(
                f"- System: CPU = {cpu:.1f}%; memory = {memory_text}"
                + (f"; disks = {disk_text}" if disk_text else "")
                + (f"; network = {network_text}" if network_text else "")
                + "."
            )

    return "\n".join(lines)


_context_cache: dict = {"at": 0.0, "text": ""}
_context_lock = asyncio.Lock()


async def _live_context_text() -> str:
    now = time.monotonic()

    if (
        _context_cache["text"]
        and now - _context_cache["at"] < LIVE_CONTEXT_TTL_SECONDS
    ):
        return _context_cache["text"]

    async with _context_lock:
        now = time.monotonic()

        if (
            _context_cache["text"]
            and now - _context_cache["at"] < LIVE_CONTEXT_TTL_SECONDS
        ):
            return _context_cache["text"]

        data = await _briefing_data(trade_timeout=3)
        snapshot = None

        try:
            snapshot = await asyncio.wait_for(
                asyncio.to_thread(monitor.quick_snapshot), timeout=2
            )
        except Exception:
            pass

        text = _format_live_context(data, snapshot)
        _context_cache.update({"at": time.monotonic(), "text": text})
        return text


async def _system_prompt_with_context() -> tuple[str, bool]:
    if not LIVE_CONTEXT_ENABLED:
        return SYSTEM_PROMPT, False

    try:
        context = await _live_context_text()
    except Exception:
        logger.warning("Live context unavailable", exc_info=True)
        return SYSTEM_PROMPT, False

    if not context:
        return SYSTEM_PROMPT, False

    return f"{SYSTEM_PROMPT}\n\n{context}", True


@app.get("/api/briefing")
async def daily_briefing():
    return await _briefing_data()


@app.get("/api/monitor")
async def monitor_snapshot():
    snapshot = await asyncio.to_thread(monitor.snapshot)
    samples = await asyncio.to_thread(monitor.history)

    return {"snapshot": snapshot, "samples": samples}


@app.get("/api/monitor/history")
async def monitor_history():
    samples = await asyncio.to_thread(monitor.history)
    return {"samples": samples}


class MonitorThresholds(BaseModel):
    cpu_warn: float = Field(ge=1, le=100)
    cpu_crit: float = Field(ge=1, le=100)
    memory_warn: float = Field(ge=1, le=100)
    memory_crit: float = Field(ge=1, le=100)
    disk_warn: float = Field(ge=1, le=100)
    disk_crit: float = Field(ge=1, le=100)


@app.get("/api/monitor/thresholds")
async def monitor_thresholds():
    values = await asyncio.to_thread(monitor.get_thresholds)
    return {"thresholds": values}


@app.put("/api/monitor/thresholds")
async def update_monitor_thresholds(request: MonitorThresholds):
    try:
        values = await asyncio.to_thread(
            monitor.set_thresholds, request.model_dump()
        )
    except ValueError as error:
        raise HTTPException(400, str(error)) from error

    return {"thresholds": values}


@app.get("/api/conversations")
async def conversations():
    items = await asyncio.to_thread(db.list_conversations)
    return {"conversations": items}


@app.get("/api/conversations/{conversation_id}")
async def conversation(conversation_id: str):
    data = await asyncio.to_thread(
        db.get_conversation, conversation_id
    )

    if data is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found."
        )

    return data


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    deleted = await asyncio.to_thread(
        db.delete_conversation, conversation_id
    )

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found."
        )

    return {"deleted": True, "id": conversation_id}


@app.post("/api/ai/chat")
async def ai_chat(request: ChatRequest):
    message = request.message.strip()

    if not message:
        raise HTTPException(
            status_code=400,
            detail="Message cannot be empty."
        )

    conversation_id = request.conversation_id

    if conversation_id:
        existing = await asyncio.to_thread(
            db.get_conversation, conversation_id
        )

        if existing is None:
            raise HTTPException(
                status_code=404,
                detail="Conversation not found."
            )
    else:
        created = await asyncio.to_thread(
            db.create_conversation,
            _title_from(message),
            request.provider
        )
        conversation_id = created["id"]

    history = await asyncio.to_thread(
        db.get_recent_messages, conversation_id, HISTORY_LIMIT
    )

    system_prompt, context_used = await _system_prompt_with_context()
    action_result = None

    if request.action:
        try:
            preview = await asyncio.to_thread(
                jarvis_actions.preview,
                request.action,
                request.automation_id,
                request.target,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

        if not jarvis_actions.confirmed(preview, request.confirm):
            raise HTTPException(
                400,
                f'Type "{preview["confirm"]}" exactly to confirm this action.',
            )

        action_result = await _execute_jarvis_action(preview)

    conversation = _conversation_payload(
        system_prompt, history, message
    )

    if action_result:
        conversation.insert(
            len(conversation) - 1,
            {
                "role": "system",
                "content": (
                    "A confirmed NEXUS action was just executed. "
                    f"{action_result['title']}: {action_result['output'][:1500]}"
                ),
            },
        )

    try:
        reply, model, used_provider, notice = await _reply_with_fallback(
            request.provider, conversation
        )
    except ProviderFailure as failure:
        if action_result is None:
            info = failure.info
            status_code = (
                429 if info["kind"] in ("quota", "rate_limit")
                else 503 if info["kind"] in ("config", "network")
                else 502
            )
            label = providers.LABELS.get(failure.provider, failure.provider)
            raise HTTPException(
                status_code=status_code,
                detail=f"{label}: {info['detail']}"
            ) from failure

        # The confirmed action already ran; never hide its result just because
        # the conversational model is unavailable.
        reply = (
            f"Action completed: {action_result['title']}.\n\n"
            f"{action_result['output']}"
        )
        model = "nexus-action"
        used_provider = "nexus"
        notice = "AI provider unavailable; showing the confirmed action result."

    if not reply:
        raise HTTPException(
            status_code=502,
            detail=f"{used_provider} returned an empty response."
        )

    await asyncio.to_thread(
        db.add_exchange,
        conversation_id,
        message,
        reply,
        used_provider,
        model
    )

    suggested = (
        []
        if action_result
        else await asyncio.to_thread(jarvis_actions.suggestions, message)
    )

    return {
        "provider": used_provider,
        "requested_provider": request.provider,
        "fallback": bool(notice),
        "notice": notice,
        "context": context_used,
        "model": model,
        "reply": reply,
        "conversation_id": conversation_id,
        "action_result": action_result,
        "suggested_actions": suggested,
    }


@app.get("/api/automations")
async def list_automations():
    items = await asyncio.to_thread(automations.list_automations)
    stats = await asyncio.to_thread(automations.stats)

    return {
        "automations": items,
        "engine_enabled": AUTOMATIONS_ENABLED,
        "stats": stats,
        "timezone": automations.local_timezone_label()
    }


@app.post("/api/automations", status_code=201)
async def create_automation(request: AutomationCreate):
    name = request.name.strip()
    prompt = request.prompt.strip()

    if not name:
        raise HTTPException(400, "Automation name is required.")

    if request.action == "chat" and not prompt:
        raise HTTPException(400, "A chat automation needs a prompt.")

    try:
        created = await asyncio.to_thread(
            automations.create_automation,
            name,
            request.action,
            prompt,
            request.provider,
            request.interval_minutes,
            request.authorized,
            request.enabled,
            request.schedule_type,
            request.time_of_day,
            request.days_of_week,
            request.run_at,
            request.target,
            request.then_automation_id,
            request.max_retries,
            request.notify_recovery,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    return created


@app.patch("/api/automations/{automation_id}")
async def update_automation(
    automation_id: str, request: AutomationUpdate
):
    changes = {
        key: value
        for key, value in request.model_dump().items()
        if value is not None
    }

    if "days_of_week" in changes:
        changes["days_of_week"] = ",".join(str(day) for day in changes["days_of_week"])

    if "name" in changes:
        changes["name"] = changes["name"].strip()

        if not changes["name"]:
            raise HTTPException(400, "Automation name is required.")

    try:
        updated = await asyncio.to_thread(
            automations.update_automation, automation_id, changes
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if updated is None:
        raise HTTPException(404, "Automation not found.")

    return updated


@app.delete("/api/automations/{automation_id}")
async def delete_automation(automation_id: str):
    deleted = await asyncio.to_thread(
        automations.delete_automation, automation_id
    )

    if not deleted:
        raise HTTPException(404, "Automation not found.")

    return {"deleted": True, "id": automation_id}


@app.get("/api/automations/{automation_id}/runs")
async def automation_runs(automation_id: str, limit: int = 10):
    existing = await asyncio.to_thread(
        automations.get_automation, automation_id
    )

    if existing is None:
        raise HTTPException(404, "Automation not found.")

    items = await asyncio.to_thread(
        automations.list_runs,
        automation_id,
        max(1, min(limit, 50)),
    )

    return {"runs": items}


@app.post("/api/automations/{automation_id}/run")
async def run_automation(automation_id: str):
    if not AUTOMATIONS_ENABLED:
        raise HTTPException(
            403, "Automation engine is disabled in the backend settings."
        )

    job = await asyncio.to_thread(
        automations.get_automation, automation_id
    )

    if job is None:
        raise HTTPException(404, "Automation not found.")

    if not job["authorized"]:
        raise HTTPException(403, "Automation is not authorized.")

    if automation_id in _running_jobs:
        raise HTTPException(409, "Automation is already running.")

    _running_jobs.add(automation_id)

    try:
        run = await _execute_job(job, "manual")
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    finally:
        _running_jobs.discard(automation_id)

    return {"run": run}


@app.post("/api/automations/{automation_id}/runs/{run_id}/retry")
async def retry_automation_run(automation_id: str, run_id: int):
    if not AUTOMATIONS_ENABLED:
        raise HTTPException(
            403, "Automation engine is disabled in the backend settings."
        )

    job = await asyncio.to_thread(
        automations.get_automation, automation_id
    )

    if job is None:
        raise HTTPException(404, "Automation not found.")

    if not job["authorized"]:
        raise HTTPException(403, "Automation is not authorized.")

    previous = await asyncio.to_thread(automations.get_run, run_id)

    if previous is None or previous["automation_id"] != automation_id:
        raise HTTPException(404, "Run not found.")

    if previous["status"] not in ("error", "skipped"):
        raise HTTPException(400, "Only failed or skipped runs can be retried.")

    run = await _run_authorized_job(job, "retry")

    return {"run": run}


# --------------------------------------------------------------- security


@app.get("/api/security")
async def security_overview():
    return await asyncio.to_thread(security.overview)


@app.post("/api/security/scan")
async def security_scan():
    if security.scan_lock.locked():
        raise HTTPException(status_code=409, detail="A scan is already running.")

    async with security.scan_lock:
        try:
            result = await security.run_quick_scan()
        except Exception:
            logger.exception("Security scan failed")
            raise HTTPException(status_code=500, detail="Security scan failed. See server log.")

    return result


@app.post("/api/security/portscan")
async def security_portscan(request: PortScanRequest):
    if security.scan_lock.locked():
        raise HTTPException(status_code=409, detail="A scan is already running.")

    async with security.scan_lock:
        try:
            return await security.run_port_scan(request.target, request.authorized)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error))
        except Exception:
            logger.exception("Port scan failed")
            raise HTTPException(status_code=500, detail="Port scan failed. See server log.")


@app.get("/api/security/findings")
async def security_findings(status: Literal["open", "dismissed", "resolved"] = "open"):
    return {"findings": await asyncio.to_thread(security.list_findings, status)}


@app.patch("/api/security/findings/{finding_id}")
async def security_finding_update(finding_id: int, request: FindingUpdate):
    finding = await asyncio.to_thread(security.update_finding, finding_id, request.status)

    if finding is None:
        raise HTTPException(status_code=404, detail="Finding not found.")

    return finding


@app.get("/api/security/devices")
async def security_devices():
    return {"devices": await asyncio.to_thread(security.list_devices)}


@app.patch("/api/security/devices/{mac}")
async def security_device_update(mac: str, request: DeviceUpdate):
    device = await asyncio.to_thread(
        security.update_device,
        mac,
        request.trusted,
        request.label,
        request.note,
        request.tags,
    )

    if device is None:
        raise HTTPException(status_code=404, detail="Device not found.")

    return device


@app.get("/api/security/runs")
async def security_runs(limit: int = 15):
    return {"runs": await asyncio.to_thread(security.list_runs, max(1, min(limit, 100)))}


# ---------------------------------------------------------------- trading


def _bad_request(error: Exception) -> HTTPException:
    return HTTPException(status_code=422, detail=str(error))


@app.get("/api/trading/orders")
async def trading_orders(limit: int = 20):
    return {"orders": await asyncio.to_thread(trading.list_orders, max(1, min(limit, 100)))}


@app.get("/api/trading/status")
async def trading_status():
    return await trading.status()


@app.post("/api/trading/mode")
async def trading_mode(request: ModeBody):
    try:
        return {"mode": trading.set_mode(request.mode, request.confirm)}
    except ValueError as error:
        raise _bad_request(error)


@app.post("/api/trading/test-connection")
async def trading_test_connection(request: TestConnectionBody):
    try:
        return await trading.test_connection(request.mode)
    except ValueError as error:
        raise _bad_request(error)


@app.post("/api/trading/kill")
async def trading_kill(request: KillBody):
    if request.engaged:
        trading.engage_kill("Engaged by user")
    elif request.confirm == "RELEASE":
        trading.release_kill()
    else:
        raise HTTPException(status_code=422, detail='Type "RELEASE" to release the kill switch.')

    return trading.get_kill()


@app.put("/api/trading/limits")
async def trading_limits(request: LimitsBody):
    try:
        return trading.set_limits(request.model_dump(exclude_none=True))
    except ValueError as error:
        raise _bad_request(error)


@app.get("/api/trading/watchlist")
async def trading_watchlist():
    return {"quotes": await trading.watchlist_quotes()}


@app.post("/api/trading/watchlist/{symbol}")
async def trading_watch_add(symbol: str):
    try:
        return await trading.add_watch(symbol)
    except ValueError as error:
        raise _bad_request(error)


@app.delete("/api/trading/watchlist/{symbol}")
async def trading_watch_remove(symbol: str):
    return {"symbols": await asyncio.to_thread(trading.remove_watch, symbol)}


@app.get("/api/trading/chart/{symbol}")
async def trading_chart(symbol: str, range: Literal["1mo", "3mo", "6mo", "1y", "2y"] = "6mo"):
    try:
        return await trading.chart(symbol, range)
    except ValueError as error:
        raise _bad_request(error)
    except marketdata.MarketDataError as error:
        raise HTTPException(status_code=502, detail=str(error))


@app.post("/api/trading/size")
async def trading_size(request: SizeBody):
    try:
        return await trading.suggest_order(request.symbol, request.side, request.atr_mult, request.reward_risk)
    except ValueError as error:
        raise _bad_request(error)
    except (marketdata.MarketDataError, trading.BrokerError) as error:
        raise HTTPException(status_code=502, detail=str(error))


@app.post("/api/trading/orders/preview")
async def trading_preview(request: OrderBody):
    return await trading.preview_order(request.model_dump(exclude={"confirm"}))


@app.post("/api/trading/orders")
async def trading_order(request: OrderBody):
    try:
        return await trading.submit_order(request.model_dump(exclude={"confirm"}), "manual", request.confirm)
    except ValueError as error:
        raise _bad_request(error)
    except trading.OrderRejected as error:
        raise HTTPException(status_code=422, detail="; ".join(error.reasons))


@app.post("/api/trading/positions/{symbol}/close")
async def trading_close(symbol: str):
    try:
        return await trading.close_position(symbol)
    except trading.OrderRejected as error:
        raise HTTPException(status_code=422, detail="; ".join(error.reasons))


@app.post("/api/trading/flatten")
async def trading_flatten():
    try:
        return await trading.flatten_all()
    except trading.OrderRejected as error:
        raise HTTPException(status_code=502, detail="; ".join(error.reasons))


@app.post("/api/trading/backtest")
async def trading_backtest(request: BacktestBody):
    try:
        return await trading.run_backtest(
            request.strategy, request.params, request.symbols, request.range,
            request.allow_short, request.cost_pct,
            request.market_filter, request.market_symbol, request.market_sma,
        )
    except ValueError as error:
        raise _bad_request(error)
    except marketdata.MarketDataError as error:
        raise HTTPException(status_code=502, detail=str(error))


@app.get("/api/trading/auto")
async def trading_auto():
    return {"auto": trading.auto_state(), "log": await asyncio.to_thread(trading.auto_log)}


@app.put("/api/trading/auto/config")
async def trading_auto_config(request: AutoConfigBody):
    try:
        return trading.set_auto_config(request.model_dump(exclude_none=True))
    except ValueError as error:
        raise _bad_request(error)


@app.get("/api/trading/auto/preview")
async def trading_auto_preview():
    try:
        return {"plans": await trading.auto_preview()}
    except trading.BrokerError as error:
        raise HTTPException(status_code=502, detail=str(error))


@app.post("/api/trading/auto/enable")
async def trading_auto_enable(request: AutoEnableBody):
    try:
        return trading.enable_auto(request.authorized, request.confirm)
    except ValueError as error:
        raise _bad_request(error)


@app.post("/api/trading/auto/disable")
async def trading_auto_disable():
    trading.disable_auto("user request")
    return trading.auto_state()


# --------------------------------------------------------------- QA scanner


@app.post("/api/qa/scans")
async def qa_start(request: QAScanBody):
    try:
        return await qa.start_scan(request.url, request.authorized, request.max_pages, request.check_external)
    except qa.ScanError as error:
        code = 409 if "already running" in str(error) else 422
        raise HTTPException(status_code=code, detail=str(error))


@app.get("/api/qa/scans")
async def qa_list():
    return {"scans": await asyncio.to_thread(qa.list_scans)}


@app.get("/api/qa/scans/{scan_id}")
async def qa_get(scan_id: str):
    scan = await asyncio.to_thread(qa.get_scan, scan_id)

    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found.")

    return scan


@app.post("/api/qa/scans/{scan_id}/cancel")
async def qa_cancel(scan_id: str):
    return {"cancelled": qa.cancel_scan(scan_id)}


@app.get("/api/qa/scans/{scan_id}/comparison")
async def qa_comparison(scan_id: str, previous: str | None = None):
    try:
        comparison = await asyncio.to_thread(qa.compare_scans, scan_id, previous)
    except qa.ScanError as error:
        raise HTTPException(status_code=422, detail=str(error))

    return {"comparison": comparison}


@app.delete("/api/qa/scans/{scan_id}")
async def qa_delete(scan_id: str):
    if not await asyncio.to_thread(qa.delete_scan, scan_id):
        raise HTTPException(status_code=404, detail="Scan not found or still running.")

    return {"deleted": True}


@app.post("/api/qa/scans/{scan_id}/ai-summary")
async def qa_ai_summary(scan_id: str, request: QASummaryBody):
    scan = await asyncio.to_thread(qa.get_scan, scan_id)

    if scan is None or not scan["report"]:
        raise HTTPException(status_code=404, detail="Finished scan not found.")

    try:
        text, model, used, notice = await _reply_with_fallback(
            request.provider, qa.summary_prompt(scan["report"])
        )
    except ProviderFailure as failure:
        info = failure.info
        logger.warning("QA summary failed: %s", info["detail"])
        raise HTTPException(status_code=503, detail=info["detail"]) from failure

    text = text.strip()[:6000]
    await asyncio.to_thread(qa.save_summary, scan_id, text)
    return {
        "summary": text,
        "model": model,
        "provider": used,
        "notice": notice,
    }


@app.get("/api/qa/scans/{scan_id}/report.{fmt}")
async def qa_report(scan_id: str, fmt: Literal["html", "md", "pdf"]):
    scan = await asyncio.to_thread(qa.get_scan, scan_id)

    if scan is None or not scan["report"]:
        raise HTTPException(status_code=404, detail="Finished scan not found.")

    if fmt == "pdf":
        body = await asyncio.to_thread(qa.to_pdf, scan)
        media = "application/pdf"
    elif fmt == "html":
        body = qa.to_html(scan)
        media = "text/html; charset=utf-8"
    else:
        body = qa.to_markdown(scan)
        media = "text/markdown; charset=utf-8"

    return Response(body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="qa-report-{scan_id}.{fmt}"'})
