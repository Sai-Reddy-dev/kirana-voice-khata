# Kirana Voice Khata — Execution Flow Trace

This document traces actual runtime execution through the source code, identifying every implemented step and every missing/disconnected step across the requested pipeline:

`User input → Frontend → API endpoint → Speech-to-text → Gemini extraction → Validation → Customer resolution → Ledger processing → Confirmation → Database/storage → Response → Text-to-speech`

---

## 1. End-to-End Voice Transaction Flow

```mermaid
sequenceDiagram
    participant U as User
    participant FE as Frontend (app.js / voice.js / api.js)
    participant API as FastAPI (main.py / routes.py)
    participant STT as audio.py + stt.py (Prisma)
    participant EXT as extractor.py (Gemini)
    participant PIP as pipeline.py + resolver.py
    participant DB as SQLite (kirana.db)
    participant TTS as tts.py (Timbre)

    U->>FE: Tap Mic -> Speak -> Tap Stop
    FE->>API: POST /api/voice (multipart audio_file, language="te-IN")
    API->>STT: stt.transcribe(raw_audio, content_type)
    STT-->>API: transcript (str)
    API->>API: _spoken_decision(transcript) -> None
    API->>PIP: pipeline.handle_text(transcript, request_id)
    PIP->>EXT: extractor.extract_transaction(transcript)
    EXT-->>PIP: TransactionExtraction (validated)
    PIP->>DB: resolve_customer() -> SELECT customers
    PIP->>DB: INSERT INTO pending_entries (TTL 5m)
    PIP-->>API: confirmation_required / customer_creation_confirmation / clarification_required
    API->>TTS: tts.speak(_voice_reply(result, language))
    TTS-->>API: WAV bytes (base64 encoded)
    API->>API: _write_voice_log() -> data/voice_requests.jsonl
    API-->>FE: 200 JSON {transcript, result, spoken_reply, audio, timings_ms}
    FE->>U: Play audio, show transcript & #confirm-card
    U->>FE: Tap "✓ అవును Confirm"
    FE->>API: POST /api/confirm/{pending_id}
    API->>PIP: pipeline.confirm_pending(pending_id)
    PIP->>DB: BEGIN IMMEDIATE -> INSERT transactions + UPDATE pending_entries
    PIP-->>API: {status: "confirmed", transaction_id, transaction, balance}
    API-->>FE: 200 JSON
    FE->>API: GET /api/summary/today & GET /api/customers
```

### Step-by-Step Source Code Trace (Voice Entry)

1. **User input → Frontend capture:**
   - User clicks `#mic-button` (or presses `Space`), calling `onMicClick()` in [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L261-L284).
   - `App.recorder.start()` in [frontend/voice.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/voice.js#L48-L105) opens the mic via `getUserMedia` and records chunks via `MediaRecorder`.
   - Clicking `#mic-button` again calls `App.recorder.stop()`, triggering `App.recorder.onStop(blob)` → `uploadVoice(blob)` ([frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L154-L157), [#L298-L313](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L298-L313)).
   - **Gap:** `uploadVoice(blob)` calls `postVoice(blob)` without passing `pendingId`, so spoken `"avunu"`/`"vaddu"` from the UI never carries `pending_id`.

2. **Frontend → API endpoint:**
   - `postVoice()` in [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L164-L185) constructs a `FormData` with `audio_file` (and optional `pending_id`, `language`) and calls `apiFetch("/api/voice", { method: "POST", body: formData })`.
   - FastAPI middleware `demo_access()` in [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L29-L83) checks HTTP Basic Auth if `RENDER=true` or `DEMO_AUTH_REQUIRED=true`.
   - Request reaches `submit_voice()` in [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L323-L560), which validates `audio_file`, `language` (`te-IN` or `en-IN`), optional `pending_id`, and `15 MB` limit (`_MAX_AUDIO_BYTES`).

3. **Speech-to-text:**
   - `submit_voice()` calls `stt.transcribe(raw_audio, audio_file.content_type or "")` ([backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py#L37-L97)).
   - `prepare_audio()` in [backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py#L35-L91) passes supported audio formats through or transcodes `audio/webm`, `video/webm`, `video/mp4` to 16 kHz mono WAV via `ffmpeg`.
   - `stt.transcribe()` POSTs multipart form data to `PRISMA_BASE_URL` (`https://api.vachana.ai/stt/v3`, `model="prisma-v3.0"`, `language_code="indic-auto"`) and returns `result["transcript"].strip()`.
   - If `transcript` is empty, `submit_voice()` skips Gemini and returns `{"status": "unclear", ...}` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L436-L441)).

4. **Spoken confirmation shortcut OR Gemini extraction:**
   - `_spoken_decision(transcript)` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L236-L249)) checks if normalized transcript is `"avunu"`/`"అవును"` (`confirm`) or `"vaddu"`/`"వద్దు"` (`cancel`). If so, and `pending_id` is present, it bypasses Gemini and calls `pipeline.confirm_pending()` or `pipeline.cancel_pending()`.
   - Otherwise, `submit_voice()` calls `pipeline.handle_text(transcript, request_id=request_id)` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L665-L821)).
   - `handle_text()` calls `extractor.extract_transaction(text, request_id=request_id)` ([backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L249-L406)), which loads `prompts/extract_system.txt` and invokes `client.models.generate_content(model="gemini-3.1-flash-lite", ...)` with `response_schema=TransactionExtraction` and `temperature=0`.

5. **Validation:**
   - Inside `extractor._parse_extraction_response()` ([backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L211-L230)) and again in `pipeline.handle_text()` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L685)), output is validated against `TransactionExtraction` (`intent`, `customer_name`, positive `amount`, positive item `quantity`, `confidence`, `amount_ambiguous`, `description`).
   - Invalid model outputs retry once and then fall back to `intent="unknown"`.

6. **Intent branching & Customer resolution:**
   - `daily_summary`: Calls `ledger.daily_summary()` directly (read-only) and returns `status: "daily_summary"`.
   - `check_balance`: Calls `_resolve(extraction.customer_name)` ([backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py#L19-L86)). If matched, calls `ledger.get_balance(customer_id)` and returns `status: "balance"`.
   - `undo_last` / `unknown`: **Missing implementation for `undo_last`!** Line 732 checks `if extraction.intent not in {"add_credit", "add_payment"}:` and returns `status: "unknown_intent"`.
   - `add_credit` / `add_payment`: Resolves `extraction.customer_name` via RapidFuzz `fuzz.ratio`.

7. **Pending entry staging (Pre-Confirmation):**
   - `pipeline._create_pending_entry()` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L98-L129)) expires stale entries older than 5 minutes and inserts a row into `pending_entries`.
   - Depending on missing amount, missing customer, `multiple_matches`, `not_found`, or `matched`, `handle_text()` returns `clarification_required`, `customer_creation_confirmation`, or `confirmation_required`.
   - **Gap:** When `clarification_required` is returned (e.g., missing amount or missing customer name), a `pending_entries` row is created, **but no API endpoint exists to supply an amount or customer name to complete that `pending_id`**. When `multiple_matches` is returned, `POST /api/pending/{pending_id}/customer` exists on the backend, **but the frontend has no UI to call it**.

8. **Text-to-speech & Response:**
   - Back in `submit_voice()`, `_voice_reply(result, language)` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L252-L287)) selects a localized Telugu/English prompt (returning `None` for `check_balance` and `daily_summary`).
   - `tts.speak(reply_text, language)` ([backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py#L33-L93)) checks the 128-entry LRU cache or calls Gnani Timbre (`https://api.vachana.ai/api/v1/tts/inference`). Base64 WAV bytes are attached to `audio`.
   - `_write_voice_log()` appends timing and outcome metadata to `data/voice_requests.jsonl`.
   - Frontend `handleVoiceOrTextResult()` ([frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L346-L383)) plays `replyAudio` (`playReplyAudio`), renders `#transcript-box`, and displays `#confirm-card` (for `transaction_confirmation` or `customer_creation_confirmation`).

9. **Confirmation → Ledger processing → Database write:**
   - User taps **✓ అవును Confirm** (`onConfirm()` in [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L500-L539)) → `postConfirm(pendingId)` → `POST /api/confirm/{pending_id}` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L120-L143)).
   - `pipeline.confirm_pending(pending_id)` acquires `BEGIN IMMEDIATE` in SQLite:
     - If `interaction_state == "customer_creation_confirmation"`: re-checks resolution, inserts customer via `ledger._add_customer_on_connection()`, inserts a *new* pending transaction row (`resumed_pending_id`), updates original row to `customer_created`, and returns `confirmation_required` with the new `pending_id`. Frontend shows the second confirmation card.
     - If `interaction_state == "transaction_confirmation"`: inserts into `transactions` via `ledger._add_transaction_on_connection()`, calculates new balance via `ledger._get_balance_on_connection()`, marks `pending_entries.status = 'confirmed'`, and commits.
   - Frontend hides the confirm card, shows a toast, and calls `refreshAll()` (`GET /api/summary/today` and `GET /api/customers`).

---

## 2. Step Implementation Matrix

| Pipeline Step | Implemented? | Where | Notes / Gaps |
|---|---|---|---|
| User input (Mic & Text) | **Yes** | [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js), [frontend/voice.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/voice.js) | Frontend does not forward `pendingId` on voice/text submit |
| Frontend API adapter | **Partial** | [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js) | Missing `choosePendingCustomer` call; maps `balance` & `daily_summary` to generic `"Transaction recorded"` toast; maps `clarification_required` to `"error"` |
| API endpoints | **Yes** | [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) | Missing endpoint to update missing amount/customer on an incomplete `pending_id` |
| Speech-to-text (Prisma) | **Yes** | [backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py), [backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py) | Requires `ffmpeg` on `PATH` for WebM/MP4 |
| Gemini extraction | **Yes** | [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py) | Synchronous call; `undo_last` extracted but ignored downstream |
| Validation | **Yes** | [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py) | Strict Pydantic v2 models |
| Customer resolution | **Yes** | [backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py) | RapidFuzz + honorifics; disambiguation UI missing on frontend |
| Ledger processing | **Yes** | [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py) | `undo_last` only works via `POST /api/undo`, not voice/text; `daily_summary` uses server `'localtime'` |
| Confirmation & TTL | **Yes** | [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py) | 5-min TTL + `BEGIN IMMEDIATE` + 2-step customer creation |
| Database/storage | **Yes** | [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py) | SQLite (`kirana.db`); `voice_requests.jsonl` written to local container path |
| Response & TTS | **Yes** | [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py), [backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py) | TTS skipped on `check_balance` & `daily_summary` |
