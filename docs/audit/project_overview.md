# Kirana Voice Khata — Project Overview

## 1. Problem Solved
Small neighborhood grocery stores (*kirana* shops) in India commonly extend short-term informal credit (*appu* / *baaki* / *khata*) to regular customers and record repayments over time. Shopkeepers typically track these dues in paper notebooks, which are slow to search during busy counter hours, prone to arithmetic errors or lost pages, and difficult to update hands-free while handling groceries.

**Kirana Voice Khata** solves this by providing a Telugu-first voice and text ledger prototype that lets a shopkeeper speak or type natural Telugu, transliterated Telugu (Tenglish), or English sentences (for example, *"రాము దగ్గర 500 రూపాయలు అప్పు ఇచ్చాను"* or *"Ramesh ki 2 kilo biyyam 250 rupayalu appu"*) and turns them into structured, confirmation-gated credit and payment records with automatic balance calculation.

## 2. Target Users
- **Primary users:** Telugu-speaking and bilingual Telugu–English *kirana* shopkeepers who prefer speaking in their local language rather than filling out multi-field accounting forms.
- **Secondary users (current prototype scope):** Hackathon judges and demo evaluators testing the application using fictional customer data ([README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md#L1-L12)).
- **Scope limitation:** The current system models a single shop ledger with no multi-tenant shop separation or per-user accounts ([backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L27-L66)).

## 3. Main Purpose
The application's main purpose is to provide an accurate, safety-first **voice-assisted customer credit ledger** where:
1. External AI/speech services handle transcription, natural-language extraction, and spoken confirmation replies.
2. Deterministic Python and SQLite code handles customer resolution, pending-entry confirmation, voiding, and all balance/summary arithmetic—explicitly preventing the LLM from performing ledger math or writing directly to the database ([prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt#L185)).

## 4. Existing Features (Verified Against Source Code)

### Implemented and Wired End-to-End
- **Voice transaction & query submission (`POST /api/voice`):** Records audio in the browser (`MediaRecorder` in [frontend/voice.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/voice.js#L6-L158)), converts WebM/MP4 to 16 kHz mono WAV via `ffmpeg` if needed ([backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py#L35-L91)), transcribes via Gnani Prisma v3.0 ([backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py#L37-L97)), extracts structured intent via Gemini ([backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L249-L406)), and returns a Telugu/English TTS audio reply via Gnani Timbre v2.5 ([backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py#L33-L93)).
- **Manual text input (`POST /api/text`):** Collapsible *"టైప్ చేయండి / Type instead"* panel in [frontend/index.html](file:///c:/Users/saiga/kirana-voice-khata/frontend/index.html#L129-L153) submits typed utterances to `POST /api/text` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L69-L117)).
- **Two-step confirmation gate (`POST /api/confirm/{pending_id}`, `POST /api/cancel/{pending_id}`):** Transactions are stored in `pending_entries` with a 5-minute TTL (`_PENDING_ENTRY_TTL = timedelta(minutes=5)` in [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L15)) and only written to `transactions` upon explicit confirmation.
- **Two-step unknown customer creation:** When a transaction names a customer not found in `customers` (and has a valid, non-ambiguous amount), the backend enters `customer_creation_confirmation`, asks the shopkeeper whether to create the customer, creates the customer on confirmation, and generates a new pending transaction confirmation card ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L368-L455)).
- **Customer list & search:** Displays all customers from `GET /api/customers` with client-side name filtering ([frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L641-L702)).
- **Customer ledger view:** Clicking a customer opens their full transaction history (credits, payments, descriptions, dates, and voided entries) and current balance via `GET /api/customers/{customer_id}/ledger` ([frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L706-L790)).
- **Today's summary cards:** Displays today's total credits, payments received, and transaction count from `GET /api/summary/today` ([frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L623-L637)).
- **Undo last transaction (per selected customer):** When viewing a customer's ledger, the *"Undo last"* button opens a confirmation modal and calls `POST /api/undo` (`ledger.void_last`), marking the latest non-voided transaction with `is_voided = 1` without deleting history ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L208-L230)).
- **Bilingual Telugu/English PWA:** Mobile-first UI with `Noto Sans Telugu`, Web App Manifest, icons, and an app-shell Service Worker ([frontend/public/manifest.json](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/manifest.json), [frontend/public/service-worker.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/service-worker.js)).
- **Demo HTTP Basic access gate:** Optional locally, enforced automatically when `RENDER=true` or `DEMO_AUTH_REQUIRED=true` ([backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L29-L83)).

### Backend-Only or Incomplete Features
- **Voice/text spoken confirmation (`avunu`/`అవును`, `vaddu`/`వద్దు`):** Supported by `POST /api/voice` and `POST /api/text` when `pending_id` is supplied, but the frontend ([frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L303), [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L192)) never passes `pending_id` in voice or text requests.
- **Customer disambiguation (`POST /api/pending/{pending_id}/customer`):** Implemented in the backend for `multiple_matches`, but the frontend has no UI to display candidate matches or call this endpoint.
- **`undo_last` voice/text intent:** Defined in [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py#L25) and [prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt#L49-L53), but unhandled in `pipeline.handle_text()`, which treats it as `unknown_intent` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L732-L740)).
- **Voice/text `check_balance` and `daily_summary` UI display:** Returned cleanly by the backend, but mapped to generic `"Transaction recorded."` success toasts by [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L280-L281) and [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L366-L369).

## 5. How a User Interacts with the Application
1. **Landing screen (`#main-view`):** Shows today's date in Telugu, an online/offline indicator, three summary cards (Credit today, Payments today, Transaction count), a large circular microphone button, a collapsible text input box, the customer list with search, and an Undo button (disabled until a customer ledger is opened).
2. **Voice entry:** The user taps the microphone button (or presses `Space` when not typing in an input) to start recording, speaks a Telugu/English transaction, and taps again to stop. The audio is uploaded to `POST /api/voice`, and the recognized transcript plus a TTS reply are returned.
3. **Text entry:** Alternatively, the user expands *"టైప్ చేయండి / Type instead"*, types a sentence, and presses Enter or *"పంపండి / Send"*.
4. **Confirmation card:** If a transaction or new customer creation is pending, `#confirm-card` appears showing customer name, type (`credit`/`payment`), amount, items, description, and transcript, with **✓ అవును (Confirm)** and **✕ వద్దు (Cancel)** buttons.
5. **Customer ledger & undo:** Tapping any customer card switches to `#ledger-view`, displaying their current balance and chronological transaction list (with voided entries visually marked). Returning or staying selected enables the *"Undo last"* button.

## 6. How the Voice-Processing Pipeline Works
1. **Browser capture ([frontend/voice.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/voice.js#L30-L105)):** `VoiceRecorder` requests microphone access via `navigator.mediaDevices.getUserMedia({ audio: true })` and records using `MediaRecorder` (`audio/webm;codecs=opus`, falling back to `audio/webm`, `audio/ogg;codecs=opus`, or `audio/mp4`).
2. **Upload (`POST /api/voice` in [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L323-L560)):** Validates presence of `audio_file`, `language` (`te-IN` or `en-IN`), optional `pending_id`, and 15 MB size limit (`_MAX_AUDIO_BYTES`).
3. **Audio normalization ([backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py#L35-L91)):** Supported formats (`wav`, `mp3`, `ogg`, `flac`, `aac`, `m4a`) pass straight through. Browser containers (`audio/webm`, `video/webm`, `video/mp4`) are piped into `ffmpeg` (`-ac 1 -ar 16000 -c:a pcm_s16le -f wav`) with a 20-second timeout.
4. **Speech-to-Text ([backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py#L37-L97)):** Sends multipart `POST` to Gnani Prisma (`https://api.vachana.ai/stt/v3`, `model="prisma-v3.0"`, `language_code="indic-auto"`, timeout 20s) with header `X-API-Key-ID`.
5. **Decision or NLU extraction ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L443-L474)):** Checks `_spoken_decision(transcript)` for `"avunu"`/`"అవును"` or `"vaddu"`/`"వద్దు"`. Otherwise calls `pipeline.handle_text(transcript)` which invokes Gemini extraction (`extractor.extract_transaction()`).
6. **Text-to-Speech ([backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py#L33-L93)):** `_voice_reply()` selects a short localized Telugu or English confirmation/status phrase (returning `None` for read-only `check_balance` and `daily_summary`). `tts.speak()` checks an in-memory LRU cache (max 128 entries) and otherwise calls Gnani Timbre (`https://api.vachana.ai/api/v1/tts/inference`, `model="timbre-v2.5"`, voice `"Suhana"` for `te-IN` or `"Kaveri"` for `en-IN`, timeout 12s) returning 16 kHz mono WAV encoded as base64 in the JSON response.
7. **Timing log:** `_write_voice_log()` appends timings (`stt`, `pipeline`, `tts`, `total`) and `outcome` to `data/voice_requests.jsonl`.

## 7. How Customer Names Are Identified
Customer identification is handled deterministically by [backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py#L12-L86):
1. `normalize_customer_name(name)` lowercases, collapses whitespace, and strips trailing honorific tokens (`"anna"`, `"akka"`, `"garu"`, `"bhai"`, `"ji"`, `"sir"`).
2. All `(id, name, normalized_name)` rows are loaded from the `customers` table.
3. `rapidfuzz.process.extract()` computes `fuzz.ratio` scores between the normalized input and every normalized stored customer name.
4. Classification rules (default `threshold = 75`):
   - **Ambiguity check first:** If at least two candidates score `>= 60` and the top two are within `10` points (`all_matches[0]["score"] - all_matches[1]["score"] <= 10`), returns `status: "multiple_matches"` containing all candidates within 10 points of the top score (and `>= 60`).
   - **No matches `>= 75`:** Returns `status: "not_found"`.
   - **Multiple matches `>= 75`:** Returns `status: "multiple_matches"`.
   - **Single match `>= 75`:** Returns `status: "matched"`.

## 8. How Credit and Payment Transactions Are Processed
1. Gemini extracts `intent` (`add_credit` or `add_payment`), `customer_name`, `amount`, `items`, `confidence`, `amount_ambiguous`, and `description` into a `TransactionExtraction` Pydantic model ([backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py#L19-L40)).
2. `pipeline.handle_text()` creates a row in `pending_entries` (`transaction_type = "credit"` or `"payment"`, `amount = None` if `amount_ambiguous` else `extraction.amount`) and returns without touching `transactions` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L765-L821)).
3. Only after explicit confirmation via `pipeline.confirm_pending(pending_id)` does `ledger._add_transaction_on_connection()` validate `TransactionCreate` in strict mode (`strict=True`), verify the customer exists, and insert into `transactions` with `amount > 0` and `is_voided = 0` ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L47-L77)).
4. **Undo/Void:** `ledger.void_last(customer_id)` marks the highest-ID non-voided transaction for that customer as `is_voided = 1` instead of deleting it ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L208-L230)).

## 9. How Customer Balances Are Calculated
Balances are **never stored as mutable counters** and **never calculated by Gemini**. Instead, `ledger._get_balance_on_connection()` ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L143-L165)) computes the balance dynamically from immutable active ledger rows:
```sql
SELECT COALESCE(
    SUM(
        CASE transaction_type
            WHEN 'credit' THEN amount
            WHEN 'payment' THEN -amount
        END
    ),
    0
)
FROM transactions
WHERE customer_id = ? AND is_voided = 0
```
- **Credit (`add_credit`)** adds `+amount` to the customer's owed balance.
- **Payment (`add_payment`)** subtracts `-amount` from the customer's owed balance.
- **Voided rows (`is_voided = 1`)** are excluded from both customer balances and `daily_summary()`.

## 10. How Transaction Confirmation Works
- Pending entries expire after **5 minutes** (`_PENDING_ENTRY_TTL = timedelta(minutes=5)`), enforced in SQLite via `datetime(created_at) <= datetime('now', '-5 minutes')` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L50-L64)).
- `confirm_pending()` and `cancel_pending()` acquire a SQLite `BEGIN IMMEDIATE` write lock to prevent race conditions or duplicate confirmations ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L345)).
- **Standard confirmation:** `pending` -> writes `transactions` row -> updates `pending_entries.status = 'confirmed'` -> returns `status: "confirmed"`, `transaction_id`, `transaction`, and updated `balance`. Repeated confirmation returns HTTP 409 `already_confirmed`.
- **Two-step new customer confirmation:** If `interaction_state == 'customer_creation_confirmation'`, the first confirmation re-runs customer resolution inside `BEGIN IMMEDIATE`, creates the customer (if still not found), inserts a *new* `pending_entries` row for the transaction (`resumed_pending_id`), marks the original row `interaction_state = 'customer_created'`, and returns `confirmation_required` with the new `pending_id`. A second confirmation is required to write the transaction ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L368-L455)).
- **Cancellation:** Sets `cancelled_at = datetime('now')` (and also cancels `resumed_pending_id` if applicable).

## 11. What Happens When Speech Recognition Fails
- **Invalid/unsupported audio or missing `ffmpeg`:** `stt.transcribe()` raises `STTInvalidAudioError` -> `POST /api/voice` returns HTTP `400` with `result.status = "transcription_failed"`, `error = "invalid_audio"` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L383-L394)).
- **Timeout (>20s):** `STTTimeoutError` -> HTTP `504`, `error = "stt_timeout"`.
- **Missing or rejected API key (401/403):** `STTConfigurationError` -> HTTP `503`, `error = "stt_not_configured"`.
- **Provider outage or malformed JSON:** `STTProviderError` -> HTTP `502`, `error = "stt_unavailable"`.
- **Empty transcript (`""`):** Returns HTTP `200` with `result.status = "unclear"`, `message = "No speech was recognized. Please try again."` and synthesizes TTS `"దయచేసి మళ్లీ చెప్పండి."` (`te-IN`) or `"Please say that again."` (`en-IN`) ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L436-L441)).
- **TTS is skipped** for all non-200 STT failure outcomes (`invalid_request`, `invalid_audio`, `invalid_language`, `stt_timeout`, `stt_not_configured`, `stt_unavailable`) ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L513-L520)).

## 12. What Happens When Gemini Cannot Understand a Sentence
1. **Valid JSON with `intent = "unknown"`:** Gemini follows the safety prompt rules ([prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt#L64-L168)) and outputs `intent: "unknown"`. `pipeline.handle_text()` returns `status: "unknown_intent"` (HTTP `200`) with a helpful prompt, and no `pending_entries` or `transactions` row is created ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L732-L740)).
2. **Malformed JSON or Pydantic schema mismatch:** `extractor.extract_transaction()` retries generation once (`for attempt in range(2)`). If the second attempt also fails `ValueError`/`ValidationError`, it returns a safe fallback `TransactionExtraction(intent="unknown", customer_name=None, amount=None, items=[], confidence="low", amount_ambiguous=True, description=None)` ([backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L379-L396)).
3. **Ambiguous amount or missing details on transaction intents:** If Gemini sets `amount_ambiguous=True` or `amount=None` (or omits `customer_name`), `pipeline.handle_text()` creates a `pending_entry` and returns `status: "clarification_required"` with a question such as `"What amount should I record?"` or `"Which customer is this transaction for?"` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L777-L795)).
4. **Gemini API outage / non-retryable error:** Retries 5xx errors (`500, 502, 503, 504`) up to 4 attempts with exponential backoff (`2s, 4s, 8s`), then tries `_FALLBACK_MODEL` once; if still failing, raises `RuntimeError`, returning HTTP `502` from `/api/text` and `/api/voice` ([backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py#L170-L368), [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L108-L112)).
