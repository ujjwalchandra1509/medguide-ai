"""OpenStreetMap Overpass & Nominatim service for nearby clinics, hospitals, and pharmacies."""

from __future__ import annotations

import math
import time
from typing import Any
from urllib.parse import quote

import httpx

from app.config import GEOAPIFY_API_KEY, TOMTOM_API_KEY

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
GEOAPIFY_SEARCH_URL = "https://api.geoapify.com/v1/geocode/search"
GEOAPIFY_PLACES_URL = "https://api.geoapify.com/v2/places"
TOMTOM_SEARCH_URL = "https://api.tomtom.com/search/2"
USER_AGENT = "MedGuideAI/1.0 (local medical assistant)"

# Simple TTL cache: {(provider, round_lat, round_lon, radius, cats): (timestamp, places)}
_NEARBY_CACHE: dict[tuple[str, float, float, int, tuple[str, ...]], tuple[float, list[dict[str, Any]]]] = {}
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


def _contact_numbers(tags: dict[str, Any]) -> dict[str, str]:
    """Return contact numbers only when the source explicitly assigns their role."""

    def first_value(keys: tuple[str, ...]) -> str:
        for key in keys:
            value = tags.get(key)
            if value and str(value).strip():
                return str(value).strip()
        return ""

    return {
        "phone": first_value(("phone", "contact:phone")),
        "emergency_phone": first_value(("emergency:phone", "contact:emergency:phone")),
        "receptionist_phone": first_value(
            ("reception:phone", "contact:reception_phone", "contact:reception:phone")
        ),
        "emergency_doctor_phone": first_value(
            ("emergency:doctor:phone", "contact:emergency_doctor_phone", "contact:emergency:doctor:phone")
        ),
    }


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
        contacts = _contact_numbers(tags)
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
                **contacts,
                "contact_source": "OpenStreetMap",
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


def parse_geoapify_features(
    features: list[dict[str, Any]],
    origin_lat: float,
    origin_lon: float,
    allowed_categories: tuple[str, ...],
) -> list[dict[str, Any]]:
    """Normalize Geoapify medical-place features."""
    places: list[dict[str, Any]] = []
    seen: set[tuple[str, float, float]] = set()

    for feature in features:
        props = feature.get("properties") or {}
        categories = props.get("categories") or []
        if "healthcare.hospital" in categories:
            category = "hospital"
        elif "healthcare.pharmacy" in categories:
            category = "pharmacy"
        elif "healthcare.clinic_or_praxis" in categories:
            category = "clinic"
        else:
            continue
        if category not in allowed_categories:
            continue

        lat = props.get("lat")
        lon = props.get("lon")
        if lat is None or lon is None:
            continue
        name = (props.get("name") or {
            "hospital": "Hospital",
            "clinic": "Clinic / Doctor",
            "pharmacy": "Medicine Store / Pharmacy",
        }[category]).strip()
        dedup_key = (name.lower(), round(float(lat), 4), round(float(lon), 4))
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        raw = (props.get("datasource") or {}).get("raw") or {}
        contact = props.get("contact") or {}
        contacts = _contact_numbers({**raw, **contact})
        dist_km = haversine_km(origin_lat, origin_lon, float(lat), float(lon))
        places.append(
            {
                "osm_id": f"geoapify/{props.get('place_id', '')}",
                "name": name,
                "category": category,
                "latitude": float(lat),
                "longitude": float(lon),
                "distance_km": round(dist_km, 2),
                "distance_meters": int(round(dist_km * 1000)),
                "address": props.get("formatted", "") or "",
                **contacts,
                "contact_source": "Geoapify",
                "opening_hours": raw.get("opening_hours") or "",
                "emergency": raw.get("emergency") or "",
                "directions_url": (
                    f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
                    f"&route={origin_lat}%2C{origin_lon}%3B{lat}%2C{lon}"
                ),
            }
        )

    places.sort(key=lambda p: p["distance_meters"])
    return places


async def geocode_address(
    query: str,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[dict[str, Any]]:
    """Convert an address into coordinates using TomTom, Geoapify, or Nominatim."""
    if not query.strip():
        return []
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
            if TOMTOM_API_KEY:
                resp = await client.get(
                    f"{TOMTOM_SEARCH_URL}/geocode/{quote(query.strip(), safe='')}.json",
                    params={"key": TOMTOM_API_KEY, "limit": 5},
                )
                resp.raise_for_status()
                return [
                    {
                        "display_name": result.get("address", {}).get("freeformAddress", ""),
                        "latitude": float(result["position"]["lat"]),
                        "longitude": float(result["position"]["lon"]),
                    }
                    for result in resp.json().get("results", [])
                ]

            if GEOAPIFY_API_KEY:
                resp = await client.get(
                    GEOAPIFY_SEARCH_URL,
                    params={"text": query.strip(), "apiKey": GEOAPIFY_API_KEY, "limit": 5},
                )
                resp.raise_for_status()
                features = resp.json().get("features", [])
                return [
                    {
                        "display_name": feature.get("properties", {}).get("formatted", ""),
                        "latitude": float(feature["properties"]["lat"]),
                        "longitude": float(feature["properties"]["lon"]),
                    }
                    for feature in features
                ]

            resp = await client.get(
                NOMINATIM_SEARCH_URL,
                params={"q": query.strip(), "format": "jsonv2", "limit": 5},
                headers={"User-Agent": USER_AGENT},
            )
            resp.raise_for_status()
            results = resp.json()
            return [
                {
                    "display_name": result.get("display_name", ""),
                    "latitude": float(result["lat"]),
                    "longitude": float(result["lon"]),
                }
                for result in results
            ]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        provider = "TomTom" if TOMTOM_API_KEY else "Geoapify" if GEOAPIFY_API_KEY else "OpenStreetMap Nominatim"
        raise RuntimeError(f"Could not geocode address with {provider}") from exc


async def find_nearby_places(
    latitude: float,
    longitude: float,
    radius_meters: int = 4000,
    categories: tuple[str, ...] = ("hospital", "clinic", "pharmacy"),
    limit: int = 30,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Query TomTom, Geoapify, or OpenStreetMap Overpass for nearby medical places."""
    clean_cats = tuple(sorted({c for c in categories if c in ("hospital", "clinic", "pharmacy")}))
    if not clean_cats:
        clean_cats = ("clinic", "hospital", "pharmacy")
    provider = "tomtom" if TOMTOM_API_KEY else "geoapify" if GEOAPIFY_API_KEY else "openstreetmap"

    cache_key = (provider, round(latitude, 3), round(longitude, 3), int(radius_meters), clean_cats)
    now = time.time()
    cached = _NEARBY_CACHE.get(cache_key)
    if cached and (now - cached[0]) < CACHE_TTL_SECONDS:
        return {
            "latitude": latitude,
            "longitude": longitude,
            "radius_meters": radius_meters,
            "places": cached[1][:limit],
            "source": f"{provider}_cache",
        }

    async with httpx.AsyncClient(timeout=22.0, transport=transport) as client:
        if TOMTOM_API_KEY:
            places = []
            try:
                for category in clean_cats:
                    resp = await client.get(
                        f"{TOMTOM_SEARCH_URL}/poiSearch/{category}.json",
                        params={
                            "key": TOMTOM_API_KEY,
                            "lat": latitude,
                            "lon": longitude,
                            "radius": radius_meters,
                            "limit": limit,
                        },
                    )
                    resp.raise_for_status()
                    for result in resp.json().get("results", []):
                        position = result.get("position") or {}
                        if position.get("lat") is None or position.get("lon") is None:
                            continue
                        poi = result.get("poi") or {}
                        address = result.get("address") or {}
                        lat, lon = float(position["lat"]), float(position["lon"])
                        distance_km = haversine_km(latitude, longitude, lat, lon)
                        places.append(
                            {
                                "osm_id": f"tomtom/{result.get('id', '')}",
                                "name": poi.get("name") or category.title(),
                                "category": category,
                                "latitude": lat,
                                "longitude": lon,
                                "distance_km": round(distance_km, 2),
                                "distance_meters": int(round(distance_km * 1000)),
                                "address": address.get("freeformAddress", ""),
                                "phone": poi.get("phone", ""),
                                "emergency_phone": "",
                                "receptionist_phone": "",
                                "emergency_doctor_phone": "",
                                "contact_source": "TomTom",
                                "opening_hours": "",
                                "emergency": "",
                                "directions_url": (
                                    f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car"
                                    f"&route={latitude}%2C{longitude}%3B{lat}%2C{lon}"
                                ),
                            }
                        )
            except (httpx.HTTPError, ValueError) as exc:
                raise RuntimeError("Could not reach TomTom Search API") from exc
            unique_places = {
                (place["name"].lower(), round(place["latitude"], 4), round(place["longitude"], 4)): place
                for place in places
            }
            places = sorted(unique_places.values(), key=lambda place: place["distance_meters"])
        elif GEOAPIFY_API_KEY:
            category_map = {
                "hospital": "healthcare.hospital",
                "clinic": "healthcare.clinic_or_praxis",
                "pharmacy": "healthcare.pharmacy",
            }
            params = {
                "categories": ",".join(category_map[c] for c in clean_cats),
                "filter": f"circle:{longitude},{latitude},{radius_meters}",
                "bias": f"proximity:{longitude},{latitude}",
                "limit": limit,
                "apiKey": GEOAPIFY_API_KEY,
            }
            try:
                resp = await client.get(GEOAPIFY_PLACES_URL, params=params)
                resp.raise_for_status()
                features = resp.json().get("features", [])
                places = parse_geoapify_features(features, latitude, longitude, clean_cats)
            except (httpx.HTTPError, ValueError) as exc:
                raise RuntimeError("Could not reach Geoapify Places API") from exc
        else:
            query = _build_overpass_query(latitude, longitude, radius_meters, clean_cats)
            last_error: Exception | None = None
            for endpoint in OVERPASS_ENDPOINTS:
                try:
                    resp = await client.post(endpoint, data={"data": query}, headers={"User-Agent": USER_AGENT})
                    resp.raise_for_status()
                    elements = resp.json().get("elements", [])
                    places = parse_overpass_elements(elements, latitude, longitude, clean_cats)
                    break
                except (httpx.HTTPError, ValueError) as exc:
                    last_error = exc
            else:
                raise RuntimeError("Could not reach any OpenStreetMap Overpass service") from last_error

    _NEARBY_CACHE[cache_key] = (now, places)
    return {
        "latitude": latitude,
        "longitude": longitude,
        "radius_meters": radius_meters,
        "places": places[:limit],
        "source": provider,
    }
