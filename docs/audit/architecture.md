# Kirana Voice Khata — Current Architecture

## 1. High-Level Architecture
Kirana Voice Khata is currently structured as a **single-origin monolithic web application** in production and a **two-process proxied setup** in local development:

- **Production / Docker (`Dockerfile` + `backend/main.py`):**
  - Multi-stage Docker build compiles `frontend/` into static assets (`frontend/dist`) using Node 22 + Vite.
  - A single Python 3.12 FastAPI + Uvicorn server serves both `/api/*` endpoints and the built SPA/PWA static files (`/` and `/{full_path:path}`).
  - All HTTP requests (except `/health`) pass through an HTTP Basic Auth middleware (`demo_access`) when `RENDER=true` or `DEMO_AUTH_REQUIRED=true`.
  - State persists to a local SQLite file (`DATABASE_PATH`, `/var/data/kirana.db` on Render's persistent disk) and an append-only JSONL log (`data/voice_requests.jsonl`).

- **Local Development:**
  - FastAPI runs on `http://127.0.0.1:8000`.
  - Vite dev server runs separately (typically `:5173`) and proxies `/api` requests to `http://127.0.0.1:8000` ([frontend/vite.config.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/vite.config.js#L13-L19)).

```mermaid
flowchart TD
    User["Shopkeeper Browser (PWA / Mobile / Desktop)"] -->|"Same-origin HTTP (GET / & /api/*)"| Auth["FastAPI Middleware: demo_access (HTTP Basic)"]
    Auth -->|"/health (bypassed)"| Health["GET /health"]
    Auth -->|"Static routes"| Static["frontend/dist (index.html, assets, sw.js)"]
    Auth -->|"/api/* routes"| Router["FastAPI APIRouter (/api)"]

    Router -->|"POST /api/voice"| Audio["audio.py (FFmpeg WebM/MP4 -> WAV)"]
    Audio --> STT["stt.py -> Gnani Prisma v3.0"]
    STT --> Pipeline["pipeline.py (Orchestrator & TTL State)"]
    Router -->|"POST /api/text"| Pipeline

    Pipeline --> Extractor["extractor.py -> Gemini API"]
    Pipeline --> Resolver["resolver.py (RapidFuzz)"]
    Pipeline --> Ledger["ledger.py (SQLite Ledger & Math)"]
    Router -->|"POST /confirm, /cancel, /pending/{id}/customer"| Pipeline
    Router -->|"POST /undo, GET /customers, /ledger, /summary/today"| Ledger

    Ledger --> DB[("SQLite: kirana.db")]
    Pipeline --> DB
    Resolver --> DB

    Router -->|"POST /api/voice reply"| TTS["tts.py -> Gnani Timbre v2.5 + 128-entry LRU Cache"]
    Router -->|"Timing & outcome log"| Log[("data/voice_requests.jsonl")]
```

## 2. Backend Module Architecture (`backend/`)

| Module | Responsibility | Key Functions / Classes |
|---|---|---|
| [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) | App lifecycle (`init_db()`), HTTP Basic Auth middleware (`demo_access`), `/health`, SPA static file serving | `lifespan()`, `demo_access()`, `root()`, `health()`, `frontend_or_not_found()` |
| [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) | HTTP endpoints under `/api`, Pydantic request bodies, spoken decision detection, TTS reply selection, JSONL timing logger | `submit_voice()`, `submit_text()`, `confirm()`, `choose_pending_customer()`, `cancel()`, `undo()`, `customers()`, `customer_ledger()`, `today_summary()`, `_spoken_decision()`, `_voice_reply()`, `_write_voice_log()` |
| [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py) | Core business workflow: orchestrates extraction, customer resolution, 5-minute TTL `pending_entries`, two-step customer creation, and atomic confirmation/cancellation | `handle_text()`, `confirm_pending()`, `cancel_pending()`, `select_pending_customer()`, `get_pending_entry()` |
| [backend/extractor.py](file:///c:/Users/saiga/kirana-voice-khata/backend/extractor.py) | Gemini API client, system prompt loading (`prompts/extract_system.txt`), retry & fallback model logic, error/secret redaction | `extract_transaction()`, `_generate_with_retry()`, `_parse_extraction_response()`, `_sanitized_error_message()` |
| [backend/resolver.py](file:///c:/Users/saiga/kirana-voice-khata/backend/resolver.py) | Honorific stripping (`anna`, `akka`, `garu`, `bhai`, `ji`, `sir`) and RapidFuzz `fuzz.ratio` customer matching with ambiguity detection | `normalize_customer_name()`, `resolve_customer()`, `resolve_customer_on_connection()` |
| [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py) | Customer CRUD, immutable transaction inserts, dynamic balance aggregation, voiding (`is_voided = 1`), daily summary | `add_customer()`, `add_credit()`, `add_payment()`, `get_balance()`, `get_customer_ledger()`, `void_last()`, `daily_summary()`, `list_customers()` |
| [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py) | SQLite connection factory (`PRAGMA foreign_keys = ON`), schema creation, inline column/data migrations | `get_connection()`, `init_db()` |
| [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py) | Pydantic v2 domain schemas | `Item`, `TransactionExtraction`, `CustomerCreate`, `TransactionCreate`, `CustomerMatch`, `CustomerResolution` |
| [backend/audio.py](file:///c:/Users/saiga/kirana-voice-khata/backend/audio.py) | Audio MIME validation and `ffmpeg` subprocess transcoding to 16 kHz mono WAV | `prepare_audio()` |
| [backend/stt.py](file:///c:/Users/saiga/kirana-voice-khata/backend/stt.py) | Gnani Prisma v3.0 REST client and typed exception hierarchy | `transcribe()`, `STTInvalidAudioError`, `STTTimeoutError`, `STTConfigurationError`, `STTProviderError` |
| [backend/tts.py](file:///c:/Users/saiga/kirana-voice-khata/backend/tts.py) | Gnani Timbre v2.5 REST client with thread-safe `OrderedDict` LRU cache (128 entries) | `speak()`, `clear_cache()` |
| [backend/numbers.py](file:///c:/Users/saiga/kirana-voice-khata/backend/numbers.py) | Standalone Telugu number parser (currently dead code, unused by pipeline) | `parse_telugu_number()` |

## 3. Frontend Module Architecture (`frontend/`)

| File | Responsibility |
|---|---|
| [frontend/index.html](file:///c:/Users/saiga/kirana-voice-khata/frontend/index.html) | Bilingual single-page markup containing `#main-view`, `#ledger-view`, `#confirm-card`, `#toast`, and `#modal` |
| [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js) | UI controller & state machine (`idle`, `recording`, `processing`, `customer_creation_confirmation`, `transaction_confirmation`, `success`, `error`), DOM wiring, audio playback, ledger rendering, undo modal |
| [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js) | Same-origin `fetch()` wrapper (`BASE = window.KVK_API_BASE \|\| ""`) and defensive response adapters (`adaptBackendVoiceResponse`, `adaptCustomers`, `adaptLedger`, `adaptSummary`) |
| [frontend/voice.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/voice.js) | `VoiceRecorder` wrapping `MediaRecorder` + `getUserMedia` + duration timer, plus `base64ToAudioBlob` / `makePlayableAudio` |
| [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js) | Telugu + English string dictionary (`t`), Telugu month date formatters, and Indian Rupee grouping formatter (`formatRupees`) |
| [frontend/styles.css](file:///c:/Users/saiga/kirana-voice-khata/frontend/styles.css) | Mobile-first responsive stylesheet with design tokens and state-driven animations |
| [frontend/public/service-worker.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/service-worker.js) | App-shell precache (`kvk-v2-shell`) with stale-while-revalidate for static assets and network-only (with offline 503 JSON fallback) for `/api/*` |
| [frontend/public/manifest.json](file:///c:/Users/saiga/kirana-voice-khata/frontend/public/manifest.json) | PWA metadata (`display: standalone`, `lang: te`, 192px & 512px icons) |

## 4. Key Architectural Characteristics
- **Safety-first ledger separation:** The LLM never sees database IDs, never writes to SQLite, and never computes balances. Every write passes through Pydantic validation and explicit user confirmation.
- **Synchronous backend I/O:** Route handlers in [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) are synchronous `def` functions (executed in FastAPI's anyio worker threadpool), performing blocking `requests.post()`, `subprocess.run()`, `genai.Client`, and `sqlite3` calls sequentially per request.
- **Coupled single-origin assumptions:** No `CORSMiddleware` exists, and authentication relies on browser-native HTTP Basic prompts on the same origin.
