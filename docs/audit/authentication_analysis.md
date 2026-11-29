# Kirana Voice Khata — Authentication & Access Control Analysis

## 1. Summary of Findings
A full scan of both `backend/` and `frontend/` confirms:
- **No sign-in / login page or HTML form** exists.
- **No logout endpoint or UI action** exists.
- **No shopkeeper name field, shop ID, or multi-shop tenant model** exists.
- **No session cookies, JWTs, OAuth, or per-user RBAC** exist.
- **The ONLY authentication mechanism** is a single shared **HTTP Basic Authentication middleware** (`demo_access`) in [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L29-L83).

## 2. Exact Implementation Details

### Backend (`backend/main.py`)
Lines 29–83 define `@app.middleware("http") async def demo_access(request: Request, call_next)`:
1. **Health exemption (line 31):** `GET /health` bypasses authentication unconditionally.
2. **Activation condition (lines 34–42):** Auth is active when **either**:
   - `RENDER` env var equals `"true"` (case-insensitive), **regardless** of `DEMO_AUTH_REQUIRED`, **or**
   - `DEMO_AUTH_REQUIRED` env var is `"1"`, `"true"`, or `"yes"`.
   - In local development (where neither is set), authentication is **disabled by default**.
3. **Fail-closed configuration check (lines 44–50):** If auth is required but `DEMO_USERNAME` or `DEMO_PASSWORD` is missing/empty, every protected request returns HTTP `503` `{"detail": "Demo access is not configured"}`.
4. **Credential verification (lines 52–80):**
   - Reads `Authorization: Basic <base64>` header.
   - Base64-decodes and splits on `:` into `(supplied_username, supplied_password)`.
   - Uses constant-time `hmac.compare_digest` against `DEMO_USERNAME` and `DEMO_PASSWORD`.
   - Rejects missing/invalid credentials with HTTP `401` `{"detail": "Authentication required"}` and `WWW-Authenticate: Basic realm="Kirana Voice Khata Demo"`.
5. **Protected scope:** All static frontend routes (`/`, `/assets/*`, `/manifest.json`, `/service-worker.js`) and all `/api/*` endpoints.

### Deployment & Documentation (`render.yaml`, `README.md`)
- [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml#L14-L19) explicitly sets `DEMO_AUTH_REQUIRED: "true"` and prompts for `DEMO_USERNAME` and `DEMO_PASSWORD` (`sync: false`).
- [README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md#L130-L176) documents this design and its browser acceptance test.

### Frontend (`frontend/api.js`, `frontend/test/api.test.js`)
- [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L24-L57) makes standard same-origin `fetch()` calls without setting any custom `Authorization` header or `credentials` override, relying on the browser's native HTTP Basic Auth dialog and credential cache when the user visits `/`.
- [frontend/test/api.test.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/api.test.js#L165-L193) explicitly verifies that HTTP `401` responses are preserved for both multipart (`/api/voice`) and JSON (`/api/text`) requests.
- There is no frontend UI for entering a shopkeeper name or password; the browser native popup appears solely because `backend/main.py` returns `401` + `WWW-Authenticate: Basic`.

## 3. Why the Application Currently Asks for Credentials
As explained in [README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md#L8-L11) and [README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md#L163-L176):
1. **Protecting paid external API credits:** Every `/api/voice` or `/api/text` call consumes external credits on **Gemini**, **Gnani Prisma STT**, and **Gnani Timbre TTS**.
2. **Preventing casual public abuse on Render:** Because `RENDER=true` is automatically set by Render, `demo_access()` forces evaluators to enter a shared demo username/password before loading the UI or calling API endpoints.
3. **Why no shopkeeper/user model exists:** The app has no per-user isolation or login system; HTTP Basic Auth is strictly a perimeter gate around a single shared demo database.
