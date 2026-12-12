"""FastAPI entry point for MedGuide AI."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from app.auth import require_user
from app.config import IS_VERCEL
from app.dependencies import get_user_database
from app.providers.base import ProviderError
from app.routers import chat, cyberwave, places, prescriptions, records, settings

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


app = FastAPI(
    title="MedGuide AI",
    description="Multilingual voice medical schedule, symptom records advisor, and nearby care finder.",
    version="1.0.0",
)


@app.exception_handler(ProviderError)
async def provider_error_handler(_request: Request, exc: ProviderError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


app.include_router(settings.router)
app.include_router(cyberwave.router)
app.include_router(prescriptions.router)
app.include_router(records.router)
app.include_router(places.router)
app.include_router(chat.router)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def require_authenticated_api(request: Request, call_next):
    if request.url.path.startswith("/api/") and request.url.path not in {"/api/config", "/api/health"}:
        try:
            request.state.user = await require_user(request)
        except Exception as exc:
            from fastapi import HTTPException
            from fastapi.responses import JSONResponse

            if isinstance(exc, HTTPException):
                return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
            raise
    return await call_next(request)


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/config")
def public_config() -> dict[str, str]:
    from app.config import SUPABASE_PUBLISHABLE_KEY, SUPABASE_URL

    return {"supabase_url": SUPABASE_URL, "supabase_publishable_key": SUPABASE_PUBLISHABLE_KEY}


@app.get("/api/health")
def health_check() -> dict:
    return {"status": "ok", "ephemeral_storage": IS_VERCEL}
