"""Application configuration and directory setup."""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

IS_VERCEL = bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV"))
_DEFAULT_DATA_DIR = Path("/tmp/medagent_data") if IS_VERCEL else (BASE_DIR / "data")

DATA_DIR = Path(os.getenv("MEDAGENT_DATA_DIR", _DEFAULT_DATA_DIR))
UPLOADS_DIR = Path(os.getenv("MEDAGENT_UPLOADS_DIR", DATA_DIR / "uploads"))
DB_PATH = Path(os.getenv("MEDAGENT_DB_PATH", DATA_DIR / "medagent.db"))

DEFAULT_AI_PROVIDER = os.getenv("AI_PROVIDER", "openai").strip().lower() or "openai"
DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite").strip() or "gemini-2.5-flash-lite"
DEFAULT_OPENAI_MODEL = os.getenv("OPENROUTER_MODEL", os.getenv("OPENAI_MODEL", "meta-llama/llama-3.2-11b-vision-instruct:free")).strip() or "meta-llama/llama-3.2-11b-vision-instruct:free"

ENV_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
ENV_OPENAI_API_KEY = os.getenv("OPENROUTER_API_KEY", os.getenv("OPENAI_API_KEY", "")).strip()
GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY", "").strip()
TOMTOM_API_KEY = os.getenv("TOMTOM_API_KEY", "").strip()
OPENFDA_API_KEY = os.getenv("OPENFDA_API_KEY", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "https://uxcmvtojikcfcjxyoxnn.supabase.co").rstrip("/")
SUPABASE_PUBLISHABLE_KEY = os.getenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_8W-ri0lH7ZNx3xPdI9J3WQ_HLuXK8kN").strip()
PRUNE_API_KEY = os.getenv("PRUNE_API_KEY", "").strip()
FEATHERLESS_API_KEY = os.getenv("FEATHERLESS_API_KEY", "").strip()
PUBLIC_APP_URL = os.getenv("PUBLIC_APP_URL", "").strip().rstrip("/")
GNANI_TOKEN = os.getenv("GNANI_TOKEN", "").strip()
GNANI_API_KEY = os.getenv("GNANI_API_KEY", "").strip()
GNANI_STT_URL = os.getenv("GNANI_STT_URL", "https://api.vachana.ai/stt/v3").strip()
CYBERWAVE_API_KEY = os.getenv("CYBERWAVE_API_KEY", "").strip()
CYBERWAVE_BASE_URL = os.getenv("CYBERWAVE_BASE_URL", "https://api.cyberwave.com").strip().rstrip("/")


def ensure_directories() -> None:
    """Create persistent data and upload directories if missing."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
