"""Server-side Cyberwave connection status."""

from __future__ import annotations

import httpx
from fastapi import APIRouter

from app.config import CYBERWAVE_API_KEY, CYBERWAVE_BASE_URL

router = APIRouter(prefix="/api/cyberwave", tags=["cyberwave"])


@router.get("/status")
async def cyberwave_status() -> dict:
    """Check the configured key against Cyberwave without returning any credential."""
    if not CYBERWAVE_API_KEY:
        return {"configured": False, "connected": False, "message": "Cyberwave API key is not configured."}

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            response = await client.get(
                f"{CYBERWAVE_BASE_URL}/api/v1/assets/",
                headers={"Authorization": f"Bearer {CYBERWAVE_API_KEY}"},
            )
    except httpx.RequestError:
        return {"configured": True, "connected": False, "message": "Cyberwave API is temporarily unreachable."}

    if response.status_code in (401, 403):
        return {"configured": True, "connected": False, "message": "Cyberwave rejected the configured API key."}
    if response.status_code >= 400:
        return {"configured": True, "connected": False, "message": "Cyberwave API returned an error."}

    try:
        payload = response.json()
    except ValueError:
        payload = None
    assets = payload if isinstance(payload, list) else next(
        (payload[key] for key in ("results", "data", "assets") if isinstance(payload, dict) and isinstance(payload.get(key), list)),
        None,
    )
    result = {"configured": True, "connected": True, "message": "Cyberwave workspace API connected."}
    if assets is not None:
        result["assets_count"] = len(assets)
    return result
