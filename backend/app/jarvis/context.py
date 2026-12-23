"""Read-only retrieval layer: module state and recent actions for the prompt.

The context is compact, contains no credentials, file paths, IP addresses, or
message content, and is cached briefly so chat requests stay fast. Each module
remains the source of truth and stays responsible for its own operations.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone

logger = logging.getLogger("nexus.jarvis.context")


def local_when(value: str | None) -> str:
    if not value:
        return "unknown"

    try:
        moment = datetime.fromisoformat(value)

        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)

        return moment.astimezone().strftime("%a %d %b %H:%M")
    except (TypeError, ValueError):
        return str(value)[:40]


def format_live_context(
    data: dict,
    snapshot: dict | None = None,
    decisions: list[dict] | None = None,
) -> str:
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
            scan=local_when(security_data.get("last_scan_at")),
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
                f"{local_when(next_job.get('next_run_at'))}"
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
                when=local_when(latest_qa.get("finished_at")),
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

    if decisions:
        lines.append("")
        lines.append(
            "- Recent confirmed JARVIS actions (newest first; completed history, "
            "not a request to repeat them):"
        )

        for item in decisions[:5]:
            summary = " ".join(str(item.get("output") or "").split())[:140]
            lines.append(
                f"  - {local_when(item.get('created_at'))}: {item.get('title')} "
                f"[{item.get('action')}, {item.get('module') or 'system'}]"
                + (f" - {summary}" if summary else "")
            )

    return "\n".join(lines)


class LiveContextCache:
    """Builds the live context at most once per TTL window."""

    def __init__(
        self,
        *,
        load_data,
        load_snapshot=None,
        load_decisions=None,
        ttl_seconds: float = 60.0,
        snapshot_timeout: float = 2.0,
    ):
        self._load_data = load_data
        self._load_snapshot = load_snapshot
        self._load_decisions = load_decisions
        self.ttl_seconds = ttl_seconds
        self.snapshot_timeout = snapshot_timeout
        self._cache = {"at": 0.0, "text": ""}
        self._lock = asyncio.Lock()
        self.builds = 0
        self.hits = 0

    def invalidate(self) -> None:
        self._cache.update({"at": 0.0, "text": ""})

    async def text(self) -> str:
        now = time.monotonic()

        if self._cache["text"] and now - self._cache["at"] < self.ttl_seconds:
            self.hits += 1
            return self._cache["text"]

        async with self._lock:
            now = time.monotonic()

            if self._cache["text"] and now - self._cache["at"] < self.ttl_seconds:
                self.hits += 1
                return self._cache["text"]

            data = await self._load_data()
            snapshot = None

            if self._load_snapshot is not None:
                try:
                    snapshot = await asyncio.wait_for(
                        self._load_snapshot(), timeout=self.snapshot_timeout
                    )
                except Exception:
                    snapshot = None

            decisions = None

            if self._load_decisions is not None:
                try:
                    decisions = await self._load_decisions()
                except Exception:
                    decisions = None

            text = format_live_context(data, snapshot, decisions)
            self._cache.update({"at": time.monotonic(), "text": text})
            self.builds += 1
            return text


async def system_prompt_with_context(
    base_prompt: str,
    enabled: bool,
    live_context_text,
) -> tuple[str, bool]:
    if not enabled:
        return base_prompt, False

    try:
        context = await live_context_text()
    except Exception:
        logger.warning("Live context unavailable", exc_info=True)
        return base_prompt, False

    if not context:
        return base_prompt, False

    return f"{base_prompt}\n\n{context}", True
