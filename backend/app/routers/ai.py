"""AI provider status, live probe, and JARVIS chat routes."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .. import db, providers
from ..jarvis import actions as jarvis_actions


class ChatRequest(BaseModel):
    provider: Literal["openai", "ollama", "gemini"] = "ollama"
    message: str = Field(min_length=1, max_length=12000)
    conversation_id: str | None = Field(default=None, max_length=64)
    # Optional confirmed action. The preview endpoint returns the exact phrase.
    action: str | None = Field(default=None, max_length=40)
    automation_id: str | None = Field(default=None, max_length=64)
    target: str | None = Field(default=None, max_length=500)
    confirm: str | None = Field(default=None, max_length=40)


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


def create_router(
    status_payload: Callable[..., Awaitable[dict]],
    reply_with_fallback: Callable[
        [str, list[dict]], Awaitable[tuple[str, str, str, str | None]]
    ],
    system_prompt_with_context: Callable[[], Awaitable[tuple[str, bool]]],
    execute_action: Callable[[dict], Awaitable[dict]],
    history_limit: int,
) -> APIRouter:
    """Build the AI router around the app's provider and JARVIS callbacks."""
    router = APIRouter(tags=["ai"])

    @router.get("/api/ai/status")
    async def ai_status():
        return await status_payload()

    @router.post("/api/ai/probe")
    async def ai_probe():
        """Force a live check of every engine (used by the REFRESH STATUS button)."""
        return await status_payload(force=True)

    @router.post("/api/ai/chat")
    async def ai_chat(request: ChatRequest):
        started = time.perf_counter()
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
            db.get_recent_messages, conversation_id, history_limit
        )

        context_started = time.perf_counter()
        system_prompt, context_used = await system_prompt_with_context()
        context_ms = round((time.perf_counter() - context_started) * 1000, 1)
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

            action_result = await execute_action(preview)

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

        reply_started = time.perf_counter()

        try:
            reply, model, used_provider, notice = await reply_with_fallback(
                request.provider, conversation
            )
        except providers.ProviderFailure as failure:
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

        reply_ms = round((time.perf_counter() - reply_started) * 1000, 1)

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
            "timings_ms": {
                "context": context_ms,
                "reply": reply_ms,
                "total": round((time.perf_counter() - started) * 1000, 1),
            },
        }

    return router
