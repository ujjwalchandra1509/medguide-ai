"""Factory to resolve the active AI provider from saved settings."""

from __future__ import annotations

from app.config import DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL
from app.database import Database, db as default_db
from app.providers.base import LLMProvider, ProviderError
from app.providers.gemini_provider import GeminiProvider
from app.providers.openai_provider import OpenAIProvider


def get_provider_by_name(
    provider_name: str,
    api_key: str | None = None,
    model: str | None = None,
    database: Database = default_db,
) -> LLMProvider:
    """Instantiate a specific provider using optional overrides or saved settings."""
    settings = database.get_settings()
    name = (provider_name or "gemini").strip().lower()

    if name == "gemini":
        key = api_key if api_key is not None else settings.get("gemini_api_key", "")
        mdl = model or settings.get("gemini_model") or DEFAULT_GEMINI_MODEL
        return GeminiProvider(api_key=key, model=mdl)

    if name == "openai":
        key = api_key if api_key is not None else settings.get("openai_api_key", "")
        mdl = model or settings.get("openai_model") or DEFAULT_OPENAI_MODEL
        return OpenAIProvider(api_key=key, model=mdl)

    raise ProviderError(f"Unsupported AI provider: {provider_name}", status_code=400)


def get_active_provider(database: Database = default_db) -> LLMProvider:
    """Return the currently active provider (defaults to Gemini)."""
    settings = database.get_settings()
    active_name = settings.get("ai_provider", "gemini").strip().lower() or "gemini"
    return get_provider_by_name(active_name, database=database)
