"""Conversation history routes."""

import asyncio

from fastapi import APIRouter, HTTPException

from .. import db

router = APIRouter(tags=["conversations"])


@router.get("/api/conversations")
async def conversations():
    items = await asyncio.to_thread(db.list_conversations)
    return {"conversations": items}


@router.get("/api/conversations/{conversation_id}")
async def conversation(conversation_id: str):
    data = await asyncio.to_thread(
        db.get_conversation, conversation_id
    )

    if data is None:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        )

    return data


@router.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    deleted = await asyncio.to_thread(
        db.delete_conversation, conversation_id
    )

    if not deleted:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        )

    return {"deleted": True, "id": conversation_id}
