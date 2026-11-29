
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse

from . import config
from .database import DatabaseConnectionError, check_database_health, init_db
from .errors import register_exception_handlers
from .routes import router


_LOGGER = logging.getLogger(__name__)
FRONTEND_DIST_DIR = config.DEFAULT_FRONTEND_DIST_DIR


def collect_readiness_checks() -> dict[str, Any]:
    """Inspect database connectivity, prompt assets, frontend dist, and optional AI flags."""
    db_status = check_database_health()
    prompt_ready = config.EXTRACT_SYSTEM_PROMPT_PATH.is_file()
    frontend_ready = (FRONTEND_DIST_DIR / "index.html").is_file()
    optional_integrations = config.get_feature_configuration_status()
    ready = bool(
        db_status.get("connected")
        and int(db_status.get("schema_version") or 0) >= config.SCHEMA_VERSION
        and prompt_ready
    )
    return {
        "ready": ready,
        "database": db_status,
        "checks": {
            "prompt_template": prompt_ready,
            "frontend_dist": frontend_ready,
        },
        "optional_integrations": optional_integrations,
    }


def run_startup_checks(application: FastAPI | None = None) -> dict[str, Any]:
    """Initialize SQLite schema/migrations and verify core startup readiness."""
    init_db()
    status = collect_readiness_checks()
    if not status["database"].get("connected"):
        raise DatabaseConnectionError("Startup database health verification failed")

    missing_optional = [
        name for name, configured in status["optional_integrations"].items() if not configured
    ]
    if missing_optional:
        _LOGGER.warning(
            "Starting without optional external AI keys configured for: %s",
            ", ".join(missing_optional),
        )
    if not status["checks"]["prompt_template"]:
        _LOGGER.warning("Extraction system prompt template file is missing")
    if application is not None:
        application.state.startup_status = status
    port = os.getenv("PORT", "8000")
    logging.getLogger("uvicorn.error").info(
        "Open Kirana Voice Khata in your browser: http://localhost:%s",
        port,
    )
    return status


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    run_startup_checks(application)
    yield


app = FastAPI(title="Kirana Voice Khata", lifespan=lifespan)
register_exception_handlers(app)
app.include_router(router)


@app.get("/")
def root():
    index_path = FRONTEND_DIST_DIR / "index.html"
    if index_path.is_file():
        return FileResponse(index_path)
    return {"message": "Kirana Voice Khata API is running"}


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/health/db")
def database_health():
    status = check_database_health()
    if not status["connected"]:
        return JSONResponse(status_code=503, content={"status": "unavailable", **status})
    return {"status": "ok", **status}


@app.get("/health/ready")
def readiness_health():
    status = collect_readiness_checks()
    if not status["ready"]:
        return JSONResponse(status_code=503, content={"status": "not_ready", **status})
    return {"status": "ready", **status}


@app.get("/{full_path:path}", include_in_schema=False)
def frontend_or_not_found(full_path: str, request: Request):
    normalized_path = full_path.lstrip("/")
    if normalized_path == "api" or normalized_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="Not Found")

    dist_dir = FRONTEND_DIST_DIR.resolve()
    candidate = (dist_dir / normalized_path).resolve()
    if candidate != dist_dir and dist_dir not in candidate.parents:
        raise HTTPException(status_code=404, detail="Not Found")
    if candidate.is_file():
        return FileResponse(candidate)

    if "text/html" in request.headers.get("accept", "").lower():
        index_path = dist_dir / "index.html"
        if index_path.is_file():
            return FileResponse(index_path)
    raise HTTPException(status_code=404, detail="Not Found")
