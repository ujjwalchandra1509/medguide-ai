"""Multilingual voice & text assistant chat endpoints."""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from app.database import db
from app.models import ChatRequest
from app.providers.factory import get_provider_for_request
from app.services.agent_service import process_chat_turn, process_voice_turn

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.get("/history")
def get_chat_history(limit: int = 30) -> dict:
    return {"messages": db.list_chat_messages(limit=limit)}


@router.delete("/history")
def clear_chat_history() -> dict:
    db.clear_chat_messages()
    return {"ok": True}


@router.post("/message")
async def send_text_message(payload: ChatRequest, request: Request) -> dict:
    if not payload.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty.")
    provider = get_provider_for_request(request, db)
    return await process_chat_turn(
        provider=provider,
        message=payload.message,
        latitude=payload.latitude,
        longitude=payload.longitude,
        preferred_language=payload.preferred_language,
        database=db,
    )


@router.post("/voice")
async def send_voice_message(
    request: Request,
    audio: UploadFile = File(...),
    latitude: float | None = Form(default=None),
    longitude: float | None = Form(default=None),
    preferred_language: str = Form(default="auto"),
) -> dict:
    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Audio recording is empty.")
    if len(audio_bytes) > 20 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Audio recording exceeds 20 MB limit.")

    mime_type = audio.content_type or "audio/webm"
    provider = get_provider_for_request(request, db)
    return await process_voice_turn(
        provider=provider,
        audio_bytes=audio_bytes,
        mime_type=mime_type,
        latitude=latitude,
        longitude=longitude,
        preferred_language=preferred_language,
        database=db,
    )
