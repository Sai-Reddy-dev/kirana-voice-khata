# Environment Configuration

Kirana Voice Khata reads configuration from environment variables (or a local,
gitignored `.env` file). Start by copying [`.env.example`](../.env.example) to
`.env` and replacing the placeholders with your own credentials.

> **Security note:** Never commit `.env` or real API keys to Git. All examples
> below use placeholders.

## 1. Gemini API Key

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `GEMINI_API_KEY` | For NLP extraction | Unset | Google Gemini API key used by `backend/extractor.py` to extract structured intents, customers, amounts, items, and dates from text/transcripts. |

Example:

```env
GEMINI_API_KEY=your-gemini-api-key
```

## 2. Gnani Prisma Credentials (Speech-to-Text)

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `PRISMA_API_KEY` | For voice STT | Unset | Gnani Prisma API key used by `backend/stt.py` for Telugu/English speech-to-text transcription. |
| `PRISMA_BASE_URL` | No | `https://api.vachana.ai/stt/v3` | Optional endpoint override if Gnani provides a different STT URL. |

Example:

```env
PRISMA_API_KEY=your-gnani-prisma-api-key
PRISMA_BASE_URL=https://api.vachana.ai/stt/v3
```

## 3. Gnani Timbre Credentials (Text-to-Speech)

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `TIMBRE_API_KEY` | For voice TTS | Unset | Gnani Timbre API key used by `backend/tts.py` to generate spoken Telugu/English replies. |
| `TIMBRE_BASE_URL` | No | `https://api.vachana.ai/api/v1/tts/inference` | Optional endpoint override if Gnani provides a different TTS URL. |

Example:

```env
TIMBRE_API_KEY=your-gnani-timbre-api-key
TIMBRE_BASE_URL=https://api.vachana.ai/api/v1/tts/inference
```

## 4. Database Configuration

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `DATABASE_PATH` | No (recommended in Docker/Render) | `data/kirana.db` | Path to the SQLite database file. Set to `/var/data/kirana.db` in Docker Compose and Render persistent disk deployments. Parent directories are created automatically. |

Example:

```env
DATABASE_PATH=/var/data/kirana.db
```

## 5. Server and Frontend Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `PORT` | No | `10000` (Docker/Render) / `8000` (local CLI) | HTTP port the FastAPI/Uvicorn server binds to. |
| `APP_URL` | No | `http://localhost:10000` | Browser URL hint used in Docker Compose configuration. |
| `KVK_BACKEND_URL` | No | `http://127.0.0.1:8000` | Vite dev-server `/api` proxy target (`frontend/vite.config.js`) when running `npm run dev` against a non-default backend URL. |

Example `.env` (placeholders only):

```env
PORT=10000
DATABASE_PATH=data/kirana.db
GEMINI_API_KEY=your-gemini-api-key
PRISMA_API_KEY=your-gnani-prisma-api-key
PRISMA_BASE_URL=https://api.vachana.ai/stt/v3
TIMBRE_API_KEY=your-gnani-timbre-api-key
TIMBRE_BASE_URL=https://api.vachana.ai/api/v1/tts/inference
```

## Startup Behavior Without AI Keys

The application starts and serves the dashboard, customer ledger, stock
reminders, orders, and health checks (`/health`, `/health/ready`) even when
`GEMINI_API_KEY`, `PRISMA_API_KEY`, or `TIMBRE_API_KEY` are unset. Voice/NLP
endpoints return clear `503` configuration errors without exposing secrets.
