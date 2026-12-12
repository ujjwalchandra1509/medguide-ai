"""Unit tests for SQLite database, prescription schedule, and medical records context."""

from __future__ import annotations

from datetime import date, datetime, time

from app.database import Database
from app.services.prescription_service import (
    build_schedule_for_date,
    generate_ics_calendar,
    normalize_parsed_prescription,
)
from app.services.records_service import build_patient_context_text, retrieve_relevant_records


def test_settings_default_gemini_and_switch(tmp_path):
    db = Database(tmp_path / "test.db")
    db.init_db()

    settings = db.get_settings()
    assert settings["ai_provider"] == "openai"

    db.update_settings({"ai_provider": "openai", "openai_api_key": "sk-test-12345678"})
    updated = db.get_settings()
    assert updated["ai_provider"] == "openai"
    assert updated["openai_api_key"] == "sk-test-12345678"


def test_openai_environment_key_overrides_saved_key(tmp_path, monkeypatch):
    import app.database as database_module

    db = Database(tmp_path / "test.db")
    db.init_db()
    db.update_settings({"openai_api_key": "stale-saved-key"})
    monkeypatch.setattr(database_module, "ENV_OPENAI_API_KEY", "fresh-server-key")

    assert db.get_settings()["openai_api_key"] == "fresh-server-key"


def test_prescription_schedule_and_dose_logging(tmp_path):
    db = Database(tmp_path / "test.db")
    db.init_db()
    today_str = date.today().isoformat()

    created = db.create_prescription_with_meds(
        prescription={
            "doctor_name": "Dr. Mehta",
            "prescribed_date": today_str,
            "diagnosis": "Viral fever",
        },
        medications=[
            {
                "name": "Paracetamol",
                "dosage": "650mg",
                "frequency_text": "1-0-1",
                "times": ["08:00", "20:00"],
                "meal_timing": "after_food",
                "duration_days": 3,
            }
        ],
    )
    assert created["id"] == 1
    assert len(created["medications"]) == 1

    sched = build_schedule_for_date(today_str, database=db)
    assert sched["summary"]["total"] == 2
    assert sched["slots"][0]["scheduled_time"] == "08:00"
    assert sched["slots"][1]["scheduled_time"] == "20:00"

    med_id = created["medications"][0]["id"]
    db.log_dose(med_id, today_str, "08:00", "taken")
    sched_after = build_schedule_for_date(today_str, database=db)
    assert sched_after["summary"]["taken"] == 1
    assert sched_after["slots"][0]["status"] == "taken"
    assert sched_after["slots"][0]["adherence"] in {"on_time", "late"}
    assert sched_after["summary"][sched_after["slots"][0]["adherence"]] == 1

    ics = generate_ics_calendar(database=db)
    assert "BEGIN:VCALENDAR" in ics
    assert "Take Paracetamol (650mg)" in ics


def test_reminder_becomes_due_at_scheduled_time_not_early(tmp_path, monkeypatch):
    import app.services.prescription_service as prescription_service

    today = date.today()

    class FrozenDateTime(datetime):
        current = datetime.combine(today, time(10, 0))

        @classmethod
        def now(cls, tz=None):
            return cls.current

    database = Database(tmp_path / "reminder_test.db")
    database.init_db()
    database.create_prescription_with_meds(
        prescription={"prescribed_date": today.isoformat()},
        medications=[
            {
                "name": "Medicine",
                "times": ["10:15"],
                "start_date": today.isoformat(),
            }
        ],
    )
    monkeypatch.setattr(prescription_service, "datetime", FrozenDateTime)

    before_dose = build_schedule_for_date(today.isoformat(), database=database)
    assert before_dose["slots"][0]["status"] == "upcoming"

    FrozenDateTime.current = datetime.combine(today, time(10, 15))
    at_dose = build_schedule_for_date(today.isoformat(), database=database)
    assert at_dose["slots"][0]["status"] == "due_now"


def test_normalize_parsed_prescription_shorthand():
    normalized = normalize_parsed_prescription(
        {
            "doctor_name": "Dr. Rao",
            "medications": [
                {
                    "name": "Azithromycin",
                    "dosage": "500mg",
                    "frequency_text": "OD",
                    "times": [],
                    "meal_timing": "after food",
                    "duration_days": "3",
                },
                {
                    "name": "Cetirizine",
                    "dosage": "10mg",
                    "frequency_text": "HS",
                    "times": [],
                    "meal_timing": "bedtime",
                },
            ],
        }
    )
    assert normalized["medications"][0]["times"] == ["08:00"]
    assert normalized["medications"][0]["meal_timing"] == "after_food"
    assert normalized["medications"][0]["duration_days"] == 3
    assert normalized["medications"][1]["times"] == ["21:30"]


def test_records_retrieval_and_context_building(tmp_path):
    db = Database(tmp_path / "test.db")
    db.init_db()
    db.update_profile({"full_name": "Asha", "allergies": "Penicillin", "chronic_conditions": "Asthma"})
    db.create_medical_record(
        {
            "record_date": "2025-11-10",
            "record_type": "diagnosis",
            "title": "Seasonal Asthma Flare",
            "summary": "Wheezing and shortness of breath treated with inhaler.",
            "tags": "respiratory, asthma, wheezing",
        }
    )
    db.create_medical_record(
        {
            "record_date": "2025-05-01",
            "record_type": "lab",
            "title": "Routine Lipid Panel",
            "summary": "Cholesterol within normal limits.",
            "tags": "cholesterol",
        }
    )

    relevant = retrieve_relevant_records("wheezing and asthma cough", database=db, limit=1)
    assert len(relevant) == 1
    assert relevant[0]["title"] == "Seasonal Asthma Flare"

    ctx, _ = build_patient_context_text("wheezing", database=db)
    assert "Penicillin" in ctx
    assert "Seasonal Asthma Flare" in ctx
