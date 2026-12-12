# MedGuide AI

MedGuide AI is a web app that helps people keep track of prescriptions and health information. It can turn a prescription into a medicine schedule, organize health records, offer AI-assisted information about symptoms, and find nearby clinics, hospitals, or pharmacies.

The app runs locally and saves its records in a SQLite database on your computer. It uses FastAPI for the server and a simple browser interface. AI guidance is available through Google Gemini or the OpenRouter-compatible provider.

## What it can do

- Read a prescription image or PDF, or let you enter medicine details yourself.
- Create a daily medicine schedule and track doses as taken or skipped.
- Receive browser reminders while the app is open and review taken-on-time versus late doses.
- Review official openFDA drug-interaction label sections for each prescribed medicine. This is label text only, not a pairwise or comprehensive interaction checker; missing information must not be interpreted as safe.
- Save a patient profile, medical records, and symptom notes.
- Use your health information to provide AI-assisted symptom guidance and highlight possible concerns.
- Accept voice input and read responses aloud in the browser.
- Find nearby clinics, hospitals, and pharmacies using a map.

## Run it locally

You need Python 3.10 or later.

1. Create and activate a virtual environment:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

2. Install the dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

3. Start the app:

   ```powershell
   python run.py
   ```

4. Open [http://127.0.0.1:8000](http://127.0.0.1:8000) in your browser.

To use the OpenRouter provider, set `AI_PROVIDER=openai`, `OPENAI_API_KEY`, and `OPENAI_MODEL` in the server `.env` file using `.env.example` as a guide, then restart the app. A server environment key takes precedence over any older key saved in the local database. Never commit API keys.

An optional `OPENFDA_API_KEY` may be configured in the server's `.env` file. It is never sent to the browser. Label lookup can use [openFDA's public Drug Label API](https://open.fda.gov/apis/drug/label/) without a key, subject to its rate limits. The app displays FDA interaction-section text only when an exact medication-name match is found; it does not infer a pairwise interaction or treat missing label information as evidence of safety. Dose notifications require browser permission and work only while the app is open.

Nearby-place search and address geocoding use OpenStreetMap Nominatim and Overpass by default, so they work without an API key. Set an optional server-side `GEOAPIFY_API_KEY` in `.env` to use Geoapify instead. These public services may rate-limit requests; place coverage and role-specific phone numbers depend on the upstream listings.

## Run the tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -v
```

## Note

MedGuide AI provides general information for education. It does not diagnose conditions or replace a doctor or emergency services. Contact a qualified healthcare professional for medical advice.
