"""Settings & swappable AI provider configuration endpoints."""

from __future__ import annotations

from pathlib import Path
from fastapi import APIRouter, Depends

from app.models import SettingsTestRequest, SettingsUpdateRequest
from app.providers.factory import get_provider_by_name
from app.dependencies import get_user_database
from app.config import FEATHERLESS_API_KEY, GNANI_API_KEY, PRUNE_API_KEY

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
        "ai_provider": raw.get("ai_provider", "auto"),
        "gemini_model": raw.get("gemini_model", "gemini-2.5-flash"),
        "openai_model": raw.get("openai_model", "gpt-4o-mini"),
        "preferred_language": raw.get("preferred_language", "auto"),
        "gemini_configured": bool(gemini_key.strip()),
        "openai_configured": bool(openai_key.strip()),
        "gemini_key_masked": _mask_key(gemini_key),
        "openai_key_masked": _mask_key(openai_key),
        "ephemeral_storage": False,
        "prune_configured": bool(PRUNE_API_KEY),
        "featherless_configured": bool(FEATHERLESS_API_KEY),
        "gnani_token_present": bool(GNANI_API_KEY),
        "gnani_configured": bool(GNANI_API_KEY),
        "available_providers": ["auto", "gemini", "openai"] + (["prune"] if PRUNE_API_KEY else []) + (["featherless"] if FEATHERLESS_API_KEY else []),
    }


@router.get("")
def get_settings(database=Depends(get_user_database)) -> dict:
    return _format_settings_response(database.get_settings())


@router.put("")
def update_settings(payload: SettingsUpdateRequest, database=Depends(get_user_database)) -> dict:
    updates: dict[str, str] = {}
    if payload.ai_provider is not None:
        updates["ai_provider"] = payload.ai_provider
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

    saved = database.update_settings(updates)
    return _format_settings_response(saved)


@router.post("/test")
async def test_provider_connection(payload: SettingsTestRequest, database=Depends(get_user_database)) -> dict:
    api_key = payload.api_key.strip() if payload.api_key and payload.api_key.strip() else None
    provider = get_provider_by_name(
        provider_name=payload.provider,
        api_key=api_key,
        model=payload.model,
        database=database,
    )
    ok, message = await provider.test_connection()
    return {"ok": ok, "provider": provider.name, "model": provider.model, "message": message}
