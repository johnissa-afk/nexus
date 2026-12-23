"""Run a previewed, confirmed JARVIS action through its owning module.

The registry and preview only describe what JARVIS may ask for. This module
dispatches an already-confirmed preview to the handler registered by the app,
records the outcome in durable decision memory, and sends the same local
notification the app always sent. Handlers remain responsible for the module's
own safety checks; nothing here bypasses them.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from . import memory

logger = logging.getLogger("nexus.jarvis.execution")


class UnknownActionError(LookupError):
    """The preview named an action with no registered handler."""


def _record(preview: dict, output: str) -> None:
    try:
        memory.record_decision(
            action=preview["action"],
            title=preview.get("title") or preview["action"],
            output=output,
            module=preview.get("module") or "system",
        )
    except Exception:
        # History is useful but must never turn a completed action into a failure.
        logger.warning("Could not record JARVIS decision", exc_info=True)


async def execute(
    preview: dict,
    handlers: dict[str, Callable[[dict], Awaitable[str]]],
    notify: Callable[..., object] | None = None,
) -> dict:
    """Execute a confirmed preview and remember that it ran."""
    action = preview["action"]
    handler = handlers.get(action)

    if handler is None:
        raise UnknownActionError("That action is not allowlisted.")

    output = str(await handler(preview) or "")

    if notify is not None:
        await asyncio.to_thread(
            notify,
            f"JARVIS action: {preview['title']}",
            " ".join(output.split())[:200],
            preview.get("module") or "system",
        )

    await asyncio.to_thread(_record, preview, output)

    return {
        "action": action,
        "automation_id": preview.get("automation_id"),
        "title": preview["title"],
        "output": output,
        "module": preview.get("module") or "system",
    }
