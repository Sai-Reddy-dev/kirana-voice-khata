# Kirana Voice Khata — Phase 0 Security Remediation Plan

**Status:** Frozen at Phase 0 (Planning Only — No Remediation Applied Yet)  
**Repository:** `https://github.com/Sai-Reddy-dev/kirana-voice-khata.git` (**PUBLIC**, verified `HTTP 200`)  
**Rules:** Do not rewrite Git history or force-push unless explicitly approved; never expose API keys, customer data, or secrets.

---

## Verified Clean Areas (No Secret Leak Found)
- **`.env` isolation:** `.env` is excluded in [.gitignore](file:///c:/Users/saiga/kirana-voice-khata/.gitignore#L3) and [.dockerignore](file:///c:/Users/saiga/kirana-voice-khata/.dockerignore#L25), and `git ls-files .env` confirmed it is **not tracked**.
- **Git history secret scan (136 commits):** Zero Google API keys (`AIza...`), zero private keys, and zero hardcoded provider credentials were found in Git history (the 7 `PRISMA_API_KEY` matches in `scripts/test_stt.py` were confirmed to be `os.getenv("PRISMA_API_KEY")`).
- **API error sanitization:** `extractor.py` (`_sanitized_error_message`) and `routes.py` redact secrets and internal database paths/queries from logs and HTTP error responses (verified by `test_internal_database_errors_are_not_returned_to_clients` and `test_extract_transaction_logs_safe_provider_metadata_and_retry_count`).

---

## Security & Operational Risks Requiring Remediation

### S1. SQLite Database (`data/kirana.db`) Is Tracked in a Public Git Repository
- **Severity:** High
- **Evidence from the audit:**
  - `git ls-files "*.db"` returned `data/kirana.db`, and `git log --all --stat -- data/kirana.db` shows it was committed in 8 commits (`811dbe6`, `77a307f`, `985843b`, `16aaa21`, `ce0b5c6`, `80e8d0a`, `f428143`, `607373b`) even though [`.gitignore`](file:///c:/Users/saiga/kirana-voice-khata/.gitignore#L33) includes `*.db`.
  - Working tree currently shows `M data/kirana.db` (uncommitted local modifications).
  - Because `Sai-Reddy-dev/kirana-voice-khata` is **public**, any data committed to `data/kirana.db` is publicly downloadable.
- **Affected files:**
  - [data/kirana.db](file:///c:/Users/saiga/kirana-voice-khata/data/kirana.db)
  - [.gitignore](file:///c:/Users/saiga/kirana-voice-khata/.gitignore)
- **Expected behavior:**
  - Live/local SQLite database files (`data/kirana.db`) should never be tracked in Git or modified during local development/test runs in a way that risks committing real customer/transaction records.
- **Proposed fix:**
  1. Confirm `data/kirana.db` contains only fictional demo records (never delete or overwrite it without user approval).
  2. When approved in a future phase, run `git rm --cached data/kirana.db` (preserving the local file on disk while untracking it from future commits) so `.gitignore` takes effect.
  3. Keep any demo sample dataset as an explicit code/JSON seed script using clearly fictional names instead of committing binary `.db` files.
  4. Leave existing Git history intact per audit rules (do not rewrite history or force-push).
- **Regression tests required:**
  - Verify `git ls-files "*.db"` returns empty after untracking, while `tests/test_database_config.py` still passes using temporary test paths.
- **Dependencies or risks:**
  - `git rm --cached data/kirana.db` will delete `data/kirana.db` on other clones upon `git pull` (which is desirable because `init_db()` auto-creates an empty DB on startup, as documented in [README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md#L102-L108)).

---

### S2. Unredacted Legacy Entries & Unisolated Test Writes in `data/voice_requests.jsonl`
- **Severity:** Medium
- **Evidence from the audit:**
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L22) hardcodes `VOICE_LOG_PATH = _PROJECT_ROOT / "data" / "voice_requests.jsonl"`, and lines `549–558` fail the entire `POST /api/voice` request with HTTP `500` (`voice_log_unavailable`) on `OSError`.
  - Early records in `data/voice_requests.jsonl` (`2026-11-09`) contain raw `transcript` and `extracted_json` fields (whereas current `_write_voice_log` writes only `timestamp`, `request_id`, `timings_ms`, `processing_duration_ms`, `outcome`).
  - Some tests in [tests/test_voice.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_voice.py) do not monkeypatch `routes.VOICE_LOG_PATH`, appending test entries to the real `data/voice_requests.jsonl` during `pytest` runs.
  - In Docker ([Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile#L28-L32)), `/app/data` is ephemeral container storage rather than `/var/data`.
- **Affected files:**
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py)
  - [tests/conftest.py](file:///c:/Users/saiga/kirana-voice-khata/tests/conftest.py), [tests/test_voice.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_voice.py)
- **Expected behavior:**
  - Voice timing logs never store transcripts/PII, never crash a successful `/api/voice` response on disk `OSError`, respect a configurable path/stdout logging, and test suites never write to production `data/voice_requests.jsonl`.
- **Proposed fix:**
  1. Add an autouse fixture in `tests/conftest.py` redirecting `routes.VOICE_LOG_PATH` to `tmp_path / "voice_requests.jsonl"`.
  2. Allow configuring `VOICE_LOG_PATH` via env var (e.g., `/var/data/voice_requests.jsonl` on Render) and log a warning instead of failing a completed voice response with `500` when file append raises `OSError`.
  3. Archive or rotate `data/voice_requests.jsonl` locally (only with explicit approval).
- **Regression tests required:**
  - Test that `POST /api/voice` still returns `200` (with warning logged) or graceful handling when `VOICE_LOG_PATH` is unwritable (update `tests/test_voice.py` expectation if `500` assertion exists).
  - Verify `pytest` does not modify `data/voice_requests.jsonl`.
- **Dependencies or risks:**
  - Check existing tests in `tests/test_voice.py` to see if any test explicitly asserts `logging_error == "voice_log_unavailable"` / status `500`.

---

### S3. Unauthenticated Public AI/Speech Endpoints Lack Rate Limiting Against Credit Abuse
- **Severity:** Medium–High (Cost / DoS risk on public Render URL)
- **Evidence from the audit:**
  - HTTP Basic Auth (`demo_access()`) was removed in [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) so evaluators can open the Render URL without a login popup.
  - `POST /api/voice` and `POST /api/text` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L69), [#L323](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L323)) directly invoke paid external APIs (Gnani Prisma STT, Gemini, Gnani Timbre TTS) with a 15 MB audio cap and 5000-char text cap, but **no per-IP rate limiting or concurrency cap**.
- **Affected files:**
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py), [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py)
- **Expected behavior:**
  - The public demo remains login-free while protecting paid Gemini and Gnani credits against automated flooding or oversized requests.
- **Proposed fix:**
  1. Add lightweight in-memory per-IP rate limiting (e.g., sliding window on `POST /api/voice` and `POST /api/text`, returning `429 Too Many Requests` with `Retry-After`) without adding a login screen or heavy dependencies.
  2. Tighten text/audio bounds if appropriate (e.g., max text length `500–1000` chars and max audio duration `30s`, matching Gnani Prisma's documented 30s limit in [docs/api_notes.md](file:///c:/Users/saiga/kirana-voice-khata/docs/api_notes.md#L24)).
  3. Configure provider-side spend/quota caps in Google AI Studio and Gnani dashboard.
- **Regression tests required:**
  - Test that normal demo usage passes below threshold and bursting past the limit returns HTTP `429` cleanly.
- **Dependencies or risks:**
  - Behind Render's reverse proxy, client IP detection must inspect `X-Forwarded-For` safely (or `request.client.host` fallback).

---

### S4. Daily Summary Timezone Mismatch & Missing CORS Allowlist for Future Split
- **Severity:** Low (current single-origin), Medium (when deployed in UTC container / split origin)
- **Evidence from the audit:**
  - [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L243) uses SQLite `date(created_at, 'localtime') = date('now', 'localtime')`, which evaluates in UTC inside Linux Docker containers rather than IST (`Asia/Kolkata`).
  - [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) has no `CORSMiddleware` (safe while single-origin on Render; required only if frontend/backend are later separated).
- **Affected files:**
  - [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py)
  - [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py) (only if split later)
- **Expected behavior:**
  - `daily_summary()` aggregates transactions for the shop's IST calendar day (`+05:30`) consistently on both Windows and Linux containers.
- **Proposed fix:**
  - Replace `'localtime'` in `ledger.daily_summary()` with explicit IST offset (`'+330 minutes'` in SQLite `date(created_at, '+330 minutes') = date('now', '+330 minutes')`) or explicit UTC range boundaries computed in Python `ZoneInfo("Asia/Kolkata")`.
- **Regression tests required:**
  - `tests/test_ledger.py`: test transactions near UTC midnight (`18:31 UTC` = `00:01 IST` next day) are bucketed under the IST date.
- **Dependencies or risks:**
  - Must ensure `test_daily_summary_excludes_voided_transactions` in `tests/test_ledger.py` remains passing across timezones.
