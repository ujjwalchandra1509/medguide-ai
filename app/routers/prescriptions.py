"""Prescription management, AI document parsing, daily schedule, and ICS export endpoints."""

from __future__ import annotations

import httpx
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile

from app.config import SUPABASE_PUBLISHABLE_KEY, SUPABASE_URL
from app.auth import UserContext, require_user
from app.models import DoseLogRequest, ManualPrescriptionRequest, PrescriptionTextParseRequest
from app.providers.factory import get_provider_for_request
from app.services.drug_label_service import review_medication_labels
from app.services.prescription_service import (
    build_schedule_for_date,
    generate_ics_calendar,
    parse_prescription_document,
    parse_prescription_text,
)
from app.dependencies import get_user_database

router = APIRouter(prefix="/api", tags=["prescriptions"])

ALLOWED_UPLOAD_MIMES = {
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "application/pdf",
}


@router.get("/prescriptions")
def list_prescriptions(active_only: bool = False, database=Depends(get_user_database)) -> dict:
    return {"prescriptions": database.list_prescriptions(active_only=active_only)}


@router.post("/prescriptions")
async def create_manual_prescription(payload: ManualPrescriptionRequest, database=Depends(get_user_database)) -> dict:
    if not payload.medications:
        raise HTTPException(status_code=400, detail="Please include at least one medication.")
    created = database.create_prescription_with_meds(
        prescription={
            "doctor_name": payload.doctor_name,
            "clinic_name": payload.clinic_name,
            "prescribed_date": payload.prescribed_date,
            "diagnosis": payload.diagnosis,
            "notes": payload.notes,
            "raw_text": payload.raw_text,
        },
        medications=[m.model_dump() for m in payload.medications],
    )
    label_review = await review_medication_labels([m.model_dump() for m in payload.medications])
    return {"prescription": created, "label_review": label_review}


@router.post("/prescriptions/upload")
async def upload_and_parse_prescription(
    request: Request,
    user: UserContext = Depends(require_user),
    database=Depends(get_user_database),
    file: UploadFile = File(...),
    save: bool = Form(True),
) -> dict:
    mime = (file.content_type or "").split(";", 1)[0].strip().lower()
    filename = file.filename or "prescription"
    if not mime or mime == "application/octet-stream":
        ext = Path(filename).suffix.lower()
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".pdf": "application/pdf",
        }
        mime = mime_map.get(ext, "")

    if mime not in ALLOWED_UPLOAD_MIMES:
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Upload a PNG, JPG, WEBP image or PDF prescription.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if len(file_bytes) > 15 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 15 MB).")

    if not SUPABASE_URL or not SUPABASE_PUBLISHABLE_KEY:
        raise HTTPException(status_code=503, detail="Supabase Storage is not configured.")
    safe_ext = Path(filename).suffix.lower() or ".bin"
    stored_name = f"{uuid.uuid4().hex}{safe_ext}"
    stored_path = f"{user.user_id}/{stored_name}"
    upload_url = f"{SUPABASE_URL}/storage/v1/object/prescriptions/{stored_path}"
    try:
        upload = httpx.post(upload_url, headers={"apikey": SUPABASE_PUBLISHABLE_KEY, "Authorization": f"Bearer {user.access_token}", "Content-Type": mime, "x-upsert": "false"}, content=file_bytes, timeout=30)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach Supabase Storage: {exc}") from exc
    if upload.is_error:
        raise HTTPException(status_code=502, detail=f"Could not store prescription in Supabase: {upload.text[:300]}")

    provider = get_provider_for_request(request, database)
    parsed = await parse_prescription_document(provider, file_bytes, mime)
    parsed["label_review"] = await review_medication_labels(parsed.get("medications") or [])

    if save and parsed.get("medications"):
        saved = database.create_prescription_with_meds(
            prescription={
                "doctor_name": parsed.get("doctor_name", ""),
                "clinic_name": parsed.get("clinic_name", ""),
                "prescribed_date": parsed.get("prescribed_date", ""),
                "diagnosis": parsed.get("diagnosis", ""),
                "notes": parsed.get("notes", ""),
                "file_path": stored_path,
            },
            medications=parsed["medications"],
        )
        return {
            "parsed": parsed,
            "saved": True,
            "prescription": saved,
            "label_review": parsed["label_review"],
        }

    return {
        "parsed": parsed,
        "saved": False,
        "file_path": str(stored_path),
        "label_review": parsed["label_review"],
    }


@router.post("/prescriptions/parse-text")
async def parse_text_prescription(payload: PrescriptionTextParseRequest, request: Request, database=Depends(get_user_database)) -> dict:
    if not payload.text.strip():
        raise HTTPException(status_code=400, detail="Prescription text cannot be empty.")
    provider = get_provider_for_request(request, database)
    parsed = await parse_prescription_text(provider, payload.text)
    parsed["label_review"] = await review_medication_labels(parsed.get("medications") or [])
    if payload.save and parsed.get("medications"):
        saved = database.create_prescription_with_meds(
            prescription={
                "doctor_name": parsed.get("doctor_name", ""),
                "clinic_name": parsed.get("clinic_name", ""),
                "prescribed_date": parsed.get("prescribed_date", ""),
                "diagnosis": parsed.get("diagnosis", ""),
                "notes": parsed.get("notes", ""),
                "raw_text": payload.text.strip(),
            },
            medications=parsed["medications"],
        )
        return {
            "parsed": parsed,
            "saved": True,
            "prescription": saved,
            "label_review": parsed["label_review"],
        }
    return {"parsed": parsed, "saved": False, "label_review": parsed["label_review"]}


@router.patch("/prescriptions/{prescription_id}/active")
def set_prescription_active(prescription_id: int, is_active: bool = Query(...), database=Depends(get_user_database)) -> dict:
    updated = database.toggle_prescription_active(prescription_id, is_active)
    if not updated:
        raise HTTPException(status_code=404, detail="Prescription not found.")
    return {"ok": True, "id": prescription_id, "is_active": is_active}


@router.delete("/prescriptions/{prescription_id}")
def delete_prescription(prescription_id: int, database=Depends(get_user_database)) -> dict:
    deleted = database.delete_prescription(prescription_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Prescription not found.")
    return {"ok": True}


@router.patch("/medications/{medication_id}/active")
def set_medication_active(medication_id: int, is_active: bool = Query(...), database=Depends(get_user_database)) -> dict:
    updated = database.toggle_medication_active(medication_id, is_active)
    if not updated:
        raise HTTPException(status_code=404, detail="Medication not found.")
    return {"ok": True, "id": medication_id, "is_active": is_active}


@router.get("/schedule")
def get_schedule(target_date: str | None = Query(default=None), database=Depends(get_user_database)) -> dict:
    try:
        return build_schedule_for_date(target_date_str=target_date, database=database)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.") from exc


@router.post("/schedule/dose")
def log_medication_dose(payload: DoseLogRequest, database=Depends(get_user_database)) -> dict:
    log = database.log_dose(
        medication_id=payload.medication_id,
        scheduled_date=payload.scheduled_date,
        scheduled_time=payload.scheduled_time,
        status=payload.status,
        note=payload.note,
    )
    return {"log": log}


@router.get("/schedule/export.ics")
def export_schedule_ics(database=Depends(get_user_database)) -> Response:
    ics_content = generate_ics_calendar(database=database)
    return Response(
        content=ics_content,
        media_type="text/calendar",
        headers={"Content-Disposition": 'attachment; filename="medguide-schedule.ics"'},
    )
