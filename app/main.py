"""FastAPI entry point for MedGuide AI."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import IS_VERCEL
from app.database import db
from app.providers.base import ProviderError
from app.routers import chat, places, prescriptions, records, settings

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="MedGuide AI",
    description="Multilingual voice medical schedule, symptom records advisor, and nearby care finder.",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(ProviderError)
async def provider_error_handler(_request: Request, exc: ProviderError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/api/health")
def health_check() -> dict:
    current_settings = db.get_settings()
    return {
        "status": "ok",
        "active_provider": current_settings.get("ai_provider", "gemini"),
        "ephemeral_storage": IS_VERCEL,
    }


app.include_router(settings.router)
app.include_router(prescriptions.router)
app.include_router(records.router)
app.include_router(places.router)
app.include_router(chat.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))
