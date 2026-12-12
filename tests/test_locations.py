"""Unit tests for OpenStreetMap Overpass parsing and distance sorting."""

from __future__ import annotations

import asyncio

import httpx

from app.services.locations_service import (
    find_nearby_places,
    geocode_address,
    haversine_km,
    parse_geoapify_features,
    parse_overpass_elements,
)


def test_haversine_km():
    # ~1.11 km per 0.01 deg latitude
    dist = haversine_km(28.6139, 77.2090, 28.6239, 77.2090)
    assert 1.0 < dist < 1.2


def test_parse_overpass_elements_dedup_and_sort():
    elements = [
        {
            "type": "node",
            "id": 1,
            "lat": 28.6300,
            "lon": 77.2100,
            "tags": {
                "amenity": "hospital",
                "name": "City General Hospital",
                "emergency": "yes",
                "phone": "+91-11-55550000",
                "emergency:phone": "+91-11-55550001",
                "reception:phone": "+91-11-55550002",
                "emergency:doctor:phone": "+91-11-55550003",
            },
        },
        {
            "type": "way",
            "id": 2,
            "center": {"lat": 28.6150, "lon": 77.2095},
            "tags": {
                "amenity": "pharmacy",
                "name": "Apollo Med Store",
                "addr:street": "Main Market Rd",
                "opening_hours": "08:00-22:00",
            },
        },
        {
            "type": "node",
            "id": 3,
            "lat": 28.6150,
            "lon": 77.2095,
            "tags": {"amenity": "pharmacy", "name": "Apollo Med Store"},  # duplicate
        },
        {
            "type": "node",
            "id": 4,
            "lat": 28.6200,
            "lon": 77.2092,
            "tags": {"amenity": "clinic", "name": "CareFirst Clinic"},
        },
    ]

    places = parse_overpass_elements(
        elements,
        origin_lat=28.6139,
        origin_lon=77.2090,
        allowed_categories=("hospital", "clinic", "pharmacy"),
    )

    assert len(places) == 3
    assert places[0]["name"] == "Apollo Med Store"
    assert places[0]["category"] == "pharmacy"
    assert places[1]["name"] == "CareFirst Clinic"
    assert places[2]["name"] == "City General Hospital"
    assert places[2]["emergency"] == "yes"
    assert places[2]["phone"] == "+91-11-55550000"
    assert places[2]["emergency_phone"] == "+91-11-55550001"
    assert places[2]["receptionist_phone"] == "+91-11-55550002"
    assert places[2]["emergency_doctor_phone"] == "+91-11-55550003"
    assert places[2]["contact_source"] == "OpenStreetMap"
    assert places[1]["emergency_phone"] == ""
    assert "openstreetmap.org/directions" in places[0]["directions_url"]


def test_parse_geoapify_features_normalizes_medical_places():
    features = [
        {
            "properties": {
                "place_id": "hospital-1",
                "name": "City General Hospital",
                "lat": 28.6200,
                "lon": 77.2092,
                "formatted": "City General Hospital, Main Road",
                "categories": ["healthcare.hospital"],
                "contact": {"phone": "+1-555-0100"},
                "datasource": {
                    "raw": {
                        "emergency:phone": "+1-555-0101",
                        "reception:phone": "+1-555-0102",
                    }
                },
            }
        },
        {
            "properties": {
                "place_id": "clinic-1",
                "name": "CareFirst Clinic",
                "lat": 28.6150,
                "lon": 77.2095,
                "formatted": "CareFirst Clinic, Market Road",
                "categories": ["healthcare.clinic_or_praxis"],
            }
        },
    ]

    places = parse_geoapify_features(
        features,
        origin_lat=28.6139,
        origin_lon=77.2090,
        allowed_categories=("hospital", "clinic", "pharmacy"),
    )

    assert [place["name"] for place in places] == ["CareFirst Clinic", "City General Hospital"]
    assert places[0]["category"] == "clinic"
    assert places[1]["category"] == "hospital"
    assert places[1]["phone"] == "+1-555-0100"
    assert places[1]["emergency_phone"] == "+1-555-0101"
    assert places[1]["receptionist_phone"] == "+1-555-0102"
    assert places[1]["emergency_doctor_phone"] == ""
    assert places[1]["contact_source"] == "Geoapify"


def test_geocode_uses_nominatim_without_geoapify_key(monkeypatch):
    def handler(request):
        assert request.url.host == "nominatim.openstreetmap.org"
        assert request.headers["User-Agent"].startswith("MedGuideAI/")
        assert request.url.params["q"] == "Central clinic"
        return httpx.Response(
            200,
            json=[
                {
                    "display_name": "Central Clinic, Example City",
                    "lat": "28.61",
                    "lon": "77.20",
                }
            ],
        )

    monkeypatch.setattr("app.services.locations_service.GEOAPIFY_API_KEY", "")
    results = asyncio.run(
        geocode_address(
            "Central clinic",
            transport=httpx.MockTransport(handler),
        )
    )

    assert results == [
        {
            "display_name": "Central Clinic, Example City",
            "latitude": 28.61,
            "longitude": 77.2,
        }
    ]


def test_nearby_search_uses_overpass_without_geoapify_key(monkeypatch):
    def handler(request):
        assert request.method == "POST"
        assert request.url.host == "overpass-api.de"
        assert request.headers["User-Agent"].startswith("MedGuideAI/")
        return httpx.Response(
            200,
            json={
                "elements": [
                    {
                        "type": "node",
                        "id": 42,
                        "lat": 28.61,
                        "lon": 77.20,
                        "tags": {
                            "amenity": "hospital",
                            "name": "Central Hospital",
                            "emergency:phone": "+1-555-0110",
                        },
                    }
                ]
            },
        )

    monkeypatch.setattr("app.services.locations_service.GEOAPIFY_API_KEY", "")
    monkeypatch.setattr("app.services.locations_service._NEARBY_CACHE", {})
    results = asyncio.run(
        find_nearby_places(
            28.6,
            77.2,
            categories=("hospital",),
            transport=httpx.MockTransport(handler),
        )
    )

    assert results["source"] == "openstreetmap"
    assert results["places"][0]["name"] == "Central Hospital"
    assert results["places"][0]["emergency_phone"] == "+1-555-0110"


def test_tomtom_is_used_for_nearby_search_and_geocoding(monkeypatch):
    def handler(request):
        assert request.url.params["key"] == "tomtom-test-key"
        if "/geocode/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "address": {"freeformAddress": "Central Clinic, Example City"},
                            "position": {"lat": 28.61, "lon": 77.20},
                        }
                    ]
                },
            )
        assert request.url.path.endswith("/poiSearch/hospital.json")
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "hospital-1",
                        "poi": {"name": "Central Hospital", "phone": "+1-555-0110"},
                        "address": {"freeformAddress": "Main Road"},
                        "position": {"lat": 28.61, "lon": 77.20},
                    }
                ]
            },
        )

    monkeypatch.setattr("app.services.locations_service.TOMTOM_API_KEY", "tomtom-test-key")
    monkeypatch.setattr("app.services.locations_service.GEOAPIFY_API_KEY", "")
    monkeypatch.setattr("app.services.locations_service._NEARBY_CACHE", {})
    transport = httpx.MockTransport(handler)
    geocoded = asyncio.run(geocode_address("Central clinic", transport=transport))
    nearby = asyncio.run(
        find_nearby_places(
            28.6,
            77.2,
            categories=("hospital",),
            transport=transport,
        )
    )

    assert geocoded[0]["display_name"] == "Central Clinic, Example City"
    assert nearby["source"] == "tomtom"
    assert nearby["places"][0]["name"] == "Central Hospital"
    assert nearby["places"][0]["contact_source"] == "TomTom"
