"""Pydantic request and response schemas."""

from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field


class SettingsUpdateRequest(BaseModel):
    ai_provider: Literal["auto", "gemini", "openai", "prune", "featherless"] | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    openai_api_key: str | None = None
    openai_model: str | None = None
    preferred_language: str | None = None


class SettingsTestRequest(BaseModel):
    provider: Literal["gemini", "openai", "prune", "featherless"]
    api_key: str | None = None
    model: str | None = None


class PatientProfileUpdate(BaseModel):
    full_name: str | None = None
    age: int | None = None
    sex: str | None = None
    blood_group: str | None = None
    allergies: str | None = None
    chronic_conditions: str | None = None
    emergency_contact: str | None = None
    notes: str | None = None


class MedicationInput(BaseModel):
    name: str
    dosage: str = ""
    frequency_text: str = ""
    times: list[str] = Field(default_factory=lambda: ["08:00"])
    meal_timing: str = "anytime"
    duration_days: int | None = None
    start_date: str | None = None
    end_date: str | None = None
    instructions: str = ""


class ManualPrescriptionRequest(BaseModel):
    doctor_name: str = ""
    clinic_name: str = ""
    prescribed_date: str = ""
    diagnosis: str = ""
    notes: str = ""
    raw_text: str = ""
    medications: list[MedicationInput] = Field(default_factory=list)


class PrescriptionTextParseRequest(BaseModel):
    text: str
    save: bool = True


class DoseLogRequest(BaseModel):
    medication_id: int
    scheduled_date: str
    scheduled_time: str
    status: Literal["taken", "skipped"]
    note: str = ""


class MedicalRecordCreate(BaseModel):
    record_date: str | None = None
    record_type: str = "visit"
    title: str
    summary: str
    medications_mentioned: str = ""
    doctor_name: str = ""
    tags: str = ""


class SymptomAssessRequest(BaseModel):
    symptoms: str
    severity: str = "moderate"
    duration_text: str = ""
    language_code: str = "auto"
    save_log: bool = True


class ChatRequest(BaseModel):
    message: str
    latitude: float | None = None
    longitude: float | None = None
    preferred_language: str = "auto"


class NearbySearchResponse(BaseModel):
    latitude: float
    longitude: float
    radius_meters: int
    places: list[dict[str, Any]]
    source: str
