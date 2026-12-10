"""Settings & swappable AI provider configuration endpoints."""

from __future__ import annotations

from fastapi import APIRouter

from app.config import IS_VERCEL
from app.database import db
from app.models import SettingsTestRequest, SettingsUpdateRequest
from app.providers.factory import get_provider_by_name

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _mask_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return "*" * len(k)
    return f"{k[:4]}...{k[-4:]}"


def _format_settings_response(raw: dict[str, str]) -> dict:
    gemini_key = raw.get("gemini_api_key", "")
    openai_key = raw.get("openai_api_key", "")
    return {
        "ai_provider": raw.get("ai_provider", "gemini"),
        "gemini_model": raw.get("gemini_model", "gemini-2.5-flash"),
        "openai_model": raw.get("openai_model", "gpt-4o-mini"),
        "preferred_language": raw.get("preferred_language", "auto"),
        "gemini_configured": bool(gemini_key.strip()),
        "openai_configured": bool(openai_key.strip()),
        "gemini_key_masked": _mask_key(gemini_key),
        "openai_key_masked": _mask_key(openai_key),
        "ephemeral_storage": IS_VERCEL,
    }


@router.get("")
def get_settings() -> dict:
    return _format_settings_response(db.get_settings())


@router.put("")
def update_settings(payload: SettingsUpdateRequest) -> dict:
    updates: dict[str, str] = {}
    if payload.ai_provider is not None:
        updates["ai_provider"] = payload.ai_provider
    # On ephemeral serverless hosts (Vercel), keep user API keys in their own browser rather than shared /tmp SQLite
    if not IS_VERCEL:
        if payload.gemini_api_key is not None:
            updates["gemini_api_key"] = payload.gemini_api_key.strip()
        if payload.openai_api_key is not None:
            updates["openai_api_key"] = payload.openai_api_key.strip()
    if payload.gemini_model is not None and payload.gemini_model.strip():
        updates["gemini_model"] = payload.gemini_model.strip()
    if payload.openai_model is not None and payload.openai_model.strip():
        updates["openai_model"] = payload.openai_model.strip()
    if payload.preferred_language is not None:
        updates["preferred_language"] = payload.preferred_language.strip() or "auto"

    saved = db.update_settings(updates)
    return _format_settings_response(saved)


@router.post("/test")
async def test_provider_connection(payload: SettingsTestRequest) -> dict:
    api_key = payload.api_key.strip() if payload.api_key and payload.api_key.strip() else None
    provider = get_provider_by_name(
        provider_name=payload.provider,
        api_key=api_key,
        model=payload.model,
        database=db,
    )
    ok, message = await provider.test_connection()
    return {"ok": ok, "provider": provider.name, "model": provider.model, "message": message}
