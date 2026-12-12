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
DEFAULT_OPENAI_MODEL = os.getenv("OPENAI_MODEL", "openrouter/free").strip() or "openrouter/free"

ENV_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
ENV_OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY", "").strip()
OPENFDA_API_KEY = os.getenv("OPENFDA_API_KEY", "").strip()


def ensure_directories() -> None:
    """Create persistent data and upload directories if missing."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
