# Kirana Voice Khata — Phase 0: Complete Existing Project Audit

**Audit Timestamp:** 2026-11-28  
**Repository:** `C:\Users\saiga\kirana-voice-khata`  
**Scope:** Inspection and verification of the current repository state (no application code rewritten or refactored).

---

## 1. Repository Structure & Startup Command

### Directory & File Inventory
- **Root configuration & deployment:**
  - [Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile), [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml), [.dockerignore](file:///c:/Users/saiga/kirana-voice-khata/.dockerignore), [.gitignore](file:///c:/Users/saiga/kirana-voice-khata/.gitignore)
  - [requirements.txt](file:///c:/Users/saiga/kirana-voice-khata/requirements.txt), [pytest.ini](file:///c:/Users/saiga/kirana-voice-khata/pytest.ini), [.env.example](file:///c:/Users/saiga/kirana-voice-khata/.env.example), [README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md)
  - Local untracked/test artifacts at root: `.env` (secrets, gitignored), `.venv/`, `.pytest_cache/`, `new_test.wav`, `test_audio.wav`, `tts_test.wav`, `tts_test_fixed.wav`
- **Backend (`backend/`):**
  - Entry point: [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) (`app = FastAPI(...)`)
  - API routes: [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) (`router = APIRouter(prefix="/api")`)
  - Orchestration & confirmation: [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py)
  - Database & models: [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py), [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py), [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py)
  - AI & matching: [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py), [backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py), [backend/numbers.py](file:///c:/Users/saiga/kirana-voice-khata/backend/numbers.py) (unused)
  - Voice & audio: [backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py), [backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py), [backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py)
- **Prompts & Data (`prompts/`, `data/`):**
  - [prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt)
  - [data/kirana.db](file:///c:/Users/saiga/kirana-voice-khata/data/kirana.db), [data/extraction_eval.jsonl](file:///c:/Users/saiga/kirana-voice-khata/data/extraction_eval.jsonl), `data/voice_requests.jsonl`
- **Frontend (`frontend/`):**
  - Source entry point: [frontend/index.html](file:///c:/Users/saiga/kirana-voice-khata/frontend/index.html) → [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js) (ES modules: [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js), [frontend/voice.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/voice.js), [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js), [frontend/styles.css](file:///c:/Users/saiga/kirana-voice-khata/frontend/styles.css))
  - Build & PWA assets: [frontend/package.json](file:///c:/Users/saiga/kirana-voice-khata/frontend/package.json), [frontend/vite.config.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/vite.config.js), [frontend/public/manifest.json](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/manifest.json), [frontend/public/service-worker.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/service-worker.js), `frontend/dist/`
  - Frontend tests: [frontend/test/api.test.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/api.test.js), [frontend/test/pwa.test.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/pwa.test.js)
- **Backend Tests (`tests/`):** 14 test modules + `conftest.py`
- **Scripts (`scripts/`):** `evaluate_extraction.py`, `test_llm.py`, `test_microphone.py`, `test_stt.py`, `test_tts.py`, `test_voice.py`
- **Docs (`docs/`):** `api_notes.md`, `extraction_evaluation.md`, `model_results.md`, and `docs/audit/`

### Actual Application Startup Commands
- **Production / Docker ([Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile#L32)):**
  ```sh
  chown app:app /var/data && exec gosu app uvicorn backend.main:app --host 0.0.0.0 --port "${PORT:-10000}"
  ```
- **Local Development ([README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md#L19-L29)):**
  - Backend: `.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000`
  - Frontend dev server: `cd frontend && npm run dev` (proxies `/api` to `http://127.0.0.1:8000`)

---

## 2. Backend Audit

| Area | Status | Evidence |
|---|---|---|
| **FastAPI init & lifespan** | **WORKING** | [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L14-L22): `@asynccontextmanager lifespan` runs `init_db()`; `app = FastAPI(title="Kirana Voice Khata", lifespan=lifespan)`. |
| **Router registration** | **WORKING** | [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L22): `app.include_router(router)` mounts [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L19) (`prefix="/api"`). |
| **Middleware / Auth** | **NOT IMPLEMENTED (Intentionally Removed)** | No HTTP middleware remains in [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) (`demo_access` HTTP Basic Auth was removed; no CORS middleware is configured). |
| **Exception handling** | **WORKING** | [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L43-L66) (`_pending_response`), lines `89-116`, `383-502`: maps `sqlite3.OperationalError` (`locked`/`busy`) to `503`, `STT*Error` to `400/502/503/504`, `RuntimeError` to `502`, `ValueError` to `404/409/500`. |
| **Env var loading** | **WORKING** | `python-dotenv` `load_dotenv()` called in [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L263), [backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py#L48), [backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py#L46); `os.getenv("DATABASE_PATH")` in [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L11-L15). |
| **Pydantic schemas** | **WORKING** | [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py#L6-L69) (`Item`, `TransactionExtraction`, `CustomerCreate`, `TransactionCreate`, `CustomerMatch`, `CustomerResolution`) and [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L26-L40) (`TextRequest`, `CustomerIdRequest`). |
| **DB connection & ORM** | **WORKING** | Uses Python stdlib `sqlite3` directly (no SQLAlchemy/SQLModel) via `get_connection()` in [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L14-L20) with `PRAGMA foreign_keys = ON`. |
| **Customer creation & retrieval** | **PARTIALLY WORKING** | `add_customer()` and `list_customers()` work ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L96-L98), [#L168-L176](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L168-L176)), but `list_customers()` omits customer balances. |
| **Transaction creation & credit/payment math** | **WORKING** | `confirm_pending()` → `ledger._add_transaction_on_connection()` inserts `'credit'`/`'payment'` rows; `_get_balance_on_connection()` computes `SUM(credit - payment)` excluding `is_voided = 1` ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L47-L77), [#L143-L165](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L143-L165)). |
| **Customer ledger retrieval** | **WORKING** | `get_customer_ledger()` returns ordered non-deleted transactions including `is_voided` ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L184-L205)), though `GET /api/customers/{id}/ledger` omits `customer_name`. |
| **Undo / void logic** | **PARTIALLY WORKING** | `POST /api/undo` → `ledger.void_last()` works ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L208-L230)), **but** voice/text `undo_last` extracted by Gemini is unhandled in `pipeline.handle_text()` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L732-L740)), returning `unknown_intent`. |
| **Pending transaction handling** | **PARTIALLY WORKING** | 5-min TTL, `BEGIN IMMEDIATE`, and 2-step customer creation work ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L50-L663)); **however**, `clarification_required` for missing amount/customer creates an uncompletable `pending_entry` (no update endpoint), and repeated `POST /api/cancel/{id}` returns `200` instead of `409` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L190-L191)). |
| **Customer matching & ambiguity** | **WORKING (Backend)** | [backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py#L19-L86) and `select_pending_customer()` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L277-L335)) work; frontend lacks disambiguation UI. |
| **Telugu number helper** | **NOT IMPLEMENTED (Unused)** | `parse_telugu_number()` in [backend/numbers.py](file:///c:/Users/saiga/kirana-voice-khata/backend/numbers.py) is never imported in production code. |
| **Live AI/Speech providers** | **NOT TESTED (Live)** | Provider keys exist in `.env`, and unit tests mock external HTTP calls; live Gemini/Prisma/Timbre calls were intentionally not executed to avoid paid API usage. |

---

## 3. Database Audit

- **Engine & Location:** SQLite (`sqlite3` stdlib), defaulting to [data/kirana.db](file:///c:/Users/saiga/kirana-voice-khata/data/kirana.db) locally or `DATABASE_PATH` (`/var/data/kirana.db` in [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml#L12-L13)).
- **Tables & Verified Schema (`PRAGMA table_info`, `PRAGMA foreign_key_list`, `PRAGMA index_list`):**
  1. `customers` (5 rows): `id` (PK), `name` (`TEXT NOT NULL`), `normalized_name` (`TEXT NOT NULL UNIQUE`, auto-index), `created_at` (`CURRENT_TIMESTAMP`).
  2. `transactions` (6 rows): `id` (PK), `customer_id` (FK → `customers.id`), `transaction_type` (`CHECK IN ('credit','payment')`), `amount` (`INTEGER > 0`), `description`, `created_at`, `is_voided` (`0` or `1`, default `0`). Index: `idx_transactions_customer_id`.
  3. `pending_entries` (13 rows): `id` (PK), `customer_id` (nullable FK → `customers.id`), `transaction_type`, `amount`, `description`, `created_at`, `status` (`'pending'|'processing'|'confirmed'|'expired'`), `extraction_json`, `candidate_customer_ids_json`, `cancelled_at`, `interaction_state`, `resumed_pending_id`. Index: `idx_pending_entries_customer_id`.
- **Balance & Voiding Logic:** Balances are calculated dynamically via `SUM(CASE transaction_type WHEN 'credit' THEN amount WHEN 'payment' THEN -amount END)` over `WHERE customer_id = ? AND is_voided = 0`. Voided transactions (`is_voided = 1`) are preserved in ledger history and excluded from both customer balances and `daily_summary()`.
- **Initialization & Migrations:** Automatic on FastAPI startup via `lifespan` → `init_db()` ([backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L23-L151)), which creates tables/indexes if missing and runs inline `ALTER TABLE` + backfill migrations for `pending_entries`. No external migration tool (Alembic) exists.

---

## 4. API Audit

All routes are unauthenticated (public) after HTTP Basic Auth removal.

| Method | Path | Module | Purpose | Request Schema | Response Schema | Status |
|---|---|---|---|---|---|---|
| `GET` | `/health` | `main.py` | Liveness check | None | `{"status": "ok"}` | **WORKING** (verified `200`) |
| `GET` | `/` | `main.py` | Serve SPA `index.html` or API JSON | None | HTML file or JSON message | **WORKING** (verified `200 text/html`) |
| `GET` | `/{full_path:path}` | `main.py` | Serve static assets / SPA fallback; JSON `404` for `/api/*` | Path | File or `404` JSON | **WORKING** |
| `POST` | `/api/voice` | `routes.py` | Audio → STT → Pipeline → TTS | `multipart/form-data` (`audio_file`, `pending_id?`, `language`) | `{transcript, result, spoken_reply, audio, timings_ms}` | **WORKING** (mocked in tests; live STT/TTS **NOT TESTED**) |
| `POST` | `/api/text` | `routes.py` | Text utterance or typed `avunu`/`vaddu` | `TextRequest` (`text`, `pending_id?`) | Pipeline result JSON | **WORKING** (`undo_last` unhandled) |
| `POST` | `/api/confirm/{pending_id}` | `routes.py` | Confirm pending customer or transaction | `pending_id > 0` | `confirmed` or `confirmation_required` | **WORKING** |
| `POST` | `/api/pending/{pending_id}/customer` | `routes.py` | Resolve `multiple_matches` candidate | `CustomerIdRequest` | `confirmation_required` | **WORKING** (unused by frontend) |
| `POST` | `/api/cancel/{pending_id}` | `routes.py` | Cancel pending entry | `pending_id > 0` | `{"status": "cancelled", ...}` | **PARTIALLY WORKING** (repeat returns `200`) |
| `POST` | `/api/undo` | `routes.py` | Void latest active tx for customer | `CustomerIdRequest` | `{status: "voided", transaction_id, balance, transaction}` | **WORKING** |
| `GET` | `/api/customers` | `routes.py` | List customers | None | `{"customers": [{id, name, created_at}]}` | **WORKING** (verified `200`; omits balance) |
| `GET` | `/api/customers/{customer_id}/ledger` | `routes.py` | Customer transactions & balance | `customer_id > 0` | `{customer_id, transactions, balance}` | **WORKING** (verified `404` on empty DB) |
| `GET` | `/api/summary/today` | `routes.py` | Today's credits, payments, count | None | `{total_credits, total_payments, transaction_count}` | **WORKING** (verified `200`; uses UTC `'localtime'` in Docker) |

---

## 5. Gemini Integration Audit

- **SDK & Models:** `google-genai==3.0.0` (`from google import genai`) in [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L12-L20); primary model `"gemini-3.1-flash-lite"`, fallback `"gemini-3.5-flash-lite"`.
- **API Key Env Var:** `GEMINI_API_KEY` (loaded via `load_dotenv(dotenv_path=_DOTENV_PATH)`).
- **Prompt Location:** [prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt) (211 lines; note duplicate `read_text()` on lines 271–272 of `extractor.py`).
- **Extraction & Validation:** Uses `GenerateContentConfig(system_instruction=..., response_mime_type="application/json", response_schema=TransactionExtraction, temperature=0)`, parsed via `response.parsed` or `json.loads(response.text)` and validated with `TransactionExtraction.model_validate()`.
- **Retries, Timeouts & Invalid Output:**
  - Retries HTTP `{500, 502, 503, 504}` up to 4 attempts (`2s, 4s, 8s` backoff), then attempts `_FALLBACK_MODEL` once; no explicit SDK request timeout configured.
  - Malformed JSON/schema retries generation once; on second failure returns safe `TransactionExtraction(intent="unknown", confidence="low", amount_ambiguous=True)`.
  - Errors are sanitized (`_sanitized_error_message`) before logging.
- **Telugu/Tenglish & Arithmetic:** Prompt explicitly supports Telugu script, transliteration, and mixed Telugu–English, and forbids Gemini from performing ledger math (`"The Python application, not Gemini, is responsible for calculating balances and updating the ledger"`). All arithmetic is performed in SQL/Python ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L143-L165)).
- **Live Extraction:** **NOT TESTED** against live Gemini during Phase 0 to avoid paid calls.

---

## 6. Gnani Voice Integration Audit

### Prisma STT ([backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py), [backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py))
- **Endpoint & Auth:** `PRISMA_BASE_URL` (default `https://api.vachana.ai/stt/v3`), header `X-API-Key-ID: <PRISMA_API_KEY>`, timeout `20s`.
- **Audio, MIME & Sample Rate:** Pass-through for `wav`, `mp3`, `ogg`, `flac`, `aac`, `m4a`. Browser `audio/webm`, `video/webm`, `video/mp4` are transcoded via `ffmpeg` (`-ac 1 -ar 16000 -c:a pcm_s16le -f wav`, `20s` timeout).
- **Request & Response:** Multipart `POST` with `audio_file`, `model="prisma-v3.0"`, `language_code="indic-auto"` (auto-detects Telugu/Indic/English); expects JSON `{"success": true, "transcript": "..."}`.
- **Error Handling:** Typed exceptions (`STTInvalidAudioError`, `STTTimeoutError`, `STTConfigurationError`, `STTProviderError`).

### Timbre TTS ([backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py))
- **Endpoint & Auth:** `TIMBRE_BASE_URL` (default `https://api.vachana.ai/api/v1/tts/inference`), header `X-API-Key-ID: <TIMBRE_API_KEY>`, timeout `12s`, 128-entry thread-safe LRU cache.
- **Language, Request & Output:** Supports `te-IN` (`"Suhana"`) and `en-IN` (`"Kaveri"`), `model="timbre-v2.5"`, `audio_config` (`16000 Hz`, mono, 16-bit `linear_pcm`, `wav`). Returns raw WAV bytes; `routes.py` base64-encodes them.
- **Error Handling:** Non-2xx or network/timeout raises `TTSError`; `POST /api/voice` catches `TTSError`, sets `result["audio_error"] = "tts_unavailable"`, and still returns the transcript/pipeline result (`200`).

### Running Without Gnani Credentials
- **Yes**, the server boots, serves the UI, and handles `/api/text`, `/api/customers`, `/api/confirm`, `/api/cancel`, `/api/undo`, and `/api/summary/today` without Gnani keys. `POST /api/voice` fails gracefully with `503 stt_not_configured` if `PRISMA_API_KEY` is missing, and returns the transaction card with `audio: null` (`audio_error: "tts_unavailable"`) if `TIMBRE_API_KEY` is missing.

---

## 7. Frontend Audit

- **Technology & Entry Point:** Vanilla HTML5/CSS3/ES Modules bundled by **Vite (`^5.4.2`)** (no React). Entry point: [frontend/index.html](file:///c:/Users/saiga/kirana-voice-khata/frontend/index.html) → [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js).
- **Live Screen vs Docs:** `GET /` serves the **actual built Kirana Voice Khata frontend** (`frontend/dist/index.html`, verified `200 text/html` containing `"Kirana Voice Khata"`), while FastAPI `/docs` also exists separately.
- **Inspected UI Features:**
  - **Main screen (`#main-view`):** Telugu header, date, online/offline indicator, 3 summary cards, mic button + timer, transcript box, confirmation card (`#confirm-card`), collapsible manual text input, searchable customer list, and Undo button.
  - **Ledger view (`#ledger-view`):** Displays customer name, current balance, chronological entries (`credit`/`payment`/voided styling).
  - **Voice & Mic (`frontend/voice.js`):** `VoiceRecorder` checks `getUserMedia` + `MediaRecorder`, handles `PERMISSION_DENIED` / `NO_MICROPHONE` / `UNSUPPORTED`, and decodes base64 WAV replies.
  - **API & Confirmation (`frontend/api.js`, `frontend/app.js`):** Renders `confirmation_required` and `customer_creation_confirmation` cards with loading spinners and toasts. **Known UI gaps:** does not pass `pendingId` on voice/text submit, lacks candidate disambiguation UI, shows `"Transaction recorded."` toast on `balance`/`daily_summary`, hides specific backend error messages in `handleApiError()`, and shows `"Not provided"` for customer-list balances.
  - **Responsiveness, Fonts & PWA:** Mobile-first CSS (`360px–430px` primary), Google Fonts `Noto Sans Telugu` + `Inter`, valid [manifest.json](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/manifest.json), and app-shell Service Worker [service-worker.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/service-worker.js).

---

## 8. Customer Matching & Confirmation Audit

- **Normalization & Honorifics ([backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py#L12-L16)):** Lowercases, collapses whitespace, strips trailing tokens `{"anna", "akka", "garu", "bhai", "ji", "sir"}`.
- **Fuzzy Matching & Thresholds:** RapidFuzz `fuzz.ratio` (`threshold = 75`). If `>= 2` candidates score `>= 60` and top two are within `10` points, forces `multiple_matches` (`clarification_required`) containing all candidates within 10 points of the top score.
- **Unknown Customer & Financial Integrity:**
  - Unknown customer names are **never auto-created** from utterances; they enter `customer_creation_confirmation`, requiring explicit confirmation (`confirm_pending`), which creates the customer and generates a **second** `pending_entries` confirmation card before writing any ledger transaction.
  - Ambiguous or missing amounts (`amount is None` or `amount_ambiguous=True`) return `clarification_required` and **cannot** be confirmed (`409 amount_required`).
  - `pending_entries` expire after **5 minutes**, and `confirm_pending()` uses `BEGIN IMMEDIATE` + atomic status check (`WHERE status = 'pending'`) to prevent double-confirmation.

---

## 9. Test Audit

### Backend (`pytest`)
- **Command:** `.\.venv\Scripts\python.exe -m pytest -v --tb=short`
- **Result:** **193 passed, 0 failed, 0 skipped** in `14.83s` (across `tests/test_api.py`, `test_audio.py`, `test_database_config.py`, `test_extraction_eval_dataset.py`, `test_extractor.py`, `test_frontend_serving.py`, `test_ledger.py`, `test_models.py`, `test_numbers.py`, `test_pipeline.py`, `test_resolver.py`, `test_script_import_safety.py`, `test_stt.py`, `test_tts.py`, `test_voice.py`).
- **Note:** All Gemini, Prisma STT, and Timbre TTS calls in `pytest` are mocked.

### Frontend (`node --test`)
- **Command:** `cd frontend && npm test`
- **Result:** **19 passed, 0 failed, 0 skipped** in `232.62ms` (`frontend/test/api.test.js` and `frontend/test/pwa.test.js`).
- **Coverage gap:** No automated DOM/browser tests exist for `frontend/app.js` or `frontend/voice.js`.

---

## 10. GitHub & Security Audit

- **Branch & Remote:** Branch `master` tracking `origin/master` → `https://github.com/Sai-Reddy-dev/kirana-voice-khata.git`.
- **Repository Visibility:** **PUBLIC** (verified via GitHub API `HTTP 200` on `https://api.github.com/repos/Sai-Reddy-dev/kirana-voice-khata`).
- **Latest Commits:** `b398f9e` (*Prepare Kirana Voice Khata for Render demo deployment*), `16aaa21` (*frist_working_model*), `a85d117`, `5c82461`, `4b7c865`.
- **Uncommitted Changes:** Modified `README.md`, `backend/main.py`, `render.yaml`, `tests/conftest.py`, `tests/test_frontend_serving.py`, `frontend/test/api.test.js` (from HTTP Basic Auth removal), `data/kirana.db` (modified in working tree), plus untracked `docs/audit/` and `docs/phase0_audit_report.md`.
- **`.gitignore` & Secrets Check:**
  - `.env` is listed in `.gitignore` and `.dockerignore`, and is **not tracked** in Git (`git ls-files .env` returned nothing).
  - Full 136-commit Git history scan found **0 Google API keys**, **0 private keys**, and **0 real provider secrets** (`PRISMA_API_KEY` hits in `scripts/test_stt.py` across 7 commits were verified to be `os.getenv("PRISMA_API_KEY")`).
  - **Finding:** `data/kirana.db` **IS tracked in Git** (present in 8 commits including `811dbe6` through `985843b`), even though `.gitignore` contains `*.db`, because it was tracked before/despite `.gitignore`. Since the repo is public, sample DB data is visible in Git history.

---

## 11. Docker & Startup Audit

- **Files Found:**
  - [Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile): **Exists** (multi-stage: `node:22-bookworm-slim` builds `frontend/dist`, `python:3.12-slim` installs `ffmpeg`, `gosu`, `libportaudio2`, `libsndfile1`, Python deps, and runs Uvicorn on `PORT=10000`).
  - [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml): **Exists** (Docker web service with 1 GB `/var/data` disk).
  - [requirements.txt](file:///c:/Users/saiga/kirana-voice-khata/requirements.txt), [.env.example](file:///c:/Users/saiga/kirana-voice-khata/.env.example), `scripts/*.py`: **Exist**.
  - `docker-compose.yml` / `compose.yaml`: **Do not exist**.
- **Docker Build Verification:**
  - `docker.exe` (`29.7.2`) is installed on Windows, **but the Docker Desktop daemon is not running** (`failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine`).
  - Therefore, whether the Docker image currently builds cleanly is **NOT TESTED** until Docker Desktop is started. (Local `ffmpeg.exe` and `node.exe` are installed.)
