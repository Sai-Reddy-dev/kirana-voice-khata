# Kirana Voice Khata — Future Architecture Recommendation (Hackathon v2)

## 1. Target Requirements Alignment
For the next hackathon version, the architecture must support:
- Public demo URL with **no mandatory login** and **no shopkeeper name/password screen**.
- **Separate frontend (Vercel)** and **backend (Render)** deployments.
- **Proper persistent database** (surviving Render restarts/redeploys without paid disk lock-in).
- **Realistic sample dataset** preloaded for immediate judge exploration.
- **Retained core capabilities:** Telugu voice entry (Gnani Prisma STT + Gemini + Gnani Timbre TTS), confirmation gate, and deterministic ledger calculations.

---

## 2. Recommended Target Architecture

```mermaid
flowchart LR
    Judge["Hackathon Judge / User Browser"] -->|"HTTPS"| Vercel["Vercel Static Hosting (frontend/dist PWA)"]
    Vercel -->|"Cross-origin HTTPS + CORS (VITE_API_BASE_URL)"| Render["Render Web Service (FastAPI + Uvicorn + FFmpeg)"]
    Render -->|"Rate Limit + Input Guard"| API["FastAPI Routes (/api/*)"]
    API --> STT["Gnani Prisma v3.0 STT"]
    API --> Gemini["Gemini Structured Extraction"]
    API --> TTS["Gnani Timbre v2.5 TTS"]
    API --> Postgres[("Managed PostgreSQL (Neon / Supabase / Render Postgres)")]
```

### Key Architectural Decisions

1. **Frontend on Vercel (`frontend/`):**
   - Keep the lightweight Vite + Vanilla JS PWA stack (fast builds, zero framework migration risk).
   - Replace `window.KVK_API_BASE || ""` in [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L15) with `import.meta.env.VITE_API_BASE_URL || ""` (keeping `window.KVK_API_BASE` as optional runtime fallback so existing local Vite proxy still works).
   - Add `vercel.json` in `frontend/` for clean SPA routing and cache headers on `service-worker.js` and `manifest.json`.
   - Remove HTTP Basic auth assumptions and update `service-worker.js` to only intercept same-origin static assets (cross-origin API requests to Render pass straight to the network).

2. **Backend on Render (`backend/`):**
   - Deploy FastAPI as a Docker Web Service (keeping `ffmpeg` in `Dockerfile` for WebM/MP4 voice conversion, while removing frontend Node build stage and unused `libportaudio2`/`libsndfile1` + `sounddevice`/`soundfile` from production).
   - Add FastAPI `CORSMiddleware` in `backend/main.py` configured via `ALLOWED_ORIGINS` env var (e.g., `https://<app>.vercel.app,http://localhost:5173`).
   - Disable `demo_access()` by default (remove `RENDER=true` auto-enforcing Basic Auth) so judges get zero-friction public access.

3. **Abuse & API-Credit Protection Without a Login Wall:**
   Since there is no login screen, protect paid Gemini/Gnani credits using lightweight server safeguards:
   - Per-IP sliding-window rate limiting on `POST /api/voice` and `POST /api/text` (e.g., `20 requests/minute`, `150/day` per IP via `slowapi` or an in-memory/DB limiter).
   - Strict audio duration/size cap (keep 15 MB / add e.g. 30-second audio check) and text length cap (`500` chars).
   - Optional *"Reset Demo Data"* admin/maintenance endpoint protected by a secret header if judges dirty the sample data.

4. **Proper Database: Managed PostgreSQL (Neon or Supabase Free Tier / Render Postgres):**
   - **Why Postgres over SQLite:** Render's free Web Service has an ephemeral filesystem; SQLite loses all data on sleep/redeploy, and Render's persistent disk requires a paid plan. Managed PostgreSQL gives ACID transactions, row-level locking (`SELECT ... FOR UPDATE`), `TIMESTAMPTZ` (clean IST `Asia/Kolkata` daily summary queries), and persistence across restarts.
   - **Clean abstraction:** Introduce a repository/DB layer (using `psycopg` v3 or `SQLAlchemy` + `Alembic`) while preserving SQLite fallback locally via `DATABASE_URL` when running unit tests.

5. **Realistic Sample Dataset (Idempotent Seeder):**
   - Create `backend/seed.py` (invoked optionally at startup when `SEED_DEMO_DATA=true` and `customers` table is empty, or via CLI).
   - Seed 6–8 realistic fictional Telugu *kirana* customers (e.g., రాము / Ramu, సీత / Sita, సురేష్ కుమార్ / Suresh Kumar, సురేష్ రెడ్డి / Suresh Reddy — great for demonstrating fuzzy disambiguation!, లక్ష్మి / Lakshmi, మోహన్ / Mohan) with realistic past credits, partial repayments, one settled (`₹0`) customer, one voided entry, and today's IST transactions so the summary cards and ledgers look alive immediately upon opening the public URL.

6. **Fix High-Impact Functional Gaps During Migration:**
   - Include `balance` in `GET /api/customers` so the customer list displays real dues and sorts highest dues first.
   - Include `customer_name` in `GET /api/customers/{customer_id}/ledger`.
   - Render `balance` and `daily_summary` responses cleanly in `frontend/app.js` (and add Telugu/English TTS readouts for them in `routes.py` `_voice_reply()`).
   - Wire `undo_last` intent in `pipeline.handle_text()` (returning a `confirmation_required` or calling `void_last` safely through confirmation).
   - Add candidate selection buttons in `#confirm-card` wired to `POST /api/pending/{pending_id}/customer` for `multiple_matches`, and forward `pendingId` in `postVoice()`/`postText()` when `#confirm-card` is active.
   - Replace hardcoded `VOICE_LOG_PATH` file failure (`500`) with structured stdout logging (Render captures stdout logs automatically without ephemeral disk errors).

---

## 3. Non-Breaking Migration Plan

1. **Step 1 — Fix Contract & Pipeline Bugs (Keep Existing SQLite & Tests Passing):**
   - Add `balance` to `GET /api/customers`, fix `daily_summary` IST timezone, wire `undo_last`, fix repeated cancel `409`, make `VOICE_LOG_PATH` non-fatal/stdout-first, and fix frontend handling for `balance`, `daily_summary`, `clarification_required` disambiguation, and `pendingId` forwarding.
   - Keep all 196 pytest + 19 node tests passing (expanding tests for the new UI/API paths).
2. **Step 2 — Decouple Frontend & Backend Configuration:**
   - Add `CORSMiddleware` (`ALLOWED_ORIGINS`) and configurable `DEMO_AUTH_REQUIRED` (default `false` even on Render).
   - Update `frontend/api.js` to use `import.meta.env.VITE_API_BASE_URL || window.KVK_API_BASE || ""` and add `frontend/vercel.json`.
   - Verify split local run (Vite on `:5173` directly calling FastAPI on `:8000` without proxy).
3. **Step 3 — Introduce PostgreSQL Adapter + Seed Dataset:**
   - Abstract `backend/database.py` to support `DATABASE_URL` (PostgreSQL via `psycopg`) while keeping `sqlite3` for fast in-memory/tmp pytest suites (or running pytest against Postgres too).
   - Add idempotent `backend/seed.py` with realistic Telugu kirana demo data.
4. **Step 4 — Deploy & Verify Public Hackathon Stack:**
   - Provision Managed Postgres (Neon/Supabase) → deploy Backend Docker image on Render (without `frontend-build` stage) with `DATABASE_URL`, `ALLOWED_ORIGINS`, `SEED_DEMO_DATA=true`, and API keys → deploy `frontend/` on Vercel with `VITE_API_BASE_URL=https://<render-service>.onrender.com`.
   - Verify `/health`, CORS preflight, voice recording (`MediaRecorder` → `ffmpeg` → Prisma → Gemini → Timbre), two-step confirmation, disambiguation, undo, and persistence across a Render service restart.
