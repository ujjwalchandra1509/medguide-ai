"""SQLite persistence layer for MedGuide AI."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

from app.config import (
    DB_PATH,
    DEFAULT_AI_PROVIDER,
    DEFAULT_GEMINI_MODEL,
    DEFAULT_OPENAI_MODEL,
    ENV_GEMINI_API_KEY,
    ENV_OPENAI_API_KEY,
    ensure_directories,
)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    """Thread-safe lightweight SQLite wrapper with explicit schema management."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DB_PATH
        self._initialized_paths: set[str] = set()
        self._initializing = False

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        resolved_key = str(self.db_path)
        if resolved_key not in self._initialized_paths and not self._initializing:
            self.init_db()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(resolved_key, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        resolved_key = str(self.db_path)
        if self._initializing:
            return
        self._initializing = True
        try:
            ensure_directories()
            with self.connect() as conn:
                self._create_schema_and_defaults(conn)
            self._initialized_paths.add(resolved_key)
        finally:
            self._initializing = False

    def _create_schema_and_defaults(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS patient_profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    full_name TEXT NOT NULL DEFAULT '',
                    age INTEGER,
                    sex TEXT NOT NULL DEFAULT '',
                    blood_group TEXT NOT NULL DEFAULT '',
                    allergies TEXT NOT NULL DEFAULT '',
                    chronic_conditions TEXT NOT NULL DEFAULT '',
                    emergency_contact TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS prescriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doctor_name TEXT NOT NULL DEFAULT '',
                    clinic_name TEXT NOT NULL DEFAULT '',
                    prescribed_date TEXT NOT NULL DEFAULT '',
                    diagnosis TEXT NOT NULL DEFAULT '',
                    raw_text TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS medications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    prescription_id INTEGER REFERENCES prescriptions(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    dosage TEXT NOT NULL DEFAULT '',
                    frequency_text TEXT NOT NULL DEFAULT '',
                    times_json TEXT NOT NULL DEFAULT '["08:00"]',
                    meal_timing TEXT NOT NULL DEFAULT 'anytime',
                    duration_days INTEGER,
                    start_date TEXT NOT NULL,
                    end_date TEXT,
                    instructions TEXT NOT NULL DEFAULT '',
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS dose_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    medication_id INTEGER NOT NULL REFERENCES medications(id) ON DELETE CASCADE,
                    scheduled_date TEXT NOT NULL,
                    scheduled_time TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('taken', 'skipped')),
                    logged_at TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    UNIQUE(medication_id, scheduled_date, scheduled_time)
                );

                CREATE TABLE IF NOT EXISTS medical_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_date TEXT NOT NULL,
                    record_type TEXT NOT NULL DEFAULT 'visit',
                    title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    medications_mentioned TEXT NOT NULL DEFAULT '',
                    doctor_name TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS symptom_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symptoms TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'moderate',
                    duration_text TEXT NOT NULL DEFAULT '',
                    language_code TEXT NOT NULL DEFAULT 'en',
                    related_record_ids_json TEXT NOT NULL DEFAULT '[]',
                    ai_recommendation TEXT NOT NULL DEFAULT '',
                    urgency_level TEXT NOT NULL DEFAULT 'routine',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chat_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    language_code TEXT NOT NULL DEFAULT 'en',
                    provider TEXT NOT NULL DEFAULT 'gemini',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
            """
        )

        now = _now_iso()
        defaults = {
            "ai_provider": DEFAULT_AI_PROVIDER if DEFAULT_AI_PROVIDER in ("gemini", "openai") else "openai",
            "gemini_api_key": ENV_GEMINI_API_KEY,
            "gemini_model": DEFAULT_GEMINI_MODEL,
            "openai_api_key": ENV_OPENAI_API_KEY,
            "openai_model": DEFAULT_OPENAI_MODEL,
            "preferred_language": "auto",
        }
        for key, val in defaults.items():
            conn.execute(
                """
                INSERT OR IGNORE INTO app_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, val, now),
            )

        conn.execute(
            """
            INSERT OR IGNORE INTO patient_profile (id, updated_at)
            VALUES (1, ?)
            """,
            (now,),
        )

    # ---- Settings ----
    def get_settings(self) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
        settings = {r["key"]: r["value"] for r in rows}
        # Server environment keys take precedence over keys saved in the local database.
        if not settings.get("gemini_api_key") and ENV_GEMINI_API_KEY:
            settings["gemini_api_key"] = ENV_GEMINI_API_KEY
        if ENV_OPENAI_API_KEY:
            settings["openai_api_key"] = ENV_OPENAI_API_KEY
        settings["openai_model"] = DEFAULT_OPENAI_MODEL
        return settings

    def update_settings(self, updates: dict[str, str]) -> dict[str, str]:
        now = _now_iso()
        with self.connect() as conn:
            for key, value in updates.items():
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                    """,
                    (key, value, now),
                )
        return self.get_settings()

    # ---- Patient Profile ----
    def get_profile(self) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM patient_profile WHERE id = 1").fetchone()
        return dict(row) if row else {}

    def update_profile(self, data: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "full_name",
            "age",
            "sex",
            "blood_group",
            "allergies",
            "chronic_conditions",
            "emergency_contact",
            "notes",
        }
        filtered = {k: v for k, v in data.items() if k in allowed}
        if not filtered:
            return self.get_profile()
        filtered["updated_at"] = _now_iso()
        set_clause = ", ".join(f"{k} = ?" for k in filtered)
        values = list(filtered.values())
        with self.connect() as conn:
            conn.execute(f"UPDATE patient_profile SET {set_clause} WHERE id = 1", values)
        return self.get_profile()

    # ---- Prescriptions & Medications ----
    def create_prescription_with_meds(
        self,
        prescription: dict[str, Any],
        medications: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = _now_iso()
        today_str = date.today().isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO prescriptions (
                    doctor_name, clinic_name, prescribed_date, diagnosis,
                    raw_text, file_path, notes, is_active, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    prescription.get("doctor_name", ""),
                    prescription.get("clinic_name", ""),
                    prescription.get("prescribed_date") or today_str,
                    prescription.get("diagnosis", ""),
                    prescription.get("raw_text", ""),
                    prescription.get("file_path", ""),
                    prescription.get("notes", ""),
                    now,
                ),
            )
            prescription_id = cur.lastrowid

            for med in medications:
                start_date_str = med.get("start_date") or prescription.get("prescribed_date") or today_str
                duration_days = med.get("duration_days")
                end_date_str = med.get("end_date")
                if not end_date_str and duration_days:
                    try:
                        start_dt = date.fromisoformat(start_date_str)
                        end_date_str = (start_dt + timedelta(days=int(duration_days) - 1)).isoformat()
                    except ValueError:
                        end_date_str = None

                times = med.get("times") or ["08:00"]
                conn.execute(
                    """
                    INSERT INTO medications (
                        prescription_id, name, dosage, frequency_text, times_json,
                        meal_timing, duration_days, start_date, end_date,
                        instructions, is_active, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        prescription_id,
                        med["name"],
                        med.get("dosage", ""),
                        med.get("frequency_text", ""),
                        json.dumps(times),
                        med.get("meal_timing", "anytime"),
                        duration_days,
                        start_date_str,
                        end_date_str,
                        med.get("instructions", ""),
                        now,
                    ),
                )

        return self.get_prescription(prescription_id)  # type: ignore[arg-type]

    def get_prescription(self, prescription_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            p_row = conn.execute(
                "SELECT * FROM prescriptions WHERE id = ?", (prescription_id,)
            ).fetchone()
            if not p_row:
                return None
            med_rows = conn.execute(
                "SELECT * FROM medications WHERE prescription_id = ? ORDER BY id ASC",
                (prescription_id,),
            ).fetchall()
        p_dict = dict(p_row)
        p_dict["medications"] = [self._hydrate_med(r) for r in med_rows]
        return p_dict

    def list_prescriptions(self, active_only: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM prescriptions"
        if active_only:
            query += " WHERE is_active = 1"
        query += " ORDER BY id DESC"
        with self.connect() as conn:
            p_rows = conn.execute(query).fetchall()
            results = []
            for p_row in p_rows:
                p_dict = dict(p_row)
                med_rows = conn.execute(
                    "SELECT * FROM medications WHERE prescription_id = ? ORDER BY id ASC",
                    (p_dict["id"],),
                ).fetchall()
                p_dict["medications"] = [self._hydrate_med(r) for r in med_rows]
                results.append(p_dict)
        return results

    def toggle_prescription_active(self, prescription_id: int, is_active: bool) -> bool:
        val = 1 if is_active else 0
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE prescriptions SET is_active = ? WHERE id = ?",
                (val, prescription_id),
            )
            conn.execute(
                "UPDATE medications SET is_active = ? WHERE prescription_id = ?",
                (val, prescription_id),
            )
        return cur.rowcount > 0

    def delete_prescription(self, prescription_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM prescriptions WHERE id = ?", (prescription_id,))
        return cur.rowcount > 0

    def toggle_medication_active(self, medication_id: int, is_active: bool) -> bool:
        val = 1 if is_active else 0
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE medications SET is_active = ? WHERE id = ?",
                (val, medication_id),
            )
        return cur.rowcount > 0

    def list_active_medications(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.*, p.doctor_name, p.diagnosis
                FROM medications m
                LEFT JOIN prescriptions p ON p.id = m.prescription_id
                WHERE m.is_active = 1 AND (p.is_active IS NULL OR p.is_active = 1)
                ORDER BY m.id ASC
                """
            ).fetchall()
        return [self._hydrate_med(r) for r in rows]

    def log_dose(
        self,
        medication_id: int,
        scheduled_date: str,
        scheduled_time: str,
        status: str,
        note: str = "",
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO dose_logs (medication_id, scheduled_date, scheduled_time, status, logged_at, note)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(medication_id, scheduled_date, scheduled_time)
                DO UPDATE SET status = excluded.status, logged_at = excluded.logged_at, note = excluded.note
                """,
                (medication_id, scheduled_date, scheduled_time, status, now, note),
            )
            row = conn.execute(
                """
                SELECT * FROM dose_logs
                WHERE medication_id = ? AND scheduled_date = ? AND scheduled_time = ?
                """,
                (medication_id, scheduled_date, scheduled_time),
            ).fetchone()
        return dict(row)

    def get_dose_logs_for_date(self, target_date: str) -> dict[tuple[int, str], dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM dose_logs WHERE scheduled_date = ?", (target_date,)
            ).fetchall()
        return {(r["medication_id"], r["scheduled_time"]): dict(r) for r in rows}

    @staticmethod
    def _hydrate_med(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["times"] = json.loads(d.pop("times_json", '["08:00"]'))
        except json.JSONDecodeError:
            d["times"] = ["08:00"]
        d["is_active"] = bool(d.get("is_active", 1))
        return d

    # ---- Medical Records & Symptoms ----
    def create_medical_record(self, data: dict[str, Any]) -> dict[str, Any]:
        now = _now_iso()
        record_date = data.get("record_date") or date.today().isoformat()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO medical_records (
                    record_date, record_type, title, summary,
                    medications_mentioned, doctor_name, tags, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_date,
                    data.get("record_type", "visit"),
                    data["title"],
                    data["summary"],
                    data.get("medications_mentioned", ""),
                    data.get("doctor_name", ""),
                    data.get("tags", ""),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM medical_records WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return dict(row)

    def list_medical_records(self, query: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            if query.strip():
                like = f"%{query.strip()}%"
                rows = conn.execute(
                    """
                    SELECT * FROM medical_records
                    WHERE title LIKE ? OR summary LIKE ? OR tags LIKE ? OR medications_mentioned LIKE ?
                    ORDER BY record_date DESC, id DESC
                    """,
                    (like, like, like, like),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM medical_records ORDER BY record_date DESC, id DESC"
                ).fetchall()
        return [dict(r) for r in rows]

    def delete_medical_record(self, record_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM medical_records WHERE id = ?", (record_id,))
        return cur.rowcount > 0

    def create_symptom_log(self, data: dict[str, Any]) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO symptom_logs (
                    symptoms, severity, duration_text, language_code,
                    related_record_ids_json, ai_recommendation, urgency_level, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["symptoms"],
                    data.get("severity", "moderate"),
                    data.get("duration_text", ""),
                    data.get("language_code", "en"),
                    json.dumps(data.get("related_record_ids", [])),
                    data.get("ai_recommendation", ""),
                    data.get("urgency_level", "routine"),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM symptom_logs WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return self._hydrate_symptom(row)

    def list_symptom_logs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM symptom_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._hydrate_symptom(r) for r in rows]

    @staticmethod
    def _hydrate_symptom(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["related_record_ids"] = json.loads(d.pop("related_record_ids_json", "[]"))
        except json.JSONDecodeError:
            d["related_record_ids"] = []
        return d

    # ---- Chat Messages ----
    def add_chat_message(
        self,
        role: str,
        content: str,
        language_code: str = "en",
        provider: str = "gemini",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO chat_messages (role, content, language_code, provider, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (role, content, language_code, provider, json.dumps(metadata or {}), now),
            )
            row = conn.execute(
                "SELECT * FROM chat_messages WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return self._hydrate_chat(row)

    def list_chat_messages(self, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._hydrate_chat(r) for r in reversed(rows)]

    def clear_chat_messages(self) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM chat_messages")

    @staticmethod
    def _hydrate_chat(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["metadata"] = json.loads(d.pop("metadata_json", "{}"))
        except json.JSONDecodeError:
            d["metadata"] = {}
        return d


db = Database()
