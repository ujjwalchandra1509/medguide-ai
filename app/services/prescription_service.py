"""Prescription parsing, daily medication schedule, and ICS calendar export."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Any

from app.database import Database, db as default_db
from app.providers.base import LLMProvider, extract_json_object

PRESCRIPTION_SYSTEM_PROMPT = """You are a precise clinical prescription parser.
Extract every medication and prescription detail accurately from the doctor's prescription (image, PDF, or text).
Return ONLY valid JSON matching this exact schema:
{
  "doctor_name": "string or empty",
  "clinic_name": "string or empty",
  "prescribed_date": "YYYY-MM-DD or today's date if missing",
  "diagnosis": "string or empty",
  "notes": "string or empty",
  "medications": [
    {
      "name": "Medicine name",
      "dosage": "e.g. 500mg or 1 tablet or 5ml",
      "frequency_text": "e.g. 1-0-1 (Twice daily)",
      "times": ["08:00", "20:00"],
      "meal_timing": "before_food | after_food | with_food | empty_stomach | bedtime | anytime",
      "duration_days": 5,
      "instructions": "Specific directions from prescription"
    }
  ]
}
Rules for times:
- Always output 24-hour HH:MM strings in "times".
- Map common medical shorthand if exact hours are not written:
  - OD / 1-0-0 / morning -> ["08:00"]
  - 0-0-1 / HS / bedtime -> ["21:30"]
  - BD / BID / 1-0-1 / twice daily -> ["08:00", "20:00"]
  - TDS / TID / 1-1-1 / thrice daily -> ["08:00", "14:00", "20:00"]
  - QID / 4 times daily -> ["08:00", "12:00", "16:00", "20:00"]
  - SOS / PRN / as needed -> ["09:00"] and put "As needed (SOS)" in instructions.
- If duration_days is unclear, set null.
- Never invent medicines not present in the input."""


def normalize_time_str(raw: str) -> str | None:
    """Normalize a time string into HH:MM 24-hour format."""
    cleaned = raw.strip().upper()
    m = re.match(r"^(\d{1,2}):(\d{2})(?:\s*(AM|PM))?$", cleaned)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2))
    ampm = m.group(3)
    if ampm == "PM" and hour < 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return f"{hour:02d}:{minute:02d}"
    return None


def infer_default_times(frequency_text: str) -> list[str]:
    """Infer sensible HH:MM slots from common shorthand if times are missing."""
    ft = (frequency_text or "").upper()
    if "1-1-1-1" in ft or "QID" in ft or "4 TIMES" in ft:
        return ["08:00", "12:00", "16:00", "20:00"]
    if "1-1-1" in ft or "TDS" in ft or "TID" in ft or "THRICE" in ft or "3 TIMES" in ft:
        return ["08:00", "14:00", "20:00"]
    if "1-0-1" in ft or "BD" in ft or "BID" in ft or "TWICE" in ft or "2 TIMES" in ft:
        return ["08:00", "20:00"]
    if "0-0-1" in ft or "HS" in ft or "BEDTIME" in ft or "NIGHT" in ft:
        return ["21:30"]
    if "0-1-0" in ft or "AFTERNOON" in ft:
        return ["13:30"]
    return ["08:00"]


def normalize_parsed_prescription(parsed: dict[str, Any]) -> dict[str, Any]:
    """Sanitize AI-parsed prescription data into consistent structure."""
    today_str = date.today().isoformat()
    p_date = str(parsed.get("prescribed_date") or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", p_date):
        p_date = today_str

    valid_meals = {
        "before_food",
        "after_food",
        "with_food",
        "empty_stomach",
        "bedtime",
        "anytime",
    }

    meds_out: list[dict[str, Any]] = []
    for raw_med in parsed.get("medications") or []:
        if not isinstance(raw_med, dict):
            continue
        name = str(raw_med.get("name") or "").strip()
        if not name:
            continue
        freq_text = str(raw_med.get("frequency_text") or "").strip()
        raw_times = raw_med.get("times") or []
        norm_times = []
        if isinstance(raw_times, list):
            for t in raw_times:
                nt = normalize_time_str(str(t))
                if nt and nt not in norm_times:
                    norm_times.append(nt)
        if not norm_times:
            norm_times = infer_default_times(freq_text)
        norm_times.sort()

        meal = str(raw_med.get("meal_timing") or "anytime").strip().lower().replace(" ", "_")
        if meal not in valid_meals:
            meal = "anytime"

        duration = raw_med.get("duration_days")
        try:
            duration_int = int(duration) if duration is not None and str(duration).strip() != "" else None
            if duration_int is not None and duration_int <= 0:
                duration_int = None
        except (TypeError, ValueError):
            duration_int = None

        meds_out.append(
            {
                "name": name,
                "dosage": str(raw_med.get("dosage") or "").strip(),
                "frequency_text": freq_text,
                "times": norm_times,
                "meal_timing": meal,
                "duration_days": duration_int,
                "start_date": p_date,
                "instructions": str(raw_med.get("instructions") or "").strip(),
            }
        )

    return {
        "doctor_name": str(parsed.get("doctor_name") or "").strip(),
        "clinic_name": str(parsed.get("clinic_name") or "").strip(),
        "prescribed_date": p_date,
        "diagnosis": str(parsed.get("diagnosis") or "").strip(),
        "notes": str(parsed.get("notes") or "").strip(),
        "medications": meds_out,
    }


async def parse_prescription_document(
    provider: LLMProvider,
    file_bytes: bytes,
    mime_type: str,
) -> dict[str, Any]:
    """Use the active AI provider to extract structured schedule from an uploaded prescription."""
    prompt = (
        f"Today's date is {date.today().isoformat()}. "
        "Please read this doctor's prescription and extract all medicines, dosages, "
        "timings, meal instructions, and duration into the required JSON schema."
    )
    raw = await provider.analyze_document(
        file_bytes=file_bytes,
        mime_type=mime_type,
        prompt=prompt,
        system_prompt=PRESCRIPTION_SYSTEM_PROMPT,
        json_mode=True,
    )
    parsed = extract_json_object(raw)
    return normalize_parsed_prescription(parsed)


async def parse_prescription_text(
    provider: LLMProvider,
    text: str,
) -> dict[str, Any]:
    """Use the active AI provider to parse dictated or typed prescription text."""
    prompt = (
        f"Today's date is {date.today().isoformat()}.\n"
        f"Doctor's prescription notes:\n{text.strip()}\n\n"
        "Extract all medicines, dosages, timings, meal instructions, and duration into JSON."
    )
    raw = await provider.generate_text(
        prompt=prompt,
        system_prompt=PRESCRIPTION_SYSTEM_PROMPT,
        json_mode=True,
    )
    parsed = extract_json_object(raw)
    normalized = normalize_parsed_prescription(parsed)
    normalized["raw_text"] = text.strip()
    return normalized


def build_schedule_for_date(
    target_date_str: str | None = None,
    database: Database = default_db,
) -> dict[str, Any]:
    """Return chronological medication doses for a date with taken/due/upcoming status."""
    today_dt = date.today()
    target_str = target_date_str or today_dt.isoformat()
    target_dt = date.fromisoformat(target_str)
    now_dt = datetime.now()
    now_minutes = now_dt.hour * 60 + now_dt.minute

    meds = database.list_active_medications()
    dose_logs = database.get_dose_logs_for_date(target_str)

    slots: list[dict[str, Any]] = []
    for med in meds:
        try:
            start_dt = date.fromisoformat(med["start_date"])
        except ValueError:
            start_dt = today_dt
        if target_dt < start_dt:
            continue
        if med.get("end_date"):
            try:
                end_dt = date.fromisoformat(med["end_date"])
                if target_dt > end_dt:
                    continue
            except ValueError:
                pass

        for time_str in med.get("times") or ["08:00"]:
            norm_time = normalize_time_str(time_str) or "08:00"
            log_entry = dose_logs.get((med["id"], norm_time))
            adherence = None
            if log_entry:
                status = log_entry["status"]
                if status == "taken":
                    try:
                        scheduled_at = datetime.combine(target_dt, time.fromisoformat(norm_time))
                        logged_at = datetime.fromisoformat(log_entry["logged_at"])
                        minutes_from_schedule = (logged_at - scheduled_at).total_seconds() / 60
                        adherence = "on_time" if -20 <= minutes_from_schedule <= 60 else "late"
                    except (TypeError, ValueError):
                        adherence = "unavailable"
            elif target_dt < today_dt:
                status = "missed"
            elif target_dt > today_dt:
                status = "upcoming"
            else:
                hh, mm = map(int, norm_time.split(":"))
                slot_minutes = hh * 60 + mm
                diff = now_minutes - slot_minutes
                if 0 <= diff <= 60:
                    status = "due_now"
                elif diff < 0:
                    status = "upcoming"
                elif diff > 60:
                    status = "missed"
                else:
                    status = "upcoming"

            slots.append(
                {
                    "medication_id": med["id"],
                    "prescription_id": med.get("prescription_id"),
                    "name": med["name"],
                    "dosage": med.get("dosage", ""),
                    "frequency_text": med.get("frequency_text", ""),
                    "meal_timing": med.get("meal_timing", "anytime"),
                    "instructions": med.get("instructions", ""),
                    "doctor_name": med.get("doctor_name", ""),
                    "diagnosis": med.get("diagnosis", ""),
                    "scheduled_date": target_str,
                    "scheduled_time": norm_time,
                    "status": status,
                    "adherence": adherence,
                    "logged_at": log_entry["logged_at"] if log_entry else None,
                }
            )

    slots.sort(key=lambda s: (s["scheduled_time"], s["name"].lower()))

    summary = {
        "total": len(slots),
        "taken": sum(1 for s in slots if s["status"] == "taken"),
        "on_time": sum(1 for s in slots if s["adherence"] == "on_time"),
        "late": sum(1 for s in slots if s["adherence"] == "late"),
        "due_now": sum(1 for s in slots if s["status"] == "due_now"),
        "upcoming": sum(1 for s in slots if s["status"] == "upcoming"),
        "missed": sum(1 for s in slots if s["status"] == "missed"),
        "skipped": sum(1 for s in slots if s["status"] == "skipped"),
    }
    return {"date": target_str, "summary": summary, "slots": slots}


def generate_ics_calendar(database: Database = default_db) -> str:
    """Export active medication schedule as an iCalendar (.ics) file for 7 days."""
    meds = database.list_active_medications()
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//MedGuide AI//Medication Schedule//EN",
        "CALSCALE:GREGORIAN",
    ]
    today_dt = date.today()
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")

    for offset in range(7):
        day = today_dt + timedelta(days=offset)
        day_str = day.strftime("%Y%m%d")
        for med in meds:
            try:
                start_dt = date.fromisoformat(med["start_date"])
                if day < start_dt:
                    continue
            except ValueError:
                pass
            if med.get("end_date"):
                try:
                    if day > date.fromisoformat(med["end_date"]):
                        continue
                except ValueError:
                    pass

            for idx, t in enumerate(med.get("times") or ["08:00"]):
                norm_t = normalize_time_str(t) or "08:00"
                hhmm = norm_t.replace(":", "") + "00"
                meal_label = med.get("meal_timing", "anytime").replace("_", " ")
                summary = f"Take {med['name']} ({med.get('dosage', '')})".strip()
                desc = f"Meal timing: {meal_label}. {med.get('instructions', '')}".strip()
                lines.extend(
                    [
                        "BEGIN:VEVENT",
                        f"UID:med-{med['id']}-{day_str}-{idx}@medguide.local",
                        f"DTSTAMP:{stamp}",
                        f"DTSTART:{day_str}T{hhmm}",
                        "DURATION:PT15M",
                        f"SUMMARY:{summary}",
                        f"DESCRIPTION:{desc}",
                        "END:VEVENT",
                    ]
                )

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
