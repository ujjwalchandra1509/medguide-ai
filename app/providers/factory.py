"""Factory to resolve the active AI provider from request headers or saved settings."""

from __future__ import annotations

from fastapi import Request

from app.config import DEFAULT_GEMINI_MODEL, DEFAULT_OPENAI_MODEL, FEATHERLESS_API_KEY, PRUNE_API_KEY, PUBLIC_APP_URL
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

    if name in {"openai", "prune", "featherless"}:
        if name == "prune":
            if not PRUNE_API_KEY:
                raise ProviderError("Set PRUNE_API_KEY on the server to use Prune Gateway.", status_code=503)
            model_name = model or settings.get("openai_model") or DEFAULT_OPENAI_MODEL
            headers = {"X-Prune-Feature-Id": "medguide-health-assistant"}
            customer_id = getattr(getattr(database, "user", None), "user_id", None)
            if customer_id:
                headers["X-Prune-Customer-Id"] = customer_id
            return OpenAIProvider(PRUNE_API_KEY, model_name, "https://api.withprune.com/v1/chat/completions", "prune", headers)
        if name == "featherless":
            if not FEATHERLESS_API_KEY:
                raise ProviderError("Set FEATHERLESS_API_KEY on the server to use Featherless.", status_code=503)
            model_name = model or settings.get("featherless_model") or "Qwen/Qwen2.5-7B-Instruct"
            attribution = {"X-Title": "MedGuide AI"}
            if PUBLIC_APP_URL:
                attribution["HTTP-Referer"] = PUBLIC_APP_URL
            return OpenAIProvider(FEATHERLESS_API_KEY, model_name, "https://api.featherless.ai/v1/chat/completions", "featherless", attribution)
        key = api_key if api_key is not None else settings.get("openai_api_key", "")
        mdl = model or settings.get("openai_model") or DEFAULT_OPENAI_MODEL
        return OpenAIProvider(api_key=key, model=mdl)

    raise ProviderError(f"Unsupported AI provider: {provider_name}", status_code=400)


def get_active_provider(database: Database = default_db) -> LLMProvider:
    """Return the currently active provider (defaults to Gemini)."""
    settings = database.get_settings()
    active_name = settings.get("ai_provider", "auto").strip().lower() or "auto"
    active_name = {"auto": "prune" if PRUNE_API_KEY else ("featherless" if FEATHERLESS_API_KEY else "gemini")}.get(active_name, active_name)
    return get_provider_by_name(active_name, database=database)


def get_provider_for_request(
    request: Request,
    database: Database = default_db,
) -> LLMProvider:
    """Resolve provider from per-user request headers first, falling back to saved settings."""
    header_provider = (request.headers.get("X-AI-Provider") or "").strip().lower()
    header_key = (request.headers.get("X-AI-API-Key") or "").strip()
    header_model = (request.headers.get("X-AI-Model") or "").strip() or None

    if header_key:
        provider_name = header_provider or database.get_settings().get("ai_provider", "auto")
        provider_name = {"auto": "prune" if PRUNE_API_KEY else ("featherless" if FEATHERLESS_API_KEY else "gemini")}.get(provider_name, provider_name)
        return get_provider_by_name(
            provider_name=provider_name,
            api_key=header_key,
            model=header_model,
            database=database,
        )

    if header_provider:
        return get_provider_by_name(
            provider_name=header_provider,
            model=header_model,
            database=database,
        )

    user_settings = database.get_settings()
    active_name = user_settings.get("ai_provider", "auto").strip().lower() or "auto"
    active_name = {"auto": "prune" if PRUNE_API_KEY else ("featherless" if FEATHERLESS_API_KEY else "gemini")}.get(active_name, active_name)
    return get_provider_by_name(active_name, database=database)
