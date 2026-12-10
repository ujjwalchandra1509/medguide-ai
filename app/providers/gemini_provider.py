"""Google Gemini REST API provider (multimodal text, vision/PDF, and audio)."""

from __future__ import annotations

import base64
from typing import Any

import httpx

from app.providers.base import LLMProvider, ProviderError, clean_mime_type

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


class GeminiProvider(LLMProvider):
    """Calls Gemini generateContent REST API directly via httpx."""

    name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or "gemini-2.5-flash"

    def _ensure_key(self) -> None:
        if not self.api_key:
            raise ProviderError(
                "Gemini API key is not configured. Please add your Gemini API key in Settings.",
                status_code=400,
            )

    async def _post_generate(
        self,
        parts: list[dict[str, Any]],
        system_prompt: str = "",
        json_mode: bool = False,
        timeout_seconds: float = 60.0,
    ) -> str:
        self._ensure_key()
        url = f"{GEMINI_API_BASE}/{self.model}:generateContent"
        payload: dict[str, Any] = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.2},
        }
        if system_prompt.strip():
            payload["systemInstruction"] = {"parts": [{"text": system_prompt.strip()}]}
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }

        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(url, headers=headers, json=payload)
        except httpx.RequestError as exc:
            msg = str(exc).replace(self.api_key, "[REDACTED]") if self.api_key else str(exc)
            raise ProviderError(f"Network error contacting Gemini API: {msg}", status_code=502) from exc

        if resp.status_code >= 400:
            detail = self._extract_error_detail(resp)
            if self.api_key:
                detail = detail.replace(self.api_key, "[REDACTED]")
            raise ProviderError(
                f"Gemini API error ({resp.status_code}): {detail}",
                status_code=502 if resp.status_code >= 500 else 400,
            )

        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            block_reason = data.get("promptFeedback", {}).get("blockReason", "no candidates returned")
            raise ProviderError(f"Gemini returned no response ({block_reason}).", status_code=502)

        content_parts = candidates[0].get("content", {}).get("parts", [])
        text_chunks = [p.get("text", "") for p in content_parts if "text" in p]
        result = "".join(text_chunks).strip()
        if not result:
            raise ProviderError("Gemini returned an empty response.", status_code=502)
        return result

    @staticmethod
    def _extract_error_detail(resp: httpx.Response) -> str:
        try:
            err_json = resp.json()
            return err_json.get("error", {}).get("message") or resp.text[:300]
        except Exception:
            return resp.text[:300]

    async def generate_text(
        self,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        return await self._post_generate(
            parts=[{"text": prompt}],
            system_prompt=system_prompt,
            json_mode=json_mode,
        )

    async def analyze_document(
        self,
        file_bytes: bytes,
        mime_type: str,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        normalized_mime = clean_mime_type(mime_type, default="image/jpeg")
        b64 = base64.b64encode(file_bytes).decode("ascii")
        parts = [
            {"inlineData": {"mimeType": normalized_mime, "data": b64}},
            {"text": prompt},
        ]
        return await self._post_generate(
            parts=parts,
            system_prompt=system_prompt,
            json_mode=json_mode,
            timeout_seconds=90.0,
        )

    async def understand_audio(
        self,
        audio_bytes: bytes,
        mime_type: str,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        normalized_mime = clean_mime_type(mime_type, default="audio/webm")
        b64 = base64.b64encode(audio_bytes).decode("ascii")
        parts = [
            {"inlineData": {"mimeType": normalized_mime, "data": b64}},
            {"text": prompt},
        ]
        return await self._post_generate(
            parts=parts,
            system_prompt=system_prompt,
            json_mode=json_mode,
            timeout_seconds=90.0,
        )

    async def test_connection(self) -> tuple[bool, str]:
        try:
            reply = await self.generate_text("Reply with OK in two words or less.")
            return True, f"Connected to {self.model}: {reply}"
        except ProviderError as exc:
            return False, exc.message
