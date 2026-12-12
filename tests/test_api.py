"""API integration tests using FastAPI TestClient and mocked external AI/OSM calls."""

from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.database import db
from app.auth import UserContext, require_user
from app.dependencies import get_user_database
from app.main import app
from app.providers.base import LLMProvider


class FakeMultilingualProvider(LLMProvider):
    name = "gemini"
    model = "gemini-2.5-flash"

    async def generate_text(self, prompt: str, system_prompt: str = "", json_mode: bool = False) -> str:
        if "prescription notes" in prompt.lower() or "extract all medicines" in prompt.lower():
            return json.dumps(
                {
                    "doctor_name": "Dr. Verma",
                    "clinic_name": "Sunrise Clinic",
                    "prescribed_date": date.today().isoformat(),
                    "diagnosis": "Throat infection",
                    "notes": "Hydrate well",
                    "medications": [
                        {
                            "name": "Amoxicillin",
                            "dosage": "500mg",
                            "frequency_text": "1-0-1",
                            "times": ["08:00", "20:00"],
                            "meal_timing": "after_food",
                            "duration_days": 5,
                            "instructions": "Complete full course",
                        }
                    ],
                }
            )
        if "CURRENT SYMPTOM REPORT" in prompt:
            return json.dumps(
                {
                    "language_code": "en-US",
                    "urgency_level": "routine",
                    "should_visit_clinic": True,
                    "related_record_ids": [1],
                    "summary": "Your sore throat may relate to your past tonsillitis record.",
                    "recommendations": ["Warm saltwater gargles", "Consult a clinic if fever rises"],
                    "medication_cautions": ["Avoid penicillin-class meds due to recorded allergy"],
                    "red_flags": ["Difficulty breathing or swallowing"],
                    "disclaimer": "Informational guidance only.",
                }
            )
        if "Real nearby places found" in prompt:
            return "आपकी नजदीकी दवा की दुकान Apollo Med Store (0.12 km) है।"
        return json.dumps(
            {
                "detected_language": "en-US",
                "language_name": "English",
                "transcript": "What medicine should I take?",
                "intent": "schedule",
                "needs_nearby_places": False,
                "place_categories": [],
                "reply_text": "Take Amoxicillin 500mg at 08:00 and 20:00 after food.",
                "safety_notice": "",
            }
        )

    async def analyze_document(
        self, file_bytes: bytes, mime_type: str, prompt: str, system_prompt: str = "", json_mode: bool = False
    ) -> str:
        return await self.generate_text("extract all medicines", system_prompt, json_mode)

    async def understand_audio(
        self, audio_bytes: bytes, mime_type: str, prompt: str, system_prompt: str = "", json_mode: bool = False
    ) -> str:
        return json.dumps(
            {
                "detected_language": "hi-IN",
                "language_name": "Hindi",
                "transcript": "पास की दवा की दुकान कहाँ है?",
                "intent": "nearby_places",
                "needs_nearby_places": True,
                "place_categories": ["pharmacy"],
                "reply_text": "मैं पास की दवा की दुकानें खोज रहा हूँ।",
                "safety_notice": "",
            }
        )

    async def test_connection(self) -> tuple[bool, str]:
        return True, "OK"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "db_path", tmp_path / "api_test.db")
    monkeypatch.setattr("app.services.agent_service.GNANI_API_KEY", "")
    db.init_db()
    async def fake_require_user(_request):
        return UserContext(user_id="api-test-user", access_token="test-access-token")

    monkeypatch.setattr("app.main.require_user", fake_require_user)
    app.dependency_overrides[require_user] = lambda: UserContext(user_id="api-test-user", access_token="test-access-token")
    app.dependency_overrides[get_user_database] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_health_and_settings_endpoints(client):
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "ok"

    put_res = client.put(
        "/api/settings",
        json={"ai_provider": "openai", "openai_api_key": "sk-1234567890abcdef"},
    )
    assert put_res.status_code == 200
    body = put_res.json()
    assert body["ai_provider"] == "openai"
    assert body["openai_configured"] is True
    assert "openai_key_masked" not in body
    assert "sk-1234567890abcdef" not in put_res.text

    # Switch back to gemini
    client.put("/api/settings", json={"ai_provider": "gemini"})
    assert client.get("/api/settings").json()["ai_provider"] == "gemini"


def test_settings_endpoint_does_not_expose_server_keys(client, monkeypatch):
    monkeypatch.setattr("app.routers.settings.ENV_OPENAI_API_KEY", "server-openrouter-secret")
    monkeypatch.setattr("app.routers.settings.GNANI_API_KEY", "server-gnani-secret")

    response = client.get("/api/settings")

    assert response.status_code == 200
    assert response.json()["openai_configured"] is True
    assert response.json()["gnani_configured"] is True
    assert "server-openrouter-secret" not in response.text
    assert "server-gnani-secret" not in response.text


def test_prescription_parse_schedule_and_symptom_flow(client, monkeypatch):
    fake_provider = FakeMultilingualProvider()

    async def fake_label_review(medications):
        return {
            "provider": "openFDA",
            "status": "not_confirmed",
            "scope": "Per-medication FDA label text only; not a comprehensive or pairwise drug-interaction check.",
            "medications": [
                {
                    "medication": medication["name"],
                    "status": "label_not_found",
                    "interaction_section": "",
                    "message": "No exact-name-matched openFDA label was found; this is not a safety conclusion.",
                    "source": "openFDA",
                }
                for medication in medications
            ],
        }

    monkeypatch.setattr("app.routers.prescriptions.review_medication_labels", fake_label_review)
    monkeypatch.setattr("app.routers.prescriptions.get_provider_for_request", lambda _req, _db: fake_provider)
    monkeypatch.setattr("app.routers.records.get_provider_for_request", lambda _req, _db: fake_provider)
    monkeypatch.setattr("app.routers.chat.get_provider_for_request", lambda _req, _db: fake_provider)

    # 1. Parse text prescription & save
    rx_res = client.post(
        "/api/prescriptions/parse-text",
        json={"text": "Amoxicillin 500mg 1-0-1 after food for 5 days", "save": True},
    )
    assert rx_res.status_code == 200
    assert rx_res.json()["saved"] is True
    assert rx_res.json()["label_review"]["provider"] == "openFDA"
    assert rx_res.json()["label_review"]["status"] == "not_confirmed"

    # 2. Check today's schedule & log dose
    sched = client.get("/api/schedule").json()
    assert sched["summary"]["total"] == 2
    slot = sched["slots"][0]
    dose_res = client.post(
        "/api/schedule/dose",
        json={
            "medication_id": slot["medication_id"],
            "scheduled_date": slot["scheduled_date"],
            "scheduled_time": slot["scheduled_time"],
            "status": "taken",
        },
    )
    assert dose_res.status_code == 200
    assert dose_res.json()["log"]["status"] == "taken"

    # 3. Profile & medical record + symptom assessment
    client.put("/api/profile", json={"full_name": "Ravi", "allergies": "Penicillin"})
    client.post(
        "/api/records",
        json={
            "record_date": "2025-09-01",
            "record_type": "diagnosis",
            "title": "Recurrent Tonsillitis",
            "summary": "Frequent throat infections.",
            "tags": "throat, tonsils",
        },
    )
    sym_res = client.post(
        "/api/symptoms/assess",
        json={"symptoms": "Sore throat and mild fever", "severity": "moderate"},
    )
    assert sym_res.status_code == 200
    assess = sym_res.json()["assessment"]
    assert assess["should_visit_clinic"] is True
    assert 1 in assess["related_record_ids"]

    # 4. Multilingual voice chat with mocked nearby OSM places
    async def fake_nearby(**_kwargs):
        return {
            "latitude": 28.61,
            "longitude": 77.20,
            "radius_meters": 4000,
            "places": [
                {
                    "name": "Apollo Med Store",
                    "category": "pharmacy",
                    "distance_km": 0.12,
                    "address": "Connaught Place",
                    "opening_hours": "24/7",
                    "directions_url": "https://www.openstreetmap.org/directions",
                }
            ],
            "source": "mock",
        }

    monkeypatch.setattr("app.services.agent_service.find_nearby_places", fake_nearby)

    voice_res = client.post(
        "/api/chat/voice",
        files={"audio": ("voice.webm", b"fake-audio-bytes", "audio/webm")},
        data={"latitude": "28.61", "longitude": "77.20", "preferred_language": "auto"},
    )
    assert voice_res.status_code == 200
    v_body = voice_res.json()
    assert v_body["detected_language"] == "hi-IN"
    assert "Apollo Med Store" in v_body["reply_text"]
    assert len(v_body["nearby_places"]) == 1


def test_per_request_user_api_key_headers(client):
    from starlette.requests import Request
    from app.providers.factory import get_provider_for_request
    from app.providers.openai_provider import OpenAIProvider

    scope = {
        "type": "http",
        "headers": [
            (b"x-ai-provider", b"openai"),
            (b"x-ai-api-key", b"sk-user-own-key-999"),
            (b"x-ai-model", b"gpt-4o"),
        ],
    }
    req = Request(scope)
    provider = get_provider_for_request(req, db)
    assert isinstance(provider, OpenAIProvider)
    assert provider.api_key == "sk-user-own-key-999"
    assert provider.model == "gpt-4o"


def test_uploaded_prescription_includes_openfda_label_review(client, tmp_path, monkeypatch):
    async def fake_label_review(medications):
        return {
            "provider": "openFDA",
            "status": "not_confirmed",
            "scope": "Per-medication FDA label text only; not a comprehensive or pairwise drug-interaction check.",
            "medications": [
                {
                    "medication": medication["name"],
                    "status": "label_not_found",
                    "interaction_section": "",
                    "message": "No exact-name-matched openFDA label was found; this is not a safety conclusion.",
                    "source": "openFDA",
                }
                for medication in medications
            ],
        }

    monkeypatch.setattr(
        "app.routers.prescriptions.get_provider_for_request",
        lambda _req, _db: FakeMultilingualProvider(),
    )
    monkeypatch.setattr("app.routers.prescriptions.review_medication_labels", fake_label_review)

    class FakeUploadResponse:
        is_error = False
        text = ""

    monkeypatch.setattr("app.routers.prescriptions.httpx.post", lambda *_args, **_kwargs: FakeUploadResponse())

    response = client.post(
        "/api/prescriptions/upload",
        files={"file": ("prescription.png", b"test-image", "image/png")},
        data={"save": "false"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["saved"] is False
    assert body["label_review"]["provider"] == "openFDA"
    assert body["parsed"]["label_review"]["status"] == "not_confirmed"


def test_protected_api_rejects_missing_session():
    with TestClient(app) as unauthenticated_client:
        response = unauthenticated_client.get("/api/settings")
    assert response.status_code == 401


def test_cyberwave_status_uses_server_key_without_returning_it(client, monkeypatch):
    from app.routers import cyberwave

    monkeypatch.setattr(cyberwave, "CYBERWAVE_API_KEY", "test-cyberwave-secret")
    requests = []

    class FakeResponse:
        status_code = 200

        @staticmethod
        def json():
            return [{"id": "asset-1"}]

    class FakeAsyncClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, headers):
            requests.append((url, headers))
            return FakeResponse()

    monkeypatch.setattr(cyberwave.httpx, "AsyncClient", FakeAsyncClient)
    response = client.get("/api/cyberwave/status")
    assert response.status_code == 200
    assert response.json() == {
        "configured": True,
        "connected": True,
        "message": "Cyberwave workspace API connected.",
        "assets_count": 1,
    }
    assert requests[0][0] == "https://api.cyberwave.com/api/v1/assets/"
    assert requests[0][1]["Authorization"] == "Bearer test-cyberwave-secret"
    assert "test-cyberwave-secret" not in response.text
