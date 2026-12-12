"""User-scoped persistence using Supabase PostgREST and the user's JWT (RLS enforced)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import httpx

from app.auth import UserContext
from app.config import DEFAULT_AI_PROVIDER, DEFAULT_OPENAI_MODEL, ENV_OPENAI_API_KEY, SUPABASE_PUBLISHABLE_KEY, SUPABASE_URL
from app.database import _now_iso


class SupabaseDatabase:
    def __init__(self, user: UserContext) -> None:
        self.user = user

    def _request(self, method: str, table: str, **kwargs: Any) -> list[dict[str, Any]]:
        if not SUPABASE_URL or not SUPABASE_PUBLISHABLE_KEY:
            raise RuntimeError("Supabase is not configured. Set SUPABASE_URL and SUPABASE_PUBLISHABLE_KEY.")
        headers = {
            "apikey": SUPABASE_PUBLISHABLE_KEY,
            "Authorization": f"Bearer {self.user.access_token}",
            "Content-Type": "application/json",
        }
        extra_headers = kwargs.pop("headers", {})
        headers.update(extra_headers)
        try:
            response = httpx.request(
                method,
                f"{SUPABASE_URL}/rest/v1/{table}",
                headers=headers,
                params=kwargs.pop("params", None),
                json=kwargs.pop("json", None),
                timeout=20,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError(f"Could not reach Supabase: {exc}") from exc
        if response.is_error:
            try:
                message = response.json().get("message") or response.json().get("hint") or response.text
            except ValueError:
                message = response.text
            raise RuntimeError(f"Supabase request failed ({response.status_code}): {message}")
        if not response.content:
            return []
        body = response.json()
        return body if isinstance(body, list) else []

    def _select(self, table: str, select: str = "*", **params: Any) -> list[dict[str, Any]]:
        return self._request("GET", table, params={"select": select, **params})

    def _insert(self, table: str, data: dict[str, Any], select: str = "*") -> dict[str, Any]:
        rows = self._request("POST", table, json={"user_id": self.user.user_id, **data}, params={"select": select}, headers={"Prefer": "return=representation"})
        return rows[0] if rows else {}

    def _patch(self, table: str, filters: dict[str, str], data: dict[str, Any]) -> list[dict[str, Any]]:
        return self._request("PATCH", table, params=filters, json=data, headers={"Prefer": "return=representation"})

    def get_settings(self) -> dict[str, str]:
        rows = self._select("user_settings", "key,value")
        settings = {r["key"]: r["value"] for r in rows}
        settings.setdefault("gemini_api_key", "")
        settings.setdefault("openai_api_key", "")
        if ENV_OPENAI_API_KEY:
            settings["openai_api_key"] = ENV_OPENAI_API_KEY
        settings.setdefault("ai_provider", DEFAULT_AI_PROVIDER)
        settings.setdefault("gemini_model", "gemini-2.5-flash")
        settings.setdefault("openai_model", DEFAULT_OPENAI_MODEL)
        settings.setdefault("preferred_language", "auto")
        return settings

    def update_settings(self, updates: dict[str, str]) -> dict[str, str]:
        for key, value in updates.items():
            self._request("POST", "user_settings", params={"on_conflict": "user_id,key"}, json={"user_id": self.user.user_id, "key": key, "value": value, "updated_at": _now_iso()}, headers={"Prefer": "resolution=merge-duplicates,return=minimal"})
        return self.get_settings()

    def get_profile(self) -> dict[str, Any]:
        rows = self._select("patient_profiles", "user_id,full_name,age,sex,blood_group,allergies,chronic_conditions,emergency_contact,notes,updated_at", user_id=f"eq.{self.user.user_id}", limit="1")
        if rows:
            return rows[0]
        profile = self._insert("patient_profiles", {"full_name": ""})
        return {**profile, "id": 1}

    def update_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        self.get_profile()
        updated = self._patch("patient_profiles", {"user_id": f"eq.{self.user.user_id}"}, {**data, "updated_at": _now_iso()})
        return updated[0] if updated else self.get_profile()

    def create_prescription_with_meds(self, prescription: dict[str, Any], medications: list[dict[str, Any]]) -> dict[str, Any]:
        item = self._insert("prescriptions", {
            "doctor_name": prescription.get("doctor_name", ""), "clinic_name": prescription.get("clinic_name", ""),
            "prescribed_date": prescription.get("prescribed_date") or date.today().isoformat(), "diagnosis": prescription.get("diagnosis", ""),
            "raw_text": prescription.get("raw_text", ""), "file_path": prescription.get("file_path", ""), "notes": prescription.get("notes", ""), "is_active": True,
        })
        if not item:
            raise RuntimeError("Supabase did not return the new prescription record.")
        for med in medications:
            start = med.get("start_date") or prescription.get("prescribed_date") or date.today().isoformat()
            end = med.get("end_date")
            if not end and med.get("duration_days"):
                try:
                    end = (date.fromisoformat(start) + timedelta(days=int(med["duration_days"]) - 1)).isoformat()
                except ValueError:
                    pass
            self._insert("medications", {
                "prescription_id": item["id"], "name": med["name"], "dosage": med.get("dosage", ""),
                "frequency_text": med.get("frequency_text", ""), "times": med.get("times") or ["08:00"],
                "meal_timing": med.get("meal_timing", "anytime"), "duration_days": med.get("duration_days"),
                "start_date": start, "end_date": end, "instructions": med.get("instructions", ""), "is_active": True,
            })
        return self.get_prescription(item["id"]) or item

    def get_prescription(self, prescription_id: int) -> dict[str, Any] | None:
        rows = self._select("prescriptions", id=f"eq.{prescription_id}", limit="1")
        if not rows: return None
        item = rows[0]
        item["medications"] = self._select("medications", prescription_id=f"eq.{prescription_id}", order="id.asc")
        return item

    def list_prescriptions(self, active_only: bool = False) -> list[dict[str, Any]]:
        rows = self._select("prescriptions", **({"is_active": "eq.true"} if active_only else {}), order="id.desc")
        for item in rows:
            item["medications"] = self._select("medications", prescription_id=f"eq.{item['id']}", order="id.asc")
        return rows

    def toggle_prescription_active(self, prescription_id: int, is_active: bool) -> bool:
        changed = self._patch("prescriptions", {"id": f"eq.{prescription_id}"}, {"is_active": is_active})
        self._patch("medications", {"prescription_id": f"eq.{prescription_id}"}, {"is_active": is_active})
        return bool(changed)

    def delete_prescription(self, prescription_id: int) -> bool:
        rows = self._request("DELETE", "prescriptions", params={"id": f"eq.{prescription_id}"}, headers={"Prefer": "return=representation"})
        return bool(rows)

    def toggle_medication_active(self, medication_id: int, is_active: bool) -> bool:
        return bool(self._patch("medications", {"id": f"eq.{medication_id}"}, {"is_active": is_active}))

    def list_active_medications(self) -> list[dict[str, Any]]:
        meds = self._select("medications", is_active="eq.true", order="id.asc")
        prescriptions = {p["id"]: p for p in self.list_prescriptions(active_only=True)}
        result = []
        for med in meds:
            p = prescriptions.get(med.get("prescription_id"))
            if med.get("prescription_id") and not p: continue
            med["times"] = med.get("times") or ["08:00"]
            med["doctor_name"] = (p or {}).get("doctor_name", "")
            med["diagnosis"] = (p or {}).get("diagnosis", "")
            result.append(med)
        return result

    def log_dose(self, medication_id: int, scheduled_date: str, scheduled_time: str, status: str, note: str = "") -> dict[str, Any]:
        row = {"user_id": self.user.user_id, "medication_id": medication_id, "scheduled_date": scheduled_date, "scheduled_time": scheduled_time, "status": status, "note": note, "logged_at": _now_iso()}
        result = self._request("POST", "dose_logs", params={"on_conflict": "medication_id,scheduled_date,scheduled_time", "select": "*"}, json=row, headers={"Prefer": "resolution=merge-duplicates,return=representation"})
        return result[0] if result else {}

    def get_dose_logs_for_date(self, target_date: str) -> dict[tuple[int, str], dict[str, Any]]:
        rows = self._select("dose_logs", scheduled_date=f"eq.{target_date}")
        return {(r["medication_id"], r["scheduled_time"]): r for r in rows}

    def create_medical_record(self, data: dict[str, Any]) -> dict[str, Any]:
        return self._insert("medical_records", {**data, "record_date": data.get("record_date") or date.today().isoformat()})

    def list_medical_records(self, query: str = "") -> list[dict[str, Any]]:
        params: dict[str, str] = {"order": "record_date.desc,id.desc"}
        if query.strip():
            term = query.strip().replace(",", " ").replace("(", " ").replace(")", " ")
            params["or"] = f"(title.ilike.*{term}*,summary.ilike.*{term}*,tags.ilike.*{term}*,medications_mentioned.ilike.*{term}*)"
        return self._select("medical_records", **params)

    def delete_medical_record(self, record_id: int) -> bool:
        return bool(self._request("DELETE", "medical_records", params={"id": f"eq.{record_id}"}, headers={"Prefer": "return=representation"}))

    def create_symptom_log(self, data: dict[str, Any]) -> dict[str, Any]:
        item = self._insert("symptom_logs", {**data, "related_record_ids": data.get("related_record_ids", [])})
        if not item:
            item = {**data, "id": None, "created_at": _now_iso()}
        item["related_record_ids"] = item.get("related_record_ids") or []
        return item

    def list_symptom_logs(self, limit: int = 20) -> list[dict[str, Any]]:
        return self._select("symptom_logs", order="id.desc", limit=str(limit))

    def add_chat_message(self, role: str, content: str, language_code: str = "en", provider: str = "gemini", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        item = self._insert("chat_messages", {"role": role, "content": content, "language_code": language_code, "provider": provider, "metadata": metadata or {}})
        if not item:
            item = {"role": role, "content": content, "language_code": language_code, "provider": provider, "metadata": metadata or {}, "created_at": _now_iso()}
        item["metadata"] = item.get("metadata") or {}
        return item

    def list_chat_messages(self, limit: int = 30) -> list[dict[str, Any]]:
        return list(reversed(self._select("chat_messages", order="id.desc", limit=str(limit))))

    def clear_chat_messages(self) -> None:
        self._request("DELETE", "chat_messages", params={"user_id": f"eq.{self.user.user_id}"})
