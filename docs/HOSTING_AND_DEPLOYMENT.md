# Hosting and Deployment Guide

This guide covers production hosting for **Kirana Voice Khata** using the
included [`Dockerfile`](../Dockerfile), [`docker-compose.yml`](../docker-compose.yml),
and [`render.yaml`](../render.yaml) Blueprint.

## 1. Production Environment Variables

In [`render.yaml`](../render.yaml):
- `DATABASE_PATH` is set to `/var/data/kirana.db`.
- `GEMINI_API_KEY`, `PRISMA_API_KEY`, and `TIMBRE_API_KEY` are declared with
  `sync: false` so Render prompts for them securely in the dashboard without
  storing secrets in Git.
- Optional overrides (`PRISMA_BASE_URL`, `TIMBRE_BASE_URL`) can be added in the
  host environment if needed; defaults are built into `backend/config.py`.
- `PORT` is injected automatically by Render (defaults to `10000` in Docker).

## 2. Database Connection

- The backend uses SQLite (`backend/database.py`) resolved via
  `DATABASE_PATH` (`get_database_path()`).
- Connections use a 15s connect timeout (`SQLITE_CONNECT_TIMEOUT_SECONDS`),
  10s busy timeout (`SQLITE_BUSY_TIMEOUT_MS`), and `PRAGMA foreign_keys = ON`.
- Run a **single service instance** against the SQLite database file; do not
  horizontally scale multiple instances sharing one SQLite file.

## 3. Persistent Storage

- **Render ([`render.yaml`](../render.yaml)):** Mounts a 1 GB persistent disk
  (`kirana-demo-data`) at `/var/data`.
- **Docker Compose ([`docker-compose.yml`](../docker-compose.yml)):** Mounts the
  named volume `kirana_data` at `/var/data`.
- **Container permissions ([`Dockerfile`](../Dockerfile)):** Creates `/var/data`
  and `/app/data`, ensures ownership for the non-root `app` user (`uid 10001`),
  and runs `uvicorn` via `gosu app`.

## 4. Health Checks

- **`GET /health`**: Lightweight liveness endpoint returning `{"status": "ok"}`
  (configured as `healthCheckPath: /health` in `render.yaml`).
- **`GET /health/ready`**: Readiness endpoint verifying SQLite connectivity,
  schema version (`>= 1`), foreign keys, `prompts/extract_system.txt`, and
  `frontend/dist/index.html` (used by `Dockerfile` `HEALTHCHECK` and
  `docker-compose.yml`).

## 5. Logs

- **Application & HTTP logs:** FastAPI and Uvicorn log startup readiness,
  browser access URL (`http://localhost:<PORT>`), and request logs to
  `stdout`/`stderr` for Docker and Render log aggregation.
- **Voice pipeline telemetry:** `backend/routes.py` records request IDs,
  STT/extraction/pipeline/TTS latencies (`timings_ms`), outcomes, and error
  codes to `data/voice_requests.jsonl` without logging API keys or raw customer
  secrets.

## 6. Post-Deployment Verification

After deploying (or running `docker compose up --build`), verify:

1. `GET /health` returns HTTP `200` (`{"status": "ok"}`).
2. `GET /health/ready` returns HTTP `200` with `"ready": true` and
   `"database": {"connected": true}`.
3. `GET /` serves the built frontend (`frontend/dist/index.html`) with no
   login prompt.
4. `GET /docs` loads the FastAPI OpenAPI documentation.
5. `GET /api/dashboard` returns HTTP `200`.
6. Create a fictional customer/order, restart the container/service, and confirm
   the record persists on `/var/data/kirana.db`.
