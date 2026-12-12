"""Patient profile, medical records, and symptom assessment endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.models import MedicalRecordCreate, PatientProfileUpdate, SymptomAssessRequest
from app.providers.factory import get_provider_for_request
from app.services.records_service import assess_symptoms_with_ai
from app.dependencies import get_user_database

router = APIRouter(prefix="/api", tags=["records"])


@router.get("/profile")
def get_patient_profile(database=Depends(get_user_database)) -> dict:
    return {"profile": database.get_profile()}


@router.put("/profile")
def update_patient_profile(payload: PatientProfileUpdate, database=Depends(get_user_database)) -> dict:
    updated = database.update_profile(payload.model_dump(exclude_unset=True))
    return {"profile": updated}


@router.get("/records")
def list_medical_records(q: str = Query(default=""), database=Depends(get_user_database)) -> dict:
    return {"records": database.list_medical_records(query=q)}


@router.post("/records")
def create_medical_record(payload: MedicalRecordCreate, database=Depends(get_user_database)) -> dict:
    if not payload.title.strip() or not payload.summary.strip():
        raise HTTPException(status_code=400, detail="Record title and summary are required.")
    rec = database.create_medical_record(payload.model_dump())
    return {"record": rec}


@router.delete("/records/{record_id}")
def delete_medical_record(record_id: int, database=Depends(get_user_database)) -> dict:
    if not database.delete_medical_record(record_id):
        raise HTTPException(status_code=404, detail="Medical record not found.")
    return {"ok": True}


@router.get("/symptoms")
def list_symptom_logs(limit: int = Query(default=20, ge=1, le=100), database=Depends(get_user_database)) -> dict:
    return {"symptoms": database.list_symptom_logs(limit=limit)}


@router.post("/symptoms/assess")
async def assess_symptoms(payload: SymptomAssessRequest, request: Request, database=Depends(get_user_database)) -> dict:
    if not payload.symptoms.strip():
        raise HTTPException(status_code=400, detail="Please describe your symptoms.")
    provider = get_provider_for_request(request, database)
    assessment = await assess_symptoms_with_ai(
        provider=provider,
        symptoms=payload.symptoms.strip(),
        severity=payload.severity,
        duration_text=payload.duration_text,
        language_code=payload.language_code,
        save_log=payload.save_log,
        database=database,
    )
    return {"assessment": assessment}
