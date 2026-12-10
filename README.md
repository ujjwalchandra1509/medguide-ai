# MedGuide AI

A local-first multilingual voice medical schedule, symptom & medical-records advisor, and nearby care finder powered by **FastAPI + SQLite**, **Google Gemini** (active default, swappable anytime to **OpenAI / ChatGPT**), and **OpenStreetMap**.

## Features

- **Prescription Scanner & Medication Schedule**:
  - Upload a photo (`PNG`/`JPG`/`WEBP`) or `PDF` of a doctor's prescription, paste/dictate prescription notes, or enter medicines manually.
  - Extracts medicine names, dosages, 24-hour times, meal timing (`before_food`, `after_food`, `bedtime`, etc.), and duration.
  - Daily chronological schedule with **Taken / Skip** tracking, browser reminder notifications + chime alerts, and `.ics` calendar export.
- **Symptom Recommendations Linked to Previous Medical Records**:
  - Stores your patient profile (allergies, chronic conditions, blood group), previous medical records, and symptom logs in local SQLite (`data/medagent.db`).
  - Evaluates new symptoms against your allergies, active prescribed medicines, and past medical history, highlighting red flags and cautions.
- **Multilingual Voice Input & Spoken Replies**:
  - Record voice directly in the browser in **any language** (Hindi, English, Tamil, Bengali, Spanish, Arabic, French, mixed languages, etc.) — audio is transcribed/understood natively by Gemini (or Whisper when switched to OpenAI) and spoken back using browser TTS.
- **Nearby Clinics, Hospitals & Medicine Stores**:
  - Uses browser GPS or city/area search via **OpenStreetMap Nominatim + Overpass API** and displays an interactive **Leaflet** map with distances and turn-by-turn direction links (no extra API keys needed).
- **Swappable AI Provider (Gemini Default)**:
  - Starts configured on **Google Gemini** (`gemini-2.5-flash`).
  - Switch between Gemini and OpenAI/ChatGPT or update API keys anytime in the **Settings** modal.

## Setup & Run

1. Activate the virtual environment and install dependencies (already set up if created during setup):
   ```powershell
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
2. Optional: copy `.env.example` to `.env` and add `GEMINI_API_KEY` (or enter it directly in the **Settings** modal in the web UI):
   ```powershell
   copy .env.example .env
   ```
3. Start the server:
   ```powershell
   .\.venv\Scripts\python.exe run.py
   ```
4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

## Run Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```
