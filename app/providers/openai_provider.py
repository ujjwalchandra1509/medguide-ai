"""OpenAI (ChatGPT) REST API provider (ready when user switches from Gemini)."""

from __future__ import annotations

import base64
import io
from typing import Any

import httpx
from pypdf import PdfReader

from app.providers.base import LLMProvider, ProviderError, clean_mime_type

OPENAI_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENAI_TRANSCRIBE_URL = "https://api.openai.com/v1/audio/transcriptions"


class OpenAIProvider(LLMProvider):
    """Calls OpenAI-compatible (OpenRouter) Chat Completions & Transcription REST APIs."""

    name = "openai"

    def __init__(self, api_key: str, model: str = "openrouter/free", base_url: str = OPENAI_CHAT_URL, provider_name: str = "openai", extra_headers: dict[str, str] | None = None) -> None:
        self.api_key = api_key.strip()
        self.model = model.strip() or "openrouter/free"
        self.base_url = base_url.rstrip("/")
        self.name = provider_name
        self.extra_headers = extra_headers or {}

    def _ensure_key(self) -> None:
        if not self.api_key:
            raise ProviderError(
                "OpenRouter API key is not configured. Set OPENAI_API_KEY in the server .env file and restart the app.",
                status_code=400,
            )

    async def _post_chat(
        self,
        messages: list[dict[str, Any]],
        json_mode: bool = False,
        timeout_seconds: float = 60.0,
    ) -> str:
        self._ensure_key()
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            **self.extra_headers,
        }
        try:
            async with httpx.AsyncClient(timeout=timeout_seconds) as client:
                resp = await client.post(self.base_url, headers=headers, json=payload)
        except httpx.RequestError as exc:
            msg = str(exc).replace(self.api_key, "[REDACTED]") if self.api_key else str(exc)
            raise ProviderError(f"Network error contacting OpenAI API: {msg}", status_code=502) from exc

        if resp.status_code >= 400:
            detail = self._extract_error_detail(resp)
            if self.api_key:
                detail = detail.replace(self.api_key, "[REDACTED]")
            raise ProviderError(
                f"OpenAI API error ({resp.status_code}): {detail}",
                status_code=502 if resp.status_code >= 500 else 400,
            )

        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise ProviderError("OpenAI returned no choices.", status_code=502)
        content = (choices[0].get("message", {}).get("content") or "").strip()
        if not content:
            raise ProviderError("OpenAI returned an empty response.", status_code=502)
        return content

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
        messages: list[dict[str, Any]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append({"role": "user", "content": prompt})
        return await self._post_chat(messages, json_mode=json_mode)

    async def analyze_document(
        self,
        file_bytes: bytes,
        mime_type: str,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        normalized_mime = clean_mime_type(mime_type, default="image/jpeg")
        if normalized_mime == "application/pdf":
            reader = PdfReader(io.BytesIO(file_bytes))
            extracted = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
            if not extracted:
                raise ProviderError(
                    "This PDF appears to be a scanned image with no selectable text. "
                    "Please upload an image (PNG/JPG) or switch to Gemini for native PDF vision.",
                    status_code=400,
                )
            return await self.generate_text(
                prompt=f"{prompt}\n\nPrescription PDF Text:\n{extracted}",
                system_prompt=system_prompt,
                json_mode=json_mode,
            )

        b64 = base64.b64encode(file_bytes).decode("ascii")
        messages: list[dict[str, Any]] = []
        if system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{normalized_mime};base64,{b64}"},
                    },
                ],
            }
        )
        return await self._post_chat(messages, json_mode=json_mode, timeout_seconds=90.0)

    async def understand_audio(
        self,
        audio_bytes: bytes,
        mime_type: str,
        prompt: str,
        system_prompt: str = "",
        json_mode: bool = False,
    ) -> str:
        if self.name in {"prune", "featherless"}:
            raise ProviderError(
                f"{self.name.title()} is configured for text generation. Select Gemini/OpenAI for voice until GNANI Voice credentials are configured.",
                status_code=400,
            )
        self._ensure_key()
        normalized_mime = clean_mime_type(mime_type, default="audio/webm")
        ext_map = {
            "audio/webm": "webm",
            "audio/ogg": "ogg",
            "audio/wav": "wav",
            "audio/x-wav": "wav",
            "audio/mpeg": "mp3",
            "audio/mp4": "mp4",
        }
        ext = ext_map.get(normalized_mime, "webm")

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    self.base_url.rsplit("/chat/completions", 1)[0] + "/audio/transcriptions",
                    headers={"Authorization": f"Bearer {self.api_key}", **self.extra_headers},
                    files={"file": (f"voice.{ext}", audio_bytes, normalized_mime)},
                    data={"model": "whisper-1", "response_format": "verbose_json"},
                )
        except httpx.RequestError as exc:
            msg = str(exc).replace(self.api_key, "[REDACTED]") if self.api_key else str(exc)
            raise ProviderError(f"Network error contacting OpenAI Whisper API: {msg}", status_code=502) from exc

        if resp.status_code >= 400:
            detail = self._extract_error_detail(resp)
            if self.api_key:
                detail = detail.replace(self.api_key, "[REDACTED]")
            raise ProviderError(f"OpenAI transcription error ({resp.status_code}): {detail}", status_code=400)

        t_data = resp.json()
        transcript = (t_data.get("text") or "").strip()
        detected_lang = t_data.get("language") or "unknown"
        if not transcript:
            raise ProviderError("Could not detect speech in the audio recording.", status_code=400)

        combined_prompt = (
            f"User voice transcript (detected language: {detected_lang}):\n"
            f"\"{transcript}\"\n\n"
            f"{prompt}"
        )
        return await self.generate_text(
            prompt=combined_prompt,
            system_prompt=system_prompt,
            json_mode=json_mode,
        )

    async def test_connection(self) -> tuple[bool, str]:
        try:
            reply = await self.generate_text("Reply with OK in two words or less.")
            return True, f"Connected to {self.model}: {reply}"
        except ProviderError as exc:
            return False, exc.message
