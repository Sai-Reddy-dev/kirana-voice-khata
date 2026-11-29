import logging
import sqlite3
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse


_LOGGER = logging.getLogger(__name__)


class KiranaError(RuntimeError):
    """Base domain exception for Kirana Voice Khata backend modules."""


class DatabaseConnectionError(KiranaError):
    """Raised when opening, configuring, or verifying a SQLite connection fails."""


class ArchivedCustomerError(ValueError, KiranaError):
    """Raised when attempting a new write against an archived customer."""


class SimilarCustomerConflict(ValueError, KiranaError):
    """Raised when a customer name matches an existing honorific variant without confirmation."""

    def __init__(self, similar_customers: list[dict[str, Any]]) -> None:
        super().__init__("Similar customer names already exist")
        self.similar_customers = similar_customers


class OrderConflictError(ValueError, KiranaError):
    """Raised when an order operation violates lifecycle or billing invariants."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class ExtractionConfigurationError(KiranaError):
    """Raised when Gemini extraction cannot run due to missing configuration."""


def is_sqlite_lock_error(error: sqlite3.OperationalError) -> bool:
    """Return True when a SQLite error indicates lock or busy contention."""
    message = str(error).lower()
    return "locked" in message or "busy" in message


def retryable_lock_exception(pending_id: int | None = None) -> HTTPException:
    """Build a standard HTTP 503 Retry-After exception for transient DB lock contention."""
    detail: dict[str, Any] = {
        "status": "retryable_error",
        "retryable": True,
    }
    if pending_id is not None:
        detail["pending_id"] = pending_id
    return HTTPException(
        status_code=503,
        detail=detail,
        headers={"Retry-After": "1"},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register global sanitized database exception handlers on the FastAPI app."""

    @app.exception_handler(DatabaseConnectionError)
    def database_connection_error_handler(
        _request: Request, _exc: DatabaseConnectionError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "status": "database_unavailable",
                "detail": "Database service is temporarily unavailable.",
                "retryable": True,
            },
            headers={"Retry-After": "1"},
        )

    @app.exception_handler(sqlite3.Error)
    def sqlite_error_handler(_request: Request, exc: sqlite3.Error) -> JSONResponse:
        if isinstance(exc, sqlite3.OperationalError) and is_sqlite_lock_error(exc):
            return JSONResponse(
                status_code=503,
                content={
                    "status": "retryable_error",
                    "detail": "Database is temporarily busy. Please retry.",
                    "retryable": True,
                },
                headers={"Retry-After": "1"},
            )
        _LOGGER.exception("Unhandled SQLite database error")
        return JSONResponse(
            status_code=500,
            content={
                "status": "database_error",
                "detail": "A database error occurred.",
            },
        )

    @app.exception_handler(Exception)
    def unhandled_exception_handler(_request: Request, _exc: Exception) -> JSONResponse:
        _LOGGER.exception("Unhandled internal application error")
        return JSONResponse(
            status_code=500,
            content={
                "status": "internal_error",
                "detail": "An unexpected internal error occurred.",
            },
        )
