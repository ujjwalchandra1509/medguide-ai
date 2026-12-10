"""Patient profile, medical records, and symptom assessment endpoints."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request

from app.database import db
from app.models import MedicalRecordCreate, PatientProfileUpdate, SymptomAssessRequest
from app.providers.factory import get_provider_for_request
from app.services.records_service import assess_symptoms_with_ai

router = APIRouter(prefix="/api", tags=["records"])


@router.get("/profile")
def get_patient_profile() -> dict:
    return {"profile": db.get_profile()}


@router.put("/profile")
def update_patient_profile(payload: PatientProfileUpdate) -> dict:
    updated = db.update_profile(payload.model_dump(exclude_unset=True))
    return {"profile": updated}


@router.get("/records")
def list_medical_records(q: str = Query(default="")) -> dict:
    return {"records": db.list_medical_records(query=q)}


@router.post("/records")
def create_medical_record(payload: MedicalRecordCreate) -> dict:
    if not payload.title.strip() or not payload.summary.strip():
        raise HTTPException(status_code=400, detail="Record title and summary are required.")
    rec = db.create_medical_record(payload.model_dump())
    return {"record": rec}


@router.delete("/records/{record_id}")
def delete_medical_record(record_id: int) -> dict:
    if not db.delete_medical_record(record_id):
        raise HTTPException(status_code=404, detail="Medical record not found.")
    return {"ok": True}


@router.get("/symptoms")
def list_symptom_logs(limit: int = Query(default=20, ge=1, le=100)) -> dict:
    return {"symptoms": db.list_symptom_logs(limit=limit)}


@router.post("/symptoms/assess")
async def assess_symptoms(payload: SymptomAssessRequest, request: Request) -> dict:
    if not payload.symptoms.strip():
        raise HTTPException(status_code=400, detail="Please describe your symptoms.")
    provider = get_provider_for_request(request, db)
    assessment = await assess_symptoms_with_ai(
        provider=provider,
        symptoms=payload.symptoms.strip(),
        severity=payload.severity,
        duration_text=payload.duration_text,
        language_code=payload.language_code,
        save_log=payload.save_log,
        database=db,
    )
    return {"assessment": assessment}
