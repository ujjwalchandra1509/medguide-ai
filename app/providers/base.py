"""Base classes and shared utilities for AI providers."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any


class ProviderError(Exception):
    """Raised when an AI provider call fails or is misconfigured."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def clean_mime_type(mime_type: str, default: str = "application/octet-stream") -> str:
    """Strip parameters such as ';codecs=opus' from a MIME type string."""
    if not mime_type:
        return default
    return mime_type.split(";", 1)[0].strip().lower() or default


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse JSON from a model response, handling optional markdown code fences."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
        return {"result": parsed}
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", text)
        if match:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
            return {"result": parsed}
        raise ValueError(f"Model response was not valid JSON: {raw_text[:200]}")


class LLMProvider(ABC):
    """Common interface implemented by Gemini and OpenAI providers."""

    name: str
    model: str

    @abstractmethod
    async def generate_text(
        self,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        """Generate a text (or JSON) response from a text prompt."""

    @abstractmethod
    async def analyze_document(
        self,
        file_bytes: bytes,
        mime_type: str,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        """Analyze an image or PDF document (e.g., doctor's prescription)."""

    @abstractmethod
    async def understand_audio(
        self,
        audio_bytes: bytes,
        mime_type: str,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        """Transcribe/understand multilingual spoken audio and respond."""

    @abstractmethod
    async def test_connection(self) -> tuple[bool, str]:
        """Verify that the configured API key and model work."""
