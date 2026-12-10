"""OpenStreetMap Overpass & Nominatim service for nearby clinics, hospitals, and pharmacies."""

from __future__ import annotations

import math
import time
from typing import Any

import httpx

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "MedGuideAI/1.0 (local medical assistant)"

# Simple TTL cache: {(round_lat, round_lon, radius, cats_tuple): (timestamp, places)}
_NEARBY_CACHE: dict[tuple[float, float, int, tuple[str, ...]], tuple[float, list[dict[str, Any]]]] = {}
CACHE_TTL_SECONDS = 300


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate great-circle distance in kilometers between two WGS84 coordinates."""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _format_address(tags: dict[str, str]) -> str:
    parts = [
        tags.get("addr:housenumber", ""),
        tags.get("addr:street", ""),
        tags.get("addr:suburb", "") or tags.get("addr:neighbourhood", ""),
        tags.get("addr:city", "") or tags.get("addr:town", "") or tags.get("addr:village", ""),
        tags.get("addr:postcode", ""),
    ]
    joined = ", ".join(p.strip() for p in parts if p and p.strip())
    return joined or tags.get("addr:full", "").strip()


def _classify_category(tags: dict[str, str]) -> str:
    amenity = (tags.get("amenity") or "").lower()
    healthcare = (tags.get("healthcare") or "").lower()
    if amenity == "pharmacy" or healthcare == "pharmacy" or tags.get("dispensing") == "yes":
        return "pharmacy"
    if amenity == "hospital" or healthcare == "hospital":
        return "hospital"
    return "clinic"


def _build_overpass_query(lat: float, lon: float, radius_meters: int, categories: tuple[str, ...]) -> str:
    selectors: list[str] = []
    if "hospital" in categories:
        selectors.extend(
            [
                f'node["amenity"="hospital"](around:{radius_meters},{lat},{lon});',
                f'way["amenity"="hospital"](around:{radius_meters},{lat},{lon});',
                f'relation["amenity"="hospital"](around:{radius_meters},{lat},{lon});',
            ]
        )
    if "clinic" in categories:
        selectors.extend(
            [
                f'node["amenity"~"^(clinic|doctors)$"](around:{radius_meters},{lat},{lon});',
                f'way["amenity"~"^(clinic|doctors)$"](around:{radius_meters},{lat},{lon});',
                f'node["healthcare"~"^(clinic|doctor)$"](around:{radius_meters},{lat},{lon});',
                f'way["healthcare"~"^(clinic|doctor)$"](around:{radius_meters},{lat},{lon});',
            ]
        )
    if "pharmacy" in categories:
        selectors.extend(
            [
                f'node["amenity"="pharmacy"](around:{radius_meters},{lat},{lon});',
                f'way["amenity"="pharmacy"](around:{radius_meters},{lat},{lon});',
                f'node["healthcare"="pharmacy"](around:{radius_meters},{lat},{lon});',
            ]
        )

    body = "\n  ".join(selectors)
    return f"[out:json][timeout:20];\n(\n  {body}\n);\nout center 80;"


def parse_overpass_elements(
    elements: list[dict[str, Any]],
    origin_lat: float,
    origin_lon: float,
    allowed_categories: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Normalize, deduplicate, and distance-sort Overpass API elements."""
    seen: set[tuple[str, float, float]] = set()
    places: list[dict[str, Any]] = []

    for el in elements:
        tags = el.get("tags") or {}
        lat = el.get("lat")
        lon = el.get("lon")
        if lat is None or lon is None:
            center = el.get("center") or {}
            lat = center.get("lat")
            lon = center.get("lon")
        if lat is None or lon is None:
            continue

        category = _classify_category(tags)
        if category not in allowed_categories:
            continue

        default_label = {
            "hospital": "Hospital",
            "clinic": "Clinic / Doctor",
            "pharmacy": "Medicine Store / Pharmacy",
        }[category]
        name = (tags.get("name") or tags.get("operator") or default_label).strip()
        dedup_key = (name.lower(), round(float(lat), 4), round(float(lon), 4))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        dist_km = haversine_km(origin_lat, origin_lon, float(lat), float(lon))
        places.append(
            {
                "osm_id": f"{el.get('type', 'node')}/{el.get('id')}",
                "name": name,
                "category": category,
                "latitude": float(lat),
                "longitude": float(lon),
                "distance_km": round(dist_km, 2),
                "distance_meters": int(round(dist_km * 1000)),
                "address": _format_address(tags),
                "phone": tags.get("phone") or tags.get("contact:phone") or "",
                "opening_hours": tags.get("opening_hours") or "",
                "emergency": tags.get("emergency") or "",
                "directions_url": (
                    f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
                    f"&route={origin_lat}%2C{origin_lon}%3B{lat}%2C{lon}"
                ),
            }
        )

    places.sort(key=lambda p: p["distance_meters"])
    return places


async def geocode_address(query: str) -> list[dict[str, Any]]:
    """Convert an address, city, or neighborhood into lat/lon candidates via Nominatim."""
    if not query.strip():
        return []
    params = {"q": query.strip(), "format": "jsonv2", "limit": 5}
    headers = {"User-Agent": USER_AGENT}
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(NOMINATIM_SEARCH_URL, params=params, headers=headers)
        resp.raise_for_status()
        items = resp.json()
    return [
        {
            "display_name": item.get("display_name", ""),
            "latitude": float(item["lat"]),
            "longitude": float(item["lon"]),
        }
        for item in items
    ]


async def find_nearby_places(
    latitude: float,
    longitude: float,
    radius_meters: int = 4000,
    categories: tuple[str, ...] = ("hospital", "clinic", "pharmacy"),
    limit: int = 30,
) -> dict[str, Any]:
    """Query OpenStreetMap Overpass API for nearby hospitals, clinics, and medicine stores."""
    clean_cats = tuple(sorted({c for c in categories if c in ("hospital", "clinic", "pharmacy")}))
    if not clean_cats:
        clean_cats = ("clinic", "hospital", "pharmacy")

    cache_key = (round(latitude, 3), round(longitude, 3), int(radius_meters), clean_cats)
    now = time.time()
    cached = _NEARBY_CACHE.get(cache_key)
    if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
        return {
            "latitude": latitude,
            "longitude": longitude,
            "radius_meters": radius_meters,
            "places": cached[1][:limit],
            "source": "openstreetmap_cache",
        }

    query = _build_overpass_query(latitude, longitude, radius_meters, clean_cats)
    headers = {"User-Agent": USER_AGENT}
    last_error: Exception | None = None

    for endpoint in OVERPASS_ENDPOINTS:
        try:
            async with httpx.AsyncClient(timeout=22.0) as client:
                resp = await client.post(endpoint, data={"data": query}, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            elements = data.get("elements") or []
            places = parse_overpass_elements(elements, latitude, longitude, clean_cats)
            _NEARBY_CACHE[cache_key] = (now, places)
            return {
                "latitude": latitude,
                "longitude": longitude,
                "radius_meters": radius_meters,
                "places": places[:limit],
                "source": "openstreetmap",
            }
        except Exception as exc:
            last_error = exc
            continue

    raise RuntimeError(f"Could not reach OpenStreetMap Overpass API: {last_error}")
