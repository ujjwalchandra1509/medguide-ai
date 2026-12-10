"""OpenStreetMap nearby clinics, hospitals, and medicine stores endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from app.services.locations_service import find_nearby_places, geocode_address

router = APIRouter(prefix="/api/places", tags=["places"])


@router.get("/geocode")
async def geocode(q: str = Query(..., min_length=2)) -> dict:
    try:
        results = await geocode_address(q)
        return {"results": results}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Geocoding failed: {exc}") from exc


@router.get("/nearby")
async def get_nearby_places(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    radius: int = Query(default=4000, ge=500, le=20000),
    categories: str = Query(default="clinic,hospital,pharmacy"),
) -> dict:
    cats = tuple(c.strip().lower() for c in categories.split(",") if c.strip())
    try:
        return await find_nearby_places(
            latitude=lat,
            longitude=lon,
            radius_meters=radius,
            categories=cats,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
