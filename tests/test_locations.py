"""Unit tests for OpenStreetMap Overpass parsing and distance sorting."""

from __future__ import annotations

from app.services.locations_service import (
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
            "tags": {"amenity": "hospital", "name": "City General Hospital", "emergency": "yes"},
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
