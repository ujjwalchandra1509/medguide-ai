# MedGuide AI

MedGuide AI is a multilingual prescription and health information assistant built with FastAPI, Supabase Auth and Postgres/Storage, and selectable AI providers. It helps users organize prescriptions and health records, understand symptom information, and find nearby clinics, hospitals, and pharmacies.

## Features

- Parse prescription images, PDFs, or text into medicine schedules.
- Track doses as taken or skipped, with browser reminders while the page is open and `.ics` calendar export.
- Review official openFDA drug label interaction sections for exact medication-name matches. This is label text, not a pairwise or comprehensive interaction checker; missing information is not evidence of safety.
- Save account-scoped profiles, prescriptions, records, symptoms, and chat history in Supabase.
- Accept multilingual voice input, with GNANI Prisma v3 transcription when configured, and read responses aloud in the browser.
- Find nearby care using OpenStreetMap by default, or optional Geoapify.
- Use OpenRouter's free Meta Llama model for chat, symptom assessments, prescription parsing, and AI-generated nearby-care response text.
- Simulate due-dose alerts in a Cyberwave-inspired pillbox. The current simulation does not control a physical dispenser; the Cyberwave workspace API connection status is shown in the sponsor board.

## Setup and run

You need Python 3.10 or later.

1. Run [`supabase/schema.sql`](supabase/schema.sql) in the Supabase SQL Editor. It creates account-scoped tables, row-level security policies, and a private prescription upload bucket.
2. Configure Supabase Auth with the app URL and allowed redirect URLs, including `http://127.0.0.1:8000` for local development. Enable email/password sign-in. If email confirmation is enabled, users must confirm their address before signing in.
3. Create and activate a virtual environment, then install dependencies:

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

4. Copy `.env.example` to `.env` and configure any server-side API keys you want to use. Never commit `.env` or put a Supabase service-role key in the browser or this project.
5. Start the app and open [http://127.0.0.1:8000](http://127.0.0.1:8000):

   ```powershell
   python run.py
   ```

## Provider and sponsor configuration

- Set `OPENROUTER_API_KEY` on the server. All AI features use `meta-llama/llama-3.2-11b-vision-instruct:free` by default; override with `OPENROUTER_MODEL` if needed. The key stays server-side.
- Set `PRUNE_API_KEY` to enable Prune Gateway for text generation. Requests include a MedGuide feature identifier and signed-in customer ID.
- Set `FEATHERLESS_API_KEY` to enable the default Qwen model through Featherless.
- Set `GNANI_API_KEY` to enable Prisma v3 speech-to-text. MedGuide uses automatic Indic language detection at `https://api.vachana.ai/stt/v3`. GNANI supports up to 30 seconds of WAV, MP3, OGG, FLAC, AAC, or M4A audio; the browser prefers OGG where supported.
- Set `CYBERWAVE_API_KEY` to check the workspace API from the backend. The key is never sent to browser code.
- `OPENFDA_API_KEY` is optional and remains server-side. Label lookup may also work without one, subject to public rate limits.
- `GEOAPIFY_API_KEY` is optional; OpenStreetMap Nominatim and Overpass are used when it is absent.
- `TOMTOM_API_KEY` is optional; when set, TomTom is used for address geocoding and nearby care searches, ahead of Geoapify and OpenStreetMap.
- ArgosX scanning, Teamski/Graphify repository connection, and Livefolio/Fueler publication require their event accounts and a deployed app/repository; the sponsor board links to those destinations.

Set Supabase Auth's site and redirect URLs to the deployed app when deploying. Set environment variables in the deployment platform rather than committing secrets.

## Tests

```powershell
pip install -r requirements-dev.txt
python -m pytest -v
```

## Note

MedGuide AI provides general information for education. It does not diagnose conditions or replace a doctor or emergency services. Contact a qualified healthcare professional for medical advice.
