"""Resolve the server-configured OpenRouter Meta Llama provider."""

from __future__ import annotations

from fastapi import Request

from app.config import DEFAULT_OPENAI_MODEL, ENV_OPENAI_API_KEY
from app.database import Database, db as default_db
from app.providers.base import LLMProvider, ProviderError
from app.providers.openai_provider import OpenAIProvider


def get_provider_by_name(
    provider_name: str = "openai",
    api_key: str | None = None,
    model: str | None = None,
    database: Database = default_db,
) -> LLMProvider:
    """Build the single supported AI provider using server credentials."""
    if provider_name.strip().lower() not in {"openai", "auto"}:
        raise ProviderError("MedGuide is configured to use OpenRouter Meta Llama.", status_code=400)
    settings = database.get_settings()
    key = ENV_OPENAI_API_KEY or api_key or settings.get("openai_api_key", "")
    model_name = DEFAULT_OPENAI_MODEL or model or settings.get("openai_model", "")
    return OpenAIProvider(api_key=key, model=model_name)


def get_active_provider(database: Database = default_db) -> LLMProvider:
    """Return the server-configured OpenRouter Meta Llama provider."""
    return get_provider_by_name("openai", database=database)


def get_provider_for_request(request: Request, database: Database = default_db) -> LLMProvider:
    """Use the server provider for every feature; clients cannot override credentials or model."""
    return get_active_provider(database)
