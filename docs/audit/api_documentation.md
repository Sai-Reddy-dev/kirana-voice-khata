# Kirana Voice Khata — API Documentation

All routes are defined in [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) and [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) (prefixed with `/api`).

When `RENDER=true` or `DEMO_AUTH_REQUIRED=true`, **every route except `GET /health`** requires `Authorization: Basic <base64>` matching `DEMO_USERNAME` / `DEMO_PASSWORD` (returning `401` with `WWW-Authenticate: Basic realm="Kirana Voice Khata Demo"`, or `503` if credentials are not configured).

---

## 1. Platform & Static Routes ([backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py))

### `GET /health`
- **Auth:** Exempt.
- **Response (`200`):** `{"status": "ok"}`.
- **Used by:** Render health check (`render.yaml`).

### `GET /`
- **Response (`200`):** Serves `frontend/dist/index.html` if built; otherwise JSON `{"message": "Kirana Voice Khata API is running"}`.

### `GET /{full_path:path}`
- Rejects `/api` and `/api/*` with JSON `404` (`{"detail": "Not Found"}`).
- Serves static files inside `frontend/dist/` (with path-traversal protection).
- Falls back to `frontend/dist/index.html` for navigation requests (`Accept: text/html`), else `404`.

---

## 2. Ledger & Transaction API Routes ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py))

### `POST /api/voice`
Processes a recorded audio file through STT → spoken decision or Gemini extraction → pipeline → TTS.
- **Content-Type:** `multipart/form-data`
- **Form fields:**
  - `audio_file`: Uploaded audio file (max 15 MB; WAV/MP3/OGG/FLAC/AAC/M4A passed through; WebM/MP4 converted via `ffmpeg`).
  - `pending_id` *(optional string)*: Positive integer string (up to 19 digits) for spoken `avunu`/`అవును` or `vaddu`/`వద్దు`.
  - `language` *(optional string, default `"te-IN"`)*: `"te-IN"` or `"en-IN"`.
- **Response envelope:**
  ```json
  {
    "transcript": "...",
    "result": { "status": "...", "...": "..." },
    "spoken_reply": "..." | null,
    "audio": { "content_type": "audio/wav", "data": "<base64>" } | null,
    "timings_ms": { "stt": 0.0, "pipeline": 0.0, "tts": 0.0, "total": 0.0 }
  }
  ```
- **Status codes:**
  - `200`: `confirmation_required`, `customer_creation_confirmation`, `clarification_required`, `confirmed`, `cancelled`, `balance`, `daily_summary`, `unknown_intent`, `unclear`
  - `400`: Missing audio or `STTInvalidAudioError` (`invalid_audio`)
  - `404`: Pending entry `not_found`
  - `409`: `already_confirmed`, `already_cancelled`, `confirmation_in_progress`, `customer_required`, `amount_required`, `pending_id_required`
  - `410`: Pending entry `expired`
  - `413`: Audio > 15 MB
  - `422`: `invalid_language` or `invalid_pending_id`
  - `500`: Unhandled pipeline error or `voice_log_unavailable`
  - `502`: `stt_unavailable` or Gemini `RuntimeError` (`pipeline_failed`)
  - `503`: `stt_not_configured` or SQLite locked/busy (`retryable_error`)
  - `504`: `stt_timeout`

### `POST /api/text`
Processes a text utterance (or typed confirmation `avunu`/`అవును`/`vaddu`/`వద్దు`).
- **Request JSON (`TextRequest`):**
  ```json
  {
    "text": "రాము దగ్గర 500 రూపాయలు బాకీ",
    "pending_id": 12
  }
  ```
  `text` is trimmed and must be 1–5000 chars (`422` if blank). `pending_id` is optional (`> 0`).
- **Response (`200`):** Direct pipeline result dict (e.g., `confirmation_required`, `customer_creation_confirmation`, `clarification_required`, `balance`, `daily_summary`, `unknown_intent`, `confirmed`, `cancelled`).
- **Errors:**
  - `404` / `409` / `410` / `422` via `_pending_response()` when processing a `pending_id` decision.
  - `422`: Blank input or `invalid_input`.
  - `502`: Gemini extraction service failure (`RuntimeError`) or `invalid_extraction`.
  - `503`: SQLite locked/busy (`retryable_error`, `Retry-After: 1`).
  - **Note:** Repeated `"vaddu"` on an already-cancelled `pending_id` returns `200 {"status": "cancelled", ...}` instead of `409` because [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L102-L103) short-circuits before `_pending_response()`.

### `POST /api/confirm/{pending_id}`
Confirms a pending transaction or pending customer creation.
- **Path param:** `pending_id` (`int > 0`).
- **Response (`200`):**
  - If confirming transaction: `{"status": "confirmed", "pending_id": 1, "transaction_id": 10, "transaction": {...}, "balance": 500}`
  - If confirming `customer_creation_confirmation`: `{"status": "confirmation_required", "pending_id": 2, "customer_creation_pending_id": 1, "customer_created": true, "customer": {...}, "transaction": {...}, ...}`
- **Errors:** `404` (`not_found`), `409` (`already_confirmed`, `cancelled`, `confirmation_in_progress`, `customer_required`, `amount_required`), `410` (`expired`), `503` (`retryable_error`).

### `POST /api/pending/{pending_id}/customer`
Selects a customer from `candidate_customer_ids` for a `multiple_matches` pending entry.
- **Path param:** `pending_id` (`int > 0`).
- **Request JSON (`CustomerIdRequest`):** `{"customer_id": 4}` (`int > 0`).
- **Response (`200`):** `confirmation_required` payload with resolved `customer` and `transaction`.
- **Errors:** `404`, `409`, `410`, `422` (`invalid_customer_selection` if `customer_id` was not in `candidate_customer_ids`), `503` (`retryable_error`).
- **Frontend status:** **Unused by `frontend/api.js` / `frontend/app.js`.**

### `POST /api/cancel/{pending_id}`
Cancels a pending entry (and its `resumed_pending_id` if already in `customer_created` state).
- **Path param:** `pending_id` (`int > 0`).
- **Response (`200`):** `{"status": "cancelled", "pending_id": 1, "expires_at": "..."}`.
- **Errors:** `404` (`not_found`), `409` (`already_confirmed`, `confirmation_in_progress`), `410` (`expired`), `503` (`retryable_error`).
- **Note:** Repeated cancel returns `200` `cancelled` due to line 190 in [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L190-L191).

### `POST /api/undo`
Voids (`is_voided = 1`) the most recent non-voided transaction for a specific customer.
- **Request JSON (`CustomerIdRequest`):** `{"customer_id": 1}`.
- **Response (`200`):**
  ```json
  {
    "status": "voided",
    "transaction_id": 10,
    "balance": 200,
    "transaction": { "id": 10, "customer_id": 1, "transaction_type": "credit", "amount": 300, "description": "...", "created_at": "...", "is_voided": 1 }
  }
  ```
- **Errors:** `404` (`Unknown customer ID: ...`), `409` (`No non-voided transactions for customer ID: ...`).

### `GET /api/customers`
Lists all customers ordered by `id ASC`.
- **Response (`200`):**
  ```json
  {
    "customers": [
      { "id": 1, "name": "రాము", "created_at": "2026-11-10 05:39:39" }
    ]
  }
  ```
- **Contract note:** Does **not** return `balance` per customer, so `frontend/app.js` renders `"అందుబాటులో లేదు · Not provided"` on every customer card in the main list.

### `GET /api/customers/{customer_id}/ledger`
Returns a customer's transaction history (`id ASC`) and computed balance.
- **Response (`200`):**
  ```json
  {
    "customer_id": 1,
    "transactions": [
      { "id": 1, "transaction_type": "credit", "amount": 500, "description": null, "created_at": "2026-11-10 05:39:45", "is_voided": 0 }
    ],
    "balance": 200
  }
  ```
- **Errors:** `404` (`Unknown customer ID: ...`).
- **Contract note:** Does not return `customer_name`, so [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L756) relies on `fallbackName` passed from the clicked card.

### `GET /api/summary/today`
Returns aggregated non-voided totals for the current day.
- **Response (`200`):**
  ```json
  {
    "total_credits": 0,
    "total_payments": 0,
    "transaction_count": 0
  }
  ```
