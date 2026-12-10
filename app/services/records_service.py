"""Patient medical records context retrieval and symptom recommendation engine."""

from __future__ import annotations

import re
from typing import Any

from app.database import Database, db as default_db
from app.providers.base import LLMProvider, extract_json_object
from app.services.prescription_service import build_schedule_for_date

SYMPTOM_SYSTEM_PROMPT = """You are MedGuide AI, a careful, empathetic clinical health assistant.
Your job is to evaluate the user's reported symptoms using:
1. Their patient profile (age, sex, allergies, chronic conditions)
2. Their relevant previous medical records
3. Their active prescribed medications

SAFETY RULES:
- Never diagnose definitively; frame possibilities clearly as informational guidance to discuss with a doctor.
- Always check the patient's listed ALLERGIES and ACTIVE MEDICATIONS before suggesting any over-the-counter comfort measures.
- Highlight urgent red-flag symptoms immediately when present.
- Respond in the SAME language as the user's symptom description (unless a specific language is requested).
- Return ONLY valid JSON matching this schema:
{
  "language_code": "BCP-47 tag such as en-US, hi-IN, es-ES",
  "urgency_level": "emergency | urgent | routine | self_care",
  "should_visit_clinic": true,
  "related_record_ids": [1, 2],
  "summary": "Clear explanation connecting their symptoms with relevant past records and active meds",
  "recommendations": ["Actionable safe step 1", "Actionable safe step 2"],
  "medication_cautions": ["Any interaction or allergy note based on current meds/records"],
  "red_flags": ["Warning sign requiring immediate emergency care"],
  "disclaimer": "Brief non-diagnostic medical disclaimer in the user's language"
}"""


def _tokenize(text: str) -> set[str]:
    return {w for w in re.findall(r"[\w]+", text.lower()) if len(w) >= 3}


def retrieve_relevant_records(
    query_text: str,
    database: Database = default_db,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Retrieve the most relevant previous medical records for a query or symptom description."""
    records = database.list_medical_records()
    if len(records) <= limit:
        return records

    q_tokens = _tokenize(query_text)
    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, rec in enumerate(records):
        haystack = " ".join(
            [
                rec.get("title", ""),
                rec.get("summary", ""),
                rec.get("tags", ""),
                rec.get("medications_mentioned", ""),
                rec.get("record_type", ""),
            ]
        )
        overlap = len(q_tokens & _tokenize(haystack))
        # Prefer higher keyword overlap, then newer records (smaller idx)
        scored.append((overlap, -idx, rec))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored[:limit]]


def build_patient_context_text(
    query_text: str = "",
    database: Database = default_db,
) -> tuple[str, list[dict[str, Any]]]:
    """Assemble a concise, comprehensive patient context block for AI prompts."""
    profile = database.get_profile()
    today_schedule = build_schedule_for_date(database=database)
    active_meds = database.list_active_medications()
    relevant_records = retrieve_relevant_records(query_text, database=database)
    recent_symptoms = database.list_symptom_logs(limit=5)

    lines = ["=== PATIENT PROFILE ==="]
    lines.append(
        f"Name: {profile.get('full_name') or 'Not provided'} | "
        f"Age: {profile.get('age') or 'Unknown'} | "
        f"Sex: {profile.get('sex') or 'Unknown'} | "
        f"Blood Group: {profile.get('blood_group') or 'Unknown'}"
    )
    lines.append(f"Allergies: {profile.get('allergies') or 'None recorded'}")
    lines.append(f"Chronic Conditions: {profile.get('chronic_conditions') or 'None recorded'}")
    if profile.get("notes"):
        lines.append(f"Profile Notes: {profile['notes']}")

    lines.append("\n=== ACTIVE PRESCRIBED MEDICATIONS ===")
    if active_meds:
        for m in active_meds:
            lines.append(
                f"- {m['name']} ({m.get('dosage', '')}) | Times: {', '.join(m.get('times', []))} | "
                f"Meal: {m.get('meal_timing', 'anytime')} | Doctor: {m.get('doctor_name', '')} | "
                f"Instructions: {m.get('instructions', '')}"
            )
    else:
        lines.append("No active prescriptions recorded.")

    lines.append(f"\n=== TODAY'S SCHEDULE ({today_schedule['date']}) ===")
    if today_schedule["slots"]:
        for slot in today_schedule["slots"]:
            lines.append(
                f"- {slot['scheduled_time']} | {slot['name']} {slot['dosage']} "
                f"[{slot['meal_timing']}] -> Status: {slot['status']}"
            )
    else:
        lines.append("No doses scheduled for today.")

    lines.append("\n=== RELEVANT PREVIOUS MEDICAL RECORDS ===")
    if relevant_records:
        for rec in relevant_records:
            lines.append(
                f"- [Record #{rec['id']}] ({rec['record_date']} | {rec['record_type']}) "
                f"{rec['title']}: {rec['summary']} "
                f"(Meds: {rec.get('medications_mentioned', '')}; Tags: {rec.get('tags', '')})"
            )
    else:
        lines.append("No previous medical records stored yet.")

    lines.append("\n=== RECENT SYMPTOM LOGS ===")
    if recent_symptoms:
        for s in recent_symptoms:
            lines.append(
                f"- ({s['created_at']}) {s['symptoms']} [severity: {s['severity']}, urgency: {s['urgency_level']}]"
            )
    else:
        lines.append("No recent symptom logs.")

    return "\n".join(lines), relevant_records


async def assess_symptoms_with_ai(
    provider: LLMProvider,
    symptoms: str,
    severity: str = "moderate",
    duration_text: str = "",
    language_code: str = "auto",
    save_log: bool = True,
    database: Database = default_db,
) -> dict[str, Any]:
    """Evaluate symptoms against past medical records and active medications."""
    context_text, relevant_records = build_patient_context_text(symptoms, database=database)
    lang_hint = (
        "Detect the language of the symptom description and reply in that same language."
        if not language_code or language_code == "auto"
        else f"Respond in language '{language_code}'."
    )

    prompt = (
        f"{context_text}\n\n"
        f"=== CURRENT SYMPTOM REPORT ===\n"
        f"Symptoms: {symptoms}\n"
        f"Severity: {severity}\n"
        f"Duration: {duration_text or 'Not specified'}\n"
        f"Language instruction: {lang_hint}\n\n"
        "Analyze these symptoms in light of the patient's previous medical records, allergies, and active medicines."
    )

    raw = await provider.generate_text(
        prompt=prompt,
        system_prompt=SYMPTOM_SYSTEM_PROMPT,
        json_mode=True,
    )
    parsed = extract_json_object(raw)

    valid_ids = {r["id"] for r in relevant_records}
    related_ids = [
        int(rid)
        for rid in (parsed.get("related_record_ids") or [])
        if str(rid).isdigit() and int(rid) in valid_ids
    ]

    result = {
        "language_code": str(parsed.get("language_code") or "en-US"),
        "urgency_level": str(parsed.get("urgency_level") or "routine"),
        "should_visit_clinic": bool(parsed.get("should_visit_clinic", False)),
        "related_record_ids": related_ids,
        "related_records": [r for r in relevant_records if r["id"] in related_ids],
        "summary": str(parsed.get("summary") or ""),
        "recommendations": [str(x) for x in (parsed.get("recommendations") or [])],
        "medication_cautions": [str(x) for x in (parsed.get("medication_cautions") or [])],
        "red_flags": [str(x) for x in (parsed.get("red_flags") or [])],
        "disclaimer": str(
            parsed.get("disclaimer")
            or "This guidance is informational only and does not replace a licensed doctor."
        ),
    }

    if save_log:
        saved = database.create_symptom_log(
            {
                "symptoms": symptoms,
                "severity": severity,
                "duration_text": duration_text,
                "language_code": result["language_code"],
                "related_record_ids": related_ids,
                "ai_recommendation": result["summary"],
                "urgency_level": result["urgency_level"],
            }
        )
        result["symptom_log_id"] = saved["id"]

    return result
