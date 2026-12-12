"""Unified multilingual voice & text medical assistant orchestrator."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from app.database import Database, db as default_db
from app.config import GNANI_API_KEY, GNANI_STT_URL
from app.providers.base import ProviderError
from app.providers.base import LLMProvider, extract_json_object
from app.services.locations_service import find_nearby_places
from app.services.records_service import build_patient_context_text

AGENT_SYSTEM_PROMPT = """You are MedGuide AI, a fast, multilingual personal prescription, disease, and care assistant.
Your core mission is to help patients who may have forgotten what their doctor told them:
1. Clarifying their doctor's prescription—exact medicine name, dosage, timing, meal instructions (before/after food), and duration.
2. Explaining diseases, diagnoses, and symptoms in simple, reassuring language with practical precautions.
3. Identifying when they need nearby clinics, hospitals, or pharmacies.
4. Understanding ANY spoken or written language and replying concisely in the SAME language the user used.

Return ONLY valid JSON matching this schema:
{
  "detected_language": "BCP-47 tag (e.g., en-US, hi-IN, ta-IN, bn-IN, es-ES, fr-FR, ar-SA, zh-CN)",
  "language_name": "Human-readable language name",
  "transcript": "Exact text/transcription of what the user asked",
  "intent": "schedule | symptom_advice | nearby_places | general_health",
  "needs_nearby_places": false,
  "place_categories": ["clinic", "hospital", "pharmacy"],
  "reply_text": "Helpful, clear, warm response in the SAME language as the user's input",
  "safety_notice": "Optional brief safety note in the user's language if giving symptom advice"
}

Rules:
- For medicine timing questions, cite the exact medicine names, dosages, scheduled times, and meal instructions from TODAY'S SCHEDULE and ACTIVE PRESCRIBED MEDICATIONS.
- For symptom questions, explicitly connect relevant items from RELEVANT PREVIOUS MEDICAL RECORDS and check for allergies/active meds. Never diagnose definitively.
- Set "needs_nearby_places": true whenever the user asks for nearby clinics, hospitals, doctors, pharmacies, medical stores, or emergency care—OR if symptoms sound urgent and care nearby is helpful.
- Keep "reply_text" concise enough to sound natural when read aloud by voice TTS, while remaining complete and accurate."""


async def _enrich_with_nearby_places(
    provider: LLMProvider,
    parsed: dict[str, Any],
    latitude: float | None,
    longitude: float | None,
    preferred_language: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Fetch real OSM nearby clinics/hospitals/pharmacies and weave into the reply."""
    needs_places = bool(parsed.get("needs_nearby_places"))
    if not needs_places:
        return parsed, []

    if latitude is None or longitude is None:
        lang = parsed.get("detected_language") or "en-US"
        if preferred_language and preferred_language != "auto":
            lang = preferred_language
        no_gps_prompt = (
            f"Translate or write a short polite 1-sentence note in language '{lang}' telling the user: "
            "'Please enable location access or enter your city/area in the Nearby Care tab so I can look up clinics, hospitals, and medicine stores near you.'"
        )
        try:
            note = await provider.generate_text(no_gps_prompt)
            parsed["reply_text"] = f"{parsed.get('reply_text', '').strip()}\n\n{note.strip()}".strip()
        except Exception:
            pass
        return parsed, []

    cats = tuple(
        c
        for c in (parsed.get("place_categories") or ["clinic", "hospital", "pharmacy"])
        if c in ("clinic", "hospital", "pharmacy")
    ) or ("clinic", "hospital", "pharmacy")

    try:
        nearby = await find_nearby_places(
            latitude=latitude,
            longitude=longitude,
            radius_meters=4000,
            categories=cats,
            limit=12,
        )
        places = nearby["places"]
    except Exception:
        return parsed, []

    if not places:
        return parsed, []

    top_summary_lines = []
    for p in places[:6]:
        top_summary_lines.append(
            f"- {p['name']} ({p['category']}) — {p['distance_km']} km away"
            + (f", {p['address']}" if p["address"] else "")
            + (f", hours: {p['opening_hours']}" if p["opening_hours"] else "")
        )

    lang = parsed.get("detected_language") or "en-US"
    if preferred_language and preferred_language != "auto":
        lang = preferred_language

    weave_prompt = (
        f"Current reply:\n{parsed.get('reply_text', '')}\n\n"
        f"Real nearby places found via OpenStreetMap:\n" + "\n".join(top_summary_lines) + "\n\n"
        f"Rewrite/update the reply in language '{lang}' so it naturally includes the closest clinic/hospital/medicine store names and distances. "
        "Return ONLY the updated reply text."
    )
    try:
        updated_reply = await provider.generate_text(weave_prompt)
        if updated_reply.strip():
            parsed["reply_text"] = updated_reply.strip()
    except Exception:
        parsed["reply_text"] = (
            f"{parsed.get('reply_text', '').strip()}\n\nNearby:\n" + "\n".join(top_summary_lines[:4])
        ).strip()

    return parsed, places


async def process_chat_turn(
    provider: LLMProvider,
    message: str,
    latitude: float | None = None,
    longitude: float | None = None,
    preferred_language: str = "auto",
    database: Database = default_db,
) -> dict[str, Any]:
    """Handle a text chat message from the user."""
    context_text, _ = build_patient_context_text(message, database=database)
    recent_history = database.list_chat_messages(limit=8)
    history_lines = [f"{m['role'].upper()}: {m['content']}" for m in recent_history]

    lang_instruction = (
        "Detect the user's language and reply in that exact language."
        if not preferred_language or preferred_language == "auto"
        else f"Reply in language '{preferred_language}'."
    )

    prompt = (
        f"Current local date and time: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"User GPS coordinates available: {'Yes' if (latitude is not None and longitude is not None) else 'No'}\n"
        f"{lang_instruction}\n\n"
        f"{context_text}\n\n"
        f"=== RECENT CONVERSATION ===\n"
        + ("\n".join(history_lines) if history_lines else "None")
        + f"\n\n=== USER MESSAGE ===\n{message.strip()}"
    )

    raw = await provider.generate_text(
        prompt=prompt,
        system_prompt=AGENT_SYSTEM_PROMPT,
        json_mode=True,
    )
    parsed = extract_json_object(raw)
    parsed.setdefault("transcript", message.strip())
    parsed, places = await _enrich_with_nearby_places(
        provider, parsed, latitude, longitude, preferred_language
    )

    lang_code = str(parsed.get("detected_language") or "en-US")
    reply_text = str(parsed.get("reply_text") or "").strip()

    database.add_chat_message(
        role="user",
        content=message.strip(),
        language_code=lang_code,
        provider=provider.name,
    )
    assistant_msg = database.add_chat_message(
        role="assistant",
        content=reply_text,
        language_code=lang_code,
        provider=provider.name,
        metadata={
            "intent": parsed.get("intent", "general_health"),
            "language_name": parsed.get("language_name", ""),
            "nearby_places": places[:6],
        },
    )

    return {
        "transcript": message.strip(),
        "detected_language": lang_code,
        "language_name": parsed.get("language_name", ""),
        "intent": parsed.get("intent", "general_health"),
        "reply_text": reply_text,
        "safety_notice": parsed.get("safety_notice", ""),
        "nearby_places": places,
        "provider": provider.name,
        "model": provider.model,
        "message": assistant_msg,
    }


async def process_voice_turn(
    provider: LLMProvider,
    audio_bytes: bytes,
    mime_type: str,
    latitude: float | None = None,
    longitude: float | None = None,
    preferred_language: str = "auto",
    database: Database = default_db,
) -> dict[str, Any]:
    """Listen to multilingual voice audio, transcribe/understand it, and reply in the same language."""
    transcript: str | None = None
    detected_language: str | None = None
    if GNANI_API_KEY:
        gnani_audio = {
            "audio/ogg": ("voice.ogg", "audio/ogg"),
            "audio/ogg;codecs=opus": ("voice.ogg", "audio/ogg"),
            "audio/mp4": ("voice.m4a", "audio/mp4"),
            "audio/aac": ("voice.aac", "audio/aac"),
            "audio/mpeg": ("voice.mp3", "audio/mpeg"),
            "audio/wav": ("voice.wav", "audio/wav"),
            "audio/x-wav": ("voice.wav", "audio/wav"),
            "audio/flac": ("voice.flac", "audio/flac"),
        }
        upload_name, upload_mime = gnani_audio.get(mime_type.lower(), ("", ""))
        if not upload_name:
            raise ProviderError(
                "GNANI accepts OGG, M4A, AAC, MP3, WAV, and FLAC. This browser recorded an unsupported format; please try a browser that supports OGG audio.",
                status_code=400,
            )
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(
                    GNANI_STT_URL,
                    headers={"X-API-Key-ID": GNANI_API_KEY},
                    files={"audio_file": (upload_name, audio_bytes, upload_mime)},
                    data={"model": "prisma-v3.0", "language_code": "indic-auto", "format": "codemix"},
                )
        except httpx.RequestError as exc:
            raise ProviderError(f"Could not reach GNANI speech recognition: {exc}", status_code=502) from exc
        if response.status_code >= 400:
            detail = response.text[:500].replace(GNANI_API_KEY, "[REDACTED]")
            raise ProviderError(f"GNANI speech recognition failed ({response.status_code}): {detail}", status_code=502)
        result = response.json()
        transcript = str(result.get("transcript") or "").strip()
        detected_language = str(result.get("detected_language_code") or "").strip() or None
        if not transcript:
            raise ProviderError("GNANI could not detect speech in this recording. Please try again.", status_code=400)

    context_text, _ = build_patient_context_text("", database=database)
    recent_history = database.list_chat_messages(limit=6)
    history_lines = [f"{m['role'].upper()}: {m['content']}" for m in recent_history]

    lang_instruction = (
        "Listen carefully to the audio in ANY language (including mixed languages like Hinglish). "
        "Set detected_language to its BCP-47 tag and reply in that exact language."
        if not preferred_language or preferred_language == "auto"
        else f"Transcribe the audio and reply in language '{preferred_language}'."
    )

    prompt = (
        f"Current local date and time: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"User GPS coordinates available: {'Yes' if (latitude is not None and longitude is not None) else 'No'}\n"
        f"{lang_instruction}\n\n"
        f"{context_text}\n\n"
        f"=== RECENT CONVERSATION ===\n"
        + ("\n".join(history_lines) if history_lines else "None")
        + (
            f"\n\nThe user's voice was transcribed by GNANI as ({detected_language or 'language auto-detected'}):\n{transcript}\n"
            "Use this exact transcript in the 'transcript' field, then answer it in 'reply_text'."
            if transcript
            else "\n\nTranscribe the user's voice recording into 'transcript' and answer it in 'reply_text' following the JSON schema."
        )
    )

    if transcript:
        raw = await provider.generate_text(
            prompt=prompt,
            system_prompt=AGENT_SYSTEM_PROMPT,
            json_mode=True,
        )
    else:
        raw = await provider.understand_audio(
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            prompt=prompt,
            system_prompt=AGENT_SYSTEM_PROMPT,
            json_mode=True,
        )
    parsed = extract_json_object(raw)
    transcript = transcript or str(parsed.get("transcript") or "").strip() or "[Voice message]"
    if detected_language and not parsed.get("detected_language"):
        parsed["detected_language"] = detected_language
    parsed, places = await _enrich_with_nearby_places(
        provider, parsed, latitude, longitude, preferred_language
    )

    lang_code = str(parsed.get("detected_language") or "en-US")
    reply_text = str(parsed.get("reply_text") or "").strip()

    database.add_chat_message(
        role="user",
        content=transcript,
        language_code=lang_code,
        provider=provider.name,
        metadata={"input_mode": "voice"},
    )
    assistant_msg = database.add_chat_message(
        role="assistant",
        content=reply_text,
        language_code=lang_code,
        provider=provider.name,
        metadata={
            "intent": parsed.get("intent", "general_health"),
            "language_name": parsed.get("language_name", ""),
            "nearby_places": places[:6],
        },
    )

    return {
        "transcript": transcript,
        "detected_language": lang_code,
        "language_name": parsed.get("language_name", ""),
        "intent": parsed.get("intent", "general_health"),
        "reply_text": reply_text,
        "safety_notice": parsed.get("safety_notice", ""),
        "nearby_places": places,
        "provider": provider.name,
        "model": provider.model,
        "message": assistant_msg,
    }
