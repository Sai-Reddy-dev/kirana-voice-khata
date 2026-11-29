# Kirana Voice Khata — Bugs, Gaps, and Technical Limitations

All issues below were verified directly in the repository source code and test outputs.

## Critical

### C1. No CORS Configuration Prevents Separate Frontend/Backend Deployment
- **Location:** [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py)
- **Details:** `CORSMiddleware` is completely absent. Currently works only because FastAPI serves `frontend/dist` on the same origin or Vite proxies `/api` locally. Deploying the frontend to Vercel and backend to Render will fail all browser API requests due to CORS blocks.

### C2. HTTP Basic Auth Blocks Unauthenticated Public Demo & Breaks Split Architecture
- **Location:** [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L29-L83), [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml#L14-L19)
- **Details:** `demo_access()` enforces HTTP Basic Auth whenever `RENDER=true` (even if `DEMO_AUTH_REQUIRED=false`). For a public hackathon demo, judges without credentials are blocked by a browser Basic Auth popup (`401`), and cross-origin `fetch()` from Vercel to Render with Basic Auth is incompatible without `credentials: "include"` + CORS `allow_credentials=True` + explicit auth UI.

### C3. SQLite Storage Requires Paid Single-Instance Disk & Blocks Horizontal Scaling
- **Location:** [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L14-L20), [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml#L5-L13)
- **Details:** Relying on local SQLite forces single-instance deployment (`starter` plan disk on Render). Without a mounted disk (e.g., Render free tier), all customer and ledger data is wiped on every restart or redeploy.

---

## High

### H1. Voice/Text `check_balance` and `daily_summary` Show `"Transaction recorded"` Toast in UI
- **Location:** [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L280-L282), [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L366-L369), [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L252-L256)
- **Details:** `normalizeState()` maps `"balance"` and `"daily_summary"` to `"success"`. Neither backend response includes a `message`/`question`/`spoken_reply` field (and `_voice_reply()` explicitly returns `None` for both, skipping TTS). In `handleVoiceOrTextResult()`, `case "success"` executes `showSuccess(result.message || t.transactionSaved, t.transactionSavedEn)`, which displays **"లావాదేవీ నమోదైంది. / Transaction recorded."** instead of the customer's balance or today's summary.

### H2. `undo_last` Intent Extracted by Gemini Is Unhandled in `pipeline.handle_text()`
- **Location:** [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py#L25), [prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt#L49-L53), [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L732-L740)
- **Details:** Gemini is explicitly instructed and prompted with examples to extract `"intent": "undo_last"`, and `TransactionExtraction` validates it. However, `pipeline.handle_text()` only handles `daily_summary`, `check_balance`, `add_credit`, and `add_payment`, falling through to `status: "unknown_intent"` for `undo_last`. Voice/text undo does not work at all; undo only works via the UI button (`POST /api/undo`).

### H3. Customer Disambiguation (`multiple_matches`) Is Unusable in the Frontend
- **Location:** [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L146-L168), [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L272-L284), [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L357-L382)
- **Details:** When multiple customers match fuzzily (e.g., `"Suresh Kumar"` and `"Suresh Reddy"`), the backend returns `status: "clarification_required"` with `matches` and provides `POST /api/pending/{pending_id}/customer`. The frontend `normalizeState()` maps `clarification_required` to `"error"` and has zero UI to render candidate buttons or call `/api/pending/{pending_id}/customer`.

### H4. Spoken/Typed Confirmation (`avunu`/`vaddu`) Fails from Frontend Because `pendingId` Is Never Sent
- **Location:** [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L303), [#L332](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L332), [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L164-L198)
- **Details:** `postVoice(blob)` in `app.js` omits `{ pendingId }` even when `#confirm-card` is open (`el.btnConfirm.dataset.pendingId`), and `postText(text)` in `api.js` doesn't even accept `pendingId`. Saying or typing `"అవును"`/`"avunu"` returns `409 pending_id_required`. Confirmation only works by tapping UI buttons.

### H5. `clarification_required` for Missing Amount/Customer Creates Orphan Uncompletable `pending_entries`
- **Location:** [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L765-L795)
- **Details:** When an utterance lacks an amount (`"Sita ki 2 kilo biyyam appu lo ivvu"`) or customer name, `handle_text()` inserts a `pending_entries` row and returns `pending_id` with `clarification_required`, yet no API endpoint exists to attach an amount or customer name to an existing `pending_id`. Furthermore, if both the customer is unknown AND the amount is missing, `customer_creation_confirmation` is skipped (`false`), leaving a broken `pending_entry` that can never be confirmed (`409 amount_required` / `customer_required`).

### H6. `GET /api/customers` Omits Balances, Leaving Customer List Balances `"Not provided"`
- **Location:** [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L168-L176), [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L666-L670)
- **Details:** `list_customers()` only queries `id, name, created_at` without aggregating balance from `transactions`. Consequently, every customer row on the main screen renders `"అందుబాటులో లేదు · Not provided"` and `sortCustomersByBalance()` cannot sort debtors to the top.

---

## Medium

### M1. `daily_summary()` Uses Server `'localtime'` Instead of IST (`Asia/Kolkata`)
- **Location:** [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L243)
- **Details:** `WHERE date(created_at, 'localtime') = date('now', 'localtime')` uses the container OS timezone. On Render (UTC), today's summary resets at 05:30 AM IST instead of midnight IST.

### M2. Repeated Cancellation Returns HTTP 200 Instead of 409 Conflict
- **Location:** [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L102-L103), [#L190-L191](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L190-L191), [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L582-L584)
- **Details:** `cancel_pending()` returns `status: "cancelled"` both on first cancellation and on already-cancelled entries, and `routes.py` returns `result` directly (`200`) before `_pending_response()` can map `"cancelled"` to `409` (inconsistent with `confirm_pending()` and `submit_voice()`'s `"already_cancelled"` behavior).

### M3. Voice Request Logging Writes to Ephemeral Path and Can Fail Whole Voice Request (`500`)
- **Location:** [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L22), [#L549-L558](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L549-L558)
- **Details:** `VOICE_LOG_PATH` writes to `/app/data/voice_requests.jsonl` (not `/var/data`) and is non-configurable via env var. If disk write fails, the client receives HTTP `500` `voice_log_unavailable` even though the AI/ledger work succeeded. Additionally, legacy entries in `data/voice_requests.jsonl` (from `2026-11-09`) contain unredacted transcripts/extractions, and the file is 132 KB without rotation.

### M4. Frontend Hides Specific Backend Error Messages Behind Generic Toast
- **Location:** [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L844-L854)
- **Details:** `handleApiError()` ignores `err.detail` (such as `"This pending transaction has expired"` or `"Speech recognition timed out"`) and shows generic `t.serverError` (`"Server problem"`), sending the actual reason only to `console.debug`.

### M5. Synchronous Blocking Calls in FastAPI Handlers Limit Concurrency
- **Location:** [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L324), [backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py#L58), [backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py#L70), [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L163)
- **Details:** External HTTP requests (`20s` STT + `4x` exponential backoff Gemini retries + `12s` TTS) and `ffmpeg` subprocesses run synchronously per request; a slow provider stalls worker threads.

### M6. Model Identifiers & Duplicate Prompt Read in `extractor.py`
- **Location:** [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L19-L20), [#L271-L272](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L271-L272)
- **Details:** Line 271–272 reads `_PROMPT_PATH` twice unnecessarily (`system_prompt = _PROMPT_PATH.read_text(encoding="utf-8")`). Also, `_MODEL = "gemini-3.1-flash-lite"` and `_FALLBACK_MODEL = "gemini-3.5-flash-lite"` (plus `"gemini-3.5-flash"` in `scripts/test_llm.py`) are hardcoded rather than configurable via environment variable.

### M7. Missing Frontend UI DOM Tests & Test Side-Effect on `data/voice_requests.jsonl`
- **Location:** [frontend/test/](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/api.test.js), [tests/test_voice.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_voice.py)
- **Details:** Frontend tests cover `api.js` and `dist/` assets, but `frontend/app.js` DOM state machine and UI interactions have no automated tests. Additionally, some tests in `tests/test_voice.py` do not monkeypatch `routes.VOICE_LOG_PATH`, appending test entries into the real `data/voice_requests.jsonl` on every `pytest` run.

---

## Low

### L1. Dead Code Module (`backend/numbers.py`)
- **Location:** [backend/numbers.py](file:///c:/Users/saiga/kirana-voice-khata/backend/numbers.py)
- **Details:** `parse_telugu_number()` supports only 8 hardcoded Telugu phrases and is never imported or called outside [tests/test_numbers.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_numbers.py).

### L2. Residual Bolt.new Metadata & Unnecessary Docker Audio Libraries
- **Location:** [frontend/index.html](file:///c:/Users/saiga/kirana-voice-khata/frontend/index.html#L25-L27), [frontend/.bolt/config.json](file:///c:/Users/saiga/kirana-voice-khata/frontend/.bolt/config.json), [Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile#L16), [requirements.txt](file:///c:/Users/saiga/kirana-voice-khata/requirements.txt#L7-L8)
- **Details:** `frontend/index.html` references `https://bolt.new/static/og_default.png` in OG/Twitter meta tags. `Dockerfile` installs `libportaudio2` and `libsndfile1` for `sounddevice`/`soundfile`, which are only used by `scripts/test_microphone.py`.

### L3. `GET /api/customers/{customer_id}/ledger` Omits `customer_name`
- **Location:** [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L224-L228)
- **Details:** Returns `customer_id`, `transactions`, and `balance`, forcing `frontend/app.js` to pass a `fallbackName` from the customer list card.

### L4. Security Hygiene Around Local Artifacts & `.env`
- **Location:** `.env`, `data/kirana.db`, `data/voice_requests.jsonl`, root `.wav` files
- **Details:** `.env` is properly listed in `.gitignore` and `.dockerignore` (good), so secrets are not committed to Git. However, `data/kirana.db` is currently tracked/modified in Git working tree (`M data/kirana.db`), and `new_test.wav` is present in the root directory.
