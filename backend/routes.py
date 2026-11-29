import base64
import json
import logging
import sqlite3
import time
import unicodedata
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from threading import Lock
from typing import Any

from fastapi import APIRouter, Body, File, Form, Header, HTTPException, Path, Query, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from . import config, errors, intents, ledger, orders, pipeline, reminders, reports, stt, tts
from .models import (
    CreditEntryCreate,
    CustomerCreate,
    CustomerUpdate,
    OrderCreate,
    OrderRebillRequest,
    OrderUpdate,
    PaymentEntryCreate,
    PendingCorrection,
    PurchaseReminderCreate,
    PurchaseReminderUpdate,
)


router = APIRouter(prefix="/api")
_LOGGER = logging.getLogger(__name__)
VOICE_LOG_PATH = config.DEFAULT_VOICE_LOG_PATH
_MAX_AUDIO_BYTES = config.MAX_AUDIO_BYTES


class TextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    pending_id: int | None = Field(default=None, gt=0)

    @field_validator("text")
    @classmethod
    def require_nonblank_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("text must not be blank")
        return value


class CustomerIdRequest(BaseModel):
    customer_id: int = Field(gt=0)
    expected_transaction_id: int | None = Field(default=None, gt=0)
    reason: str | None = None


_IDEMPOTENCY_CACHE: OrderedDict[tuple[str, str, int, str, str], tuple[str, dict[str, Any]]] = OrderedDict()
_IDEMPOTENCY_CACHE_LOCK = Lock()
_IDEMPOTENCY_CACHE_LIMIT = 256


class VoidBillingRequest(BaseModel):
    reason: str | None = None


def _pending_response(
    result: dict[str, Any],
) -> dict[str, Any]:
    status_codes = {
        "not_found": 404,
        "expired": 410,
        "already_confirmed": 409,
        "already_cancelled": 409,
        "confirmation_in_progress": 409,
        "cancelled": 409,
        "customer_required": 409,
        "customer_archived": 409,
        "amount_required": 409,
        "pending_id_required": 409,
        "nothing_to_undo": 409,
        "correction_not_supported": 409,
        "invalid_customer_selection": 422,
        "invalid_correction": 422,
    }
    if result.get("status") == "retryable_error":
        raise HTTPException(
            status_code=503,
            detail=result,
            headers={"Retry-After": "1"},
        )
    status_code = status_codes.get(result.get("status"))
    if status_code is not None:
        raise HTTPException(status_code=status_code, detail=result)
    return result


@router.get("/intents")
def supported_intents(
    executable_only: bool = Query(default=False),
) -> dict[str, Any]:
    return {
        "intents": intents.list_supported_intents(executable_only=executable_only)
    }


@router.post("/extract")
def extract_structured_command(request: TextRequest) -> dict[str, Any]:
    try:
        extracted = pipeline.extractor.extract_command(request.text)
    except errors.ExtractionConfigurationError as error:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "extraction_not_configured",
                "error": "gemini_not_configured",
                "message": (
                    "Transaction extraction is not configured. "
                    "Set GEMINI_API_KEY to enable natural-language extraction."
                ),
            },
        ) from error
    except RuntimeError as error:
        raise HTTPException(
            status_code=502,
            detail="Structured command extraction service failed",
        ) from error
    return {
        "extraction": extracted.model_dump(mode="json"),
        "resolved_required_date": extracted.resolve_required_date(),
        "resolved_report_date": extracted.resolve_report_date(),
    }


@router.post("/text")
def submit_text(request: TextRequest) -> dict[str, Any]:
    decision = _spoken_decision(request.text)
    if decision is not None:
        if request.pending_id is None:
            return _pending_response(
                {
                    "status": "pending_id_required",
                    "message": (
                        "A pending transaction ID is required "
                        "for confirmation or cancellation."
                    ),
                }
            )
        try:
            result = (
                pipeline.confirm_pending(request.pending_id)
                if decision == "confirm"
                else pipeline.cancel_pending(request.pending_id)
            )
        except sqlite3.OperationalError as error:
            if errors.is_sqlite_lock_error(error):
                raise errors.retryable_lock_exception(request.pending_id) from error
            raise
        if result.get("status") == "cancelled":
            return result
        return _pending_response(result)

    if request.pending_id is not None:
        try:
            clarified = pipeline.clarify_pending(request.pending_id, request.text)
        except sqlite3.OperationalError as error:
            if errors.is_sqlite_lock_error(error):
                raise errors.retryable_lock_exception(request.pending_id) from error
            raise
        except errors.ExtractionConfigurationError as error:
            raise HTTPException(
                status_code=503,
                detail={
                    "status": "extraction_not_configured",
                    "error": "gemini_not_configured",
                    "message": (
                        "Transaction extraction is not configured. "
                        "Set GEMINI_API_KEY to enable natural-language extraction."
                    ),
                },
            ) from error
        except RuntimeError as error:
            raise HTTPException(
                status_code=502,
                detail="Transaction extraction service failed",
            ) from error
        if clarified.get("status") != "not_awaiting_clarification":
            if clarified.get("status") == "invalid_input":
                raise HTTPException(status_code=422, detail=clarified)
            if clarified.get("status") == "nothing_to_undo":
                return clarified
            return _pending_response(clarified)

    try:
        result = pipeline.handle_text(request.text)
    except errors.ExtractionConfigurationError as error:
        raise HTTPException(
            status_code=503,
            detail={
                "status": "extraction_not_configured",
                "error": "gemini_not_configured",
                "message": (
                    "Transaction extraction is not configured. "
                    "Set GEMINI_API_KEY to enable natural-language extraction."
                ),
            },
        ) from error
    except RuntimeError as error:
        raise HTTPException(
            status_code=502,
            detail="Transaction extraction service failed",
        ) from error
    if result.get("status") == "invalid_input":
        raise HTTPException(status_code=422, detail=result)
    if result.get("status") == "invalid_extraction":
        raise HTTPException(status_code=502, detail=result)
    return result


@router.post("/confirm/{pending_id}")
def confirm(
    pending_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        result = pipeline.confirm_pending(pending_id)
    except sqlite3.OperationalError as error:
        if errors.is_sqlite_lock_error(error):
            raise errors.retryable_lock_exception(pending_id) from error
        raise

    if result.get("status") != "confirmed" and result.get("status") != "voided":
        return _pending_response(result)

    return result


@router.post("/pending/{pending_id}/customer")
def choose_pending_customer(
    request: CustomerIdRequest,
    pending_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        result = pipeline.select_pending_customer(pending_id, request.customer_id)
    except sqlite3.OperationalError as error:
        if errors.is_sqlite_lock_error(error):
            raise errors.retryable_lock_exception(pending_id) from error
        raise
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return _pending_response(result)


@router.patch("/pending/{pending_id}")
def edit_pending_entry(
    request: PendingCorrection,
    pending_id: int = Path(gt=0),
) -> dict[str, Any]:
    if not request.model_fields_set:
        raise HTTPException(
            status_code=422,
            detail={
                "status": "invalid_correction",
                "pending_id": pending_id,
                "question": "Provide at least one field to correct.",
            },
        )
    try:
        result = pipeline.correct_pending(
            pending_id,
            customer_id=request.customer_id,
            transaction_type=request.transaction_type,
            amount=request.amount,
            description=request.description,
            fields_set=set(request.model_fields_set),
        )
    except sqlite3.OperationalError as error:
        if errors.is_sqlite_lock_error(error):
            raise errors.retryable_lock_exception(pending_id) from error
        raise
    except ValueError as error:
        message = str(error)
        status_code = 404 if message.startswith("Unknown customer ID") else 422
        raise HTTPException(status_code=status_code, detail=message) from error
    return _pending_response(result)


@router.post("/cancel/{pending_id}")
def cancel(
    pending_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        result = pipeline.cancel_pending(pending_id)
    except sqlite3.OperationalError as error:
        if errors.is_sqlite_lock_error(error):
            raise errors.retryable_lock_exception(pending_id) from error
        raise
    if result.get("status") == "cancelled":
        return result
    return _pending_response(result)


@router.post("/undo")
def undo(request: CustomerIdRequest) -> dict[str, Any]:
    try:
        transaction_id = ledger.void_last(
            request.customer_id,
            void_reason=request.reason,
            expected_transaction_id=request.expected_transaction_id,
        )
    except ValueError as error:
        message = str(error)
        if message.startswith("Unknown customer ID:"):
            raise HTTPException(status_code=404, detail=message) from error
        raise HTTPException(status_code=409, detail=message) from error
    return {
        "status": "voided",
        "transaction_id": transaction_id,
        "balance": ledger.get_balance(request.customer_id),
        "transaction": ledger.get_transaction(transaction_id),
    }


@router.get("/customers")
def customers(
    include_archived: bool = Query(default=False),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    return {
        "customers": ledger.list_customers(
            include_archived=include_archived,
            search=q,
        )
    }


@router.get("/customers/check-duplicate")
def check_customer_duplicate(
    name: str = Query(min_length=1),
    exclude_id: int | None = Query(default=None, gt=0),
) -> dict[str, Any]:
    try:
        return ledger.check_customer_duplicate(name, exclude_customer_id=exclude_id)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/customers/{customer_id}")
def get_customer_detail(customer_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        return {"customer": ledger.get_customer(customer_id)}
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/customers", status_code=201)
def create_customer(request: CustomerCreate) -> dict[str, Any]:
    try:
        return ledger.create_customer_with_review(
            request.name,
            phone=request.phone,
            notes=request.notes,
            confirm_similar=request.confirm_similar,
        )
    except ledger.SimilarCustomerConflict as error:
        raise HTTPException(
            status_code=409,
            detail={
                "status": "similar_customers_found",
                "message": str(error),
                "similar_customers": error.similar_customers,
            },
        ) from error
    except ValueError as error:
        message = str(error)
        if "already exists" in message:
            raise HTTPException(
                status_code=409,
                detail={"status": "customer_exists", "message": message},
            ) from error
        raise HTTPException(status_code=422, detail=message) from error


@router.patch("/customers/{customer_id}")
def edit_customer(
    request: CustomerUpdate,
    customer_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        customer = ledger.update_customer(customer_id, request)
    except ledger.SimilarCustomerConflict as error:
        raise HTTPException(
            status_code=409,
            detail={
                "status": "similar_customers_found",
                "message": str(error),
                "similar_customers": error.similar_customers,
            },
        ) from error
    except ValueError as error:
        message = str(error)
        if message.startswith("Unknown customer ID:"):
            raise HTTPException(status_code=404, detail=message) from error
        if "already exists" in message:
            raise HTTPException(
                status_code=409,
                detail={"status": "customer_exists", "message": message},
            ) from error
        raise HTTPException(status_code=422, detail=message) from error
    return {"customer": customer}


@router.get("/customers/{customer_id}/ledger")
def customer_ledger(customer_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        customer = ledger.get_customer(customer_id)
        transactions = ledger.get_customer_ledger(customer_id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return {
        "customer_id": customer_id,
        "customer_name": customer["name"],
        "is_active": customer["is_active"],
        "transactions": transactions,
        "balance": customer["balance"],
    }


def _record_customer_ledger_entry(
    customer_id: int,
    request: CreditEntryCreate | PaymentEntryCreate,
    transaction_type: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    cleaned_key = (
        idempotency_key.strip()
        if isinstance(idempotency_key, str) and idempotency_key.strip()
        else None
    )
    payload_fingerprint = json.dumps(
        {
            "amount": str(request.amount),
            "description": request.description,
            "transaction_date": request.transaction_date,
        },
        sort_keys=True,
    )
    db_scope = str(ledger.get_connection.__globals__.get("_resolved_database_path", lambda: "")())
    cache_key = (db_scope, transaction_type, customer_id, cleaned_key or "")
    if cleaned_key is not None:
        with _IDEMPOTENCY_CACHE_LOCK:
            cached = _IDEMPOTENCY_CACHE.get(cache_key)  # type: ignore[arg-type]
            if cached is not None:
                cached_fingerprint, cached_response = cached
                if cached_fingerprint != payload_fingerprint:
                    raise HTTPException(
                        status_code=409,
                        detail={
                            "status": "idempotency_conflict",
                            "message": "Idempotency-Key reused with different transaction details.",
                        },
                    )
                _IDEMPOTENCY_CACHE.move_to_end(cache_key)  # type: ignore[arg-type]
                return cached_response

    recorder = ledger.add_credit if transaction_type == "credit" else ledger.add_payment
    try:
        transaction_id = recorder(
            customer_id,
            request.amount,
            description=request.description,
            transaction_date=request.transaction_date,
        )
    except ledger.ArchivedCustomerError as error:
        raise HTTPException(
            status_code=409,
            detail={"status": "customer_archived", "message": str(error)},
        ) from error
    except ValueError as error:
        message = str(error)
        if message.startswith("Unknown customer ID:"):
            raise HTTPException(status_code=404, detail=message) from error
        raise HTTPException(status_code=422, detail=message) from error

    response_payload = {
        "status": "created",
        "transaction_id": transaction_id,
        "transaction": ledger.get_transaction(transaction_id),
        "balance": ledger.get_balance(customer_id),
    }
    if cleaned_key is not None:
        with _IDEMPOTENCY_CACHE_LOCK:
            _IDEMPOTENCY_CACHE[cache_key] = (payload_fingerprint, response_payload)  # type: ignore[index]
            _IDEMPOTENCY_CACHE.move_to_end(cache_key)  # type: ignore[arg-type]
            while len(_IDEMPOTENCY_CACHE) > _IDEMPOTENCY_CACHE_LIMIT:
                _IDEMPOTENCY_CACHE.popitem(last=False)
    return response_payload


@router.get("/customers/{customer_id}/balance")
def customer_balance(customer_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        customer = ledger.get_customer(customer_id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return {
        "customer_id": customer_id,
        "customer_name": customer["name"],
        "balance": customer["balance"],
    }


@router.post("/customers/{customer_id}/credit", status_code=201)
def create_credit_entry(
    request: CreditEntryCreate,
    customer_id: int = Path(gt=0),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    return _record_customer_ledger_entry(
        customer_id, request, "credit", idempotency_key=idempotency_key
    )


@router.post("/customers/{customer_id}/payment", status_code=201)
def create_payment_entry(
    request: PaymentEntryCreate,
    customer_id: int = Path(gt=0),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> dict[str, Any]:
    return _record_customer_ledger_entry(
        customer_id, request, "payment", idempotency_key=idempotency_key
    )


@router.get("/summary/today")
def today_summary() -> dict[str, int | float]:
    return ledger.daily_summary()


@router.get("/dashboard")
def dashboard_summary(
    preset: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return reports.get_dashboard_summary(
            preset=preset,
            start_date=start_date,
            end_date=end_date,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/reports/financial")
def financial_report(
    preset: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
    customer_id: int | None = Query(default=None, gt=0),
    transaction_type: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return reports.get_financial_report(
            preset=preset,
            start_date=start_date,
            end_date=end_date,
            customer_id=customer_id,
            transaction_type=transaction_type,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/reports/operations")
def operations_report(
    preset: str | None = Query(default=None),
    start_date: str | None = Query(default=None),
    end_date: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return reports.get_operations_report(
            preset=preset,
            start_date=start_date,
            end_date=end_date,
        )
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _handle_order_error(error: Exception) -> None:
    if isinstance(error, ledger.ArchivedCustomerError):
        raise HTTPException(
            status_code=409,
            detail={"code": "customer_archived", "message": str(error)},
        ) from error
    if isinstance(error, orders.OrderConflictError):
        raise HTTPException(
            status_code=409,
            detail={"code": error.code, "message": str(error)},
        ) from error
    message = str(error)
    if message.startswith("Unknown customer ID:") or message.startswith("Unknown order ID:"):
        raise HTTPException(status_code=404, detail=message) from error
    raise HTTPException(status_code=422, detail=message) from error


@router.post("/orders", status_code=201)
def create_order_endpoint(request: OrderCreate) -> dict[str, Any]:
    try:
        return {"order": orders.create_order(request)}
    except (ValueError, orders.OrderConflictError, ledger.ArchivedCustomerError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.get("/orders")
def list_orders_endpoint(
    customer_id: int | None = Query(default=None, gt=0),
    status: str | None = Query(default=None),
    required_date: str | None = Query(default=None),
    scope: str | None = Query(default=None),
    q: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return {
            "orders": orders.list_orders(
                customer_id=customer_id,
                status=status,
                required_date=required_date,
                scope=scope,
                q=q,
            )
        }
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/orders/{order_id}")
def get_order_endpoint(order_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        return {"order": orders.get_order(order_id)}
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.patch("/orders/{order_id}")
def update_order_endpoint(
    request: OrderUpdate,
    order_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        return {"order": orders.update_order(order_id, request)}
    except (ValueError, orders.OrderConflictError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.post("/orders/{order_id}/cancel")
def cancel_order_endpoint(order_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        return {"order": orders.cancel_order(order_id)}
    except (ValueError, orders.OrderConflictError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.delete("/orders/{order_id}")
def delete_order_endpoint(order_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        return orders.delete_order(order_id)
    except (ValueError, orders.OrderConflictError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.post("/orders/{order_id}/bill")
def bill_order_endpoint(order_id: int = Path(gt=0)) -> dict[str, Any]:
    try:
        return orders.bill_order(order_id)
    except (ValueError, orders.OrderConflictError, ledger.ArchivedCustomerError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.post("/orders/{order_id}/void-billing")
def void_order_billing_endpoint(
    order_id: int = Path(gt=0),
    request: VoidBillingRequest | None = Body(default=None),
) -> dict[str, Any]:
    try:
        reason = request.reason if request is not None else None
        return {"order": orders.void_order_billing(order_id, reason=reason)}
    except (ValueError, orders.OrderConflictError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.post("/orders/{order_id}/rebill")
def rebill_order_endpoint(
    request: OrderRebillRequest,
    order_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        return orders.rebill_order(order_id, request.reason)
    except (ValueError, orders.OrderConflictError, ledger.ArchivedCustomerError) as error:
        _handle_order_error(error)
        raise  # pragma: no cover


@router.post("/reminders", status_code=201)
def create_reminder_endpoint(request: PurchaseReminderCreate) -> dict[str, Any]:
    try:
        return {"reminder": reminders.create_reminder(request)}
    except reminders.DuplicateReminderError as error:
        raise HTTPException(
            status_code=409,
            detail={
                "status": "duplicate_purchase_item",
                "item_name": error.item_name,
                "duplicates": error.duplicates,
                "message": (
                    f"{error.item_name} ఇప్పటికే కొనుగోలు జాబితాలో ఉంది. "
                    "ఉన్నదాన్ని అప్‌డేట్ చేయాలా లేదా కొత్తగా చేర్చాలా?"
                ),
                "message_en": (
                    f"{error.item_name} is already on the pending purchase list. "
                    "Update the existing item or add another entry?"
                ),
            },
        ) from error


@router.get("/reminders/check-duplicate")
def check_duplicate_reminder_endpoint(
    item_name: str = Query(min_length=1),
) -> dict[str, Any]:
    duplicates = reminders.find_duplicate_pending_reminders(item_name)
    return {
        "item_name": item_name.strip(),
        "has_duplicate": bool(duplicates),
        "duplicates": duplicates,
    }


@router.get("/reminders")
def list_reminders_endpoint(
    status: str | None = Query(default=None),
    reminder_date: str | None = Query(default=None),
) -> dict[str, Any]:
    try:
        return {
            "reminders": reminders.list_reminders(
                status=status,
                reminder_date=reminder_date,
            )
        }
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.patch("/reminders/{reminder_id}")
def update_reminder_endpoint(
    request: PurchaseReminderUpdate,
    reminder_id: int = Path(gt=0),
) -> dict[str, Any]:
    try:
        return {"reminder": reminders.update_reminder(reminder_id, request)}
    except ValueError as error:
        message = str(error)
        if message.startswith("Unknown reminder ID:"):
            raise HTTPException(status_code=404, detail=message) from error
        raise HTTPException(status_code=422, detail=message) from error


def _spoken_decision(transcript: str) -> str | None:
    normalized = "".join(
        character
        for character in transcript.casefold()
        if character.isalnum()
        or character.isspace()
        or unicodedata.category(character).startswith("M")
    )
    normalized = " ".join(normalized.split())
    if normalized in {"avunu", "అవును"}:
        return "confirm"
    if normalized in {"vaddu", "వద్దు"}:
        return "cancel"
    return None


def _voice_reply(result: dict[str, Any], language: str) -> str | None:
    status = result.get("status")
    if status == "balance":
        customer_name = ((result.get("customer") or {}).get("customer_name") or "").strip()
        bal = result.get("balance")
        if bal is not None:
            if bal > 0:
                return (
                    f"{customer_name} ప్రస్తుత బాకీ {bal} రూపాయలు."
                    if language == "te-IN"
                    else f"{customer_name} current balance is {bal} rupees."
                )
            if bal == 0:
                return (
                    f"{customer_name} ఖాతాలో బాకీ లేదు."
                    if language == "te-IN"
                    else f"{customer_name} has no dues."
                )
            adv = abs(bal)
            return (
                f"{customer_name} ఖాతాలో {adv} రూపాయలు అడ్వాన్స్ ఉంది."
                if language == "te-IN"
                else f"{customer_name} has {adv} rupees advance."
            )

    if status == "daily_summary":
        summary = result.get("summary") or {}
        credits = summary.get("total_credits", 0)
        payments = summary.get("total_payments", 0)
        return (
            f"ఈరోజు అప్పు {credits} రూపాయలు, చెల్లింపులు {payments} రూపాయలు."
            if language == "te-IN"
            else f"Today's total credit is {credits} rupees and payments are {payments} rupees."
        )

    replies = {
        "te-IN": {
            "confirmation_required": "ఈ లావాదేవీని నిర్ధారించడానికి అవును లేదా వద్దు చెప్పండి.",
            "confirmed": "లావాదేవీ సేవ్ చేయబడింది.",
            "order_created": "కస్టమర్ ఆర్డర్ నమోదైంది.",
            "order_updated": "ఆర్డర్ వివరాలు అప్‌డేట్ చేయబడ్డాయి.",
            "orders_list": "కస్టమర్ ఆర్డర్ల వివరాలు చూపించబడ్డాయి.",
            "purchase_items_added": "కొనుగోలు జాబితాలో చేర్చబడింది.",
            "purchase_item_updated": "కొనుగోలు జాబితా అప్‌డేట్ చేయబడింది.",
            "purchase_duplicate_confirmation": "ఈ వస్తువు ఇప్పటికే కొనుగోలు జాబితాలో ఉంది. అప్‌డేట్ చేయాలా లేదా కొత్తగా చేర్చాలా?",
            "voided": "చివరి లావాదేవీ రద్దు చేయబడింది.",
            "nothing_to_undo": "రద్దు చేయడానికి లావాదేవీలు ఏవీ లేవు.",
            "cancelled": "లావాదేవీ రద్దు చేయబడింది.",
            "pending_id_required": "అవును లేదా వద్దు చెప్పే ముందు పెండింగ్ లావాదేవీని ఎంచుకోండి.",
            "customer_archived": "ఈ కస్టమర్ ఆర్కైవ్ చేయబడ్డారు. దయచేసి ముందుగా యాక్టివేట్ చేయండి.",
            "expired": "ఈ పెండింగ్ లావాదేవీ గడువు ముగిసింది.",
            "already_confirmed": "ఈ లావాదేవీ ఇప్పటికే నిర్ధారించబడింది.",
            "already_cancelled": "ఈ లావాదేవీ ఇప్పటికే రద్దు చేయబడింది.",
            "unclear": "దయచేసి మళ్లీ చెప్పండి.",
            "default": "దయచేసి మరింత వివరించండి.",
        },
        "en-IN": {
            "confirmation_required": "Please say yes or no to confirm this transaction.",
            "confirmed": "The transaction has been saved.",
            "order_created": "Customer order recorded.",
            "order_updated": "Customer order updated.",
            "orders_list": "Customer orders loaded.",
            "purchase_items_added": "Added to the purchase list.",
            "purchase_item_updated": "Purchase item updated.",
            "purchase_duplicate_confirmation": "This item is already in the purchase list. Update existing or add another entry?",
            "voided": "The last transaction has been undone.",
            "nothing_to_undo": "There are no active transactions to undo.",
            "cancelled": "The transaction has been cancelled.",
            "pending_id_required": "Select a pending transaction before saying yes or no.",
            "customer_archived": "This customer is archived. Please reactivate the customer first.",
            "expired": "This pending transaction has expired.",
            "already_confirmed": "This transaction has already been confirmed.",
            "already_cancelled": "This transaction has already been cancelled.",
            "unclear": "Please say that again.",
            "default": "Please provide a little more detail.",
        },
    }
    localized = replies[language]
    if (
        result.get("status") == "confirmation_required"
        and result.get("intent") == "undo_last"
    ):
        return (
            "చివరి లావాదేవీని రద్దు చేయడానికి అవును లేదా వద్దు చెప్పండి."
            if language == "te-IN"
            else "Please say yes or no to undo this transaction."
        )
    if result.get("status") == "customer_creation_confirmation":
        question_key = "question" if language == "te-IN" else "question_en"
        question = result.get(question_key) or localized["default"]
        return str(question)
    if result.get("status") == "clarification_required":
        question = result.get("question")
        if question == "What amount should I record?":
            return (
                "ఎంత మొత్తం నమోదు చేయాలి?"
                if language == "te-IN"
                else "What amount should I record?"
            )
        if question == "Which customer is this transaction for?":
            return (
                "ఈ లావాదేవీ ఏ కస్టమర్ కోసం?"
                if language == "te-IN"
                else "Which customer is this transaction for?"
            )
        if question == "Which customer's last transaction would you like to undo?":
            return (
                "ఏ కస్టమర్ చివరి లావాదేవీని రద్దు చేయాలి?"
                if language == "te-IN"
                else "Which customer's last transaction would you like to undo?"
            )
        if question == "Which customer did you mean?":
            return (
                "మీరు ఏ కస్టమర్ గురించి చెప్పారు?"
                if language == "te-IN"
                else "Which customer did you mean?"
            )
    return localized.get(result.get("status"), localized["default"])


def _voice_http_status(result: dict[str, Any], default: int = 200) -> int:
    return {
        "not_found": 404,
        "expired": 410,
        "already_confirmed": 409,
        "already_cancelled": 409,
        "confirmation_in_progress": 409,
        "customer_required": 409,
        "customer_archived": 409,
        "amount_required": 409,
        "pending_id_required": 409,
        "nothing_to_undo": 409 if result.get("pending_id") is not None else 200,
        "invalid_pending_id": 422,
        "extraction_not_configured": 503,
        "retryable_error": 503,
    }.get(result.get("status"), default)


def _write_voice_log(
    *,
    request_id: str,
    timings_ms: dict[str, float | None],
    outcome: str,
    error_code: str | None = None,
) -> None:
    record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "request_id": request_id,
        "timings_ms": timings_ms,
        "processing_duration_ms": timings_ms["total"],
        "outcome": outcome,
    }
    if error_code:
        record["error_code"] = error_code
    VOICE_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with VOICE_LOG_PATH.open("a", encoding="utf-8") as log_file:
        log_file.write(json.dumps(record, ensure_ascii=False) + "\n")


@router.post("/voice")
def submit_voice(
    audio_file: UploadFile | None = File(None),
    pending_id: str | None = Form(None),
    language: str = Form("te-IN"),
) -> JSONResponse:
    request_id = uuid.uuid4().hex
    request_started = time.perf_counter()
    timings_ms: dict[str, float | None] = {
        "stt": None,
        "extraction": None,
        "pipeline": None,
        "tts": None,
        "total": None,
    }
    transcript = ""
    result: dict[str, Any]
    response_status = 200
    outcome = "invalid_request"
    raw_audio = b""
    language = {"te": "te-IN", "en": "en-IN"}.get(language, language)

    if audio_file is None:
        result = {
            "status": "invalid_audio",
            "message": "An audio file is required.",
        }
        response_status = 400
    elif language not in {"te-IN", "en-IN"}:
        result = {
            "status": "invalid_language",
            "message": "Language must be te-IN or en-IN.",
        }
        response_status = 422
        outcome = "invalid_language"
    elif pending_id is not None and (
        not pending_id.isdecimal()
        or len(pending_id) > 19
        or int(pending_id) <= 0
    ):
        result = {
            "status": "invalid_pending_id",
            "message": "pending_id must be a positive integer.",
        }
        response_status = 422
        outcome = "invalid_pending_id"
    else:
        raw_audio = audio_file.file.read(_MAX_AUDIO_BYTES + 1)
        if len(raw_audio) > _MAX_AUDIO_BYTES:
            result = {
                "status": "invalid_audio",
                "message": "Audio file exceeds the 15 MB limit.",
            }
            response_status = 413
            outcome = "invalid_audio"
        else:
            stt_started = time.perf_counter()
            try:
                transcript = stt.transcribe(
                    raw_audio,
                    audio_file.content_type or "",
                )
            except stt.STTInvalidAudioError:
                timings_ms["stt"] = round(
                    (time.perf_counter() - stt_started) * 1000,
                    2,
                )
                result = {
                    "status": "transcription_failed",
                    "error": "invalid_audio",
                    "message": "The audio format or content could not be processed.",
                }
                response_status = 400
                outcome = "invalid_audio"
            except stt.STTTimeoutError:
                timings_ms["stt"] = round(
                    (time.perf_counter() - stt_started) * 1000,
                    2,
                )
                result = {
                    "status": "transcription_failed",
                    "error": "stt_timeout",
                    "message": "Speech recognition timed out. Please try again.",
                }
                response_status = 504
                outcome = "stt_timeout"
            except stt.STTConfigurationError:
                timings_ms["stt"] = round(
                    (time.perf_counter() - stt_started) * 1000,
                    2,
                )
                result = {
                    "status": "transcription_failed",
                    "error": "stt_not_configured",
                    "message": "Speech recognition is not configured.",
                }
                response_status = 503
                outcome = "stt_not_configured"
            except stt.STTProviderError:
                timings_ms["stt"] = round(
                    (time.perf_counter() - stt_started) * 1000,
                    2,
                )
                result = {
                    "status": "transcription_failed",
                    "error": "stt_unavailable",
                    "message": "Speech recognition is temporarily unavailable.",
                }
                response_status = 502
                outcome = "stt_unavailable"
            except stt.STTError:
                timings_ms["stt"] = round(
                    (time.perf_counter() - stt_started) * 1000,
                    2,
                )
                result = {
                    "status": "transcription_failed",
                    "error": "stt_unavailable",
                    "message": "Speech recognition is temporarily unavailable.",
                }
                response_status = 502
                outcome = "stt_unavailable"
            else:
                timings_ms["stt"] = round(
                    (time.perf_counter() - stt_started) * 1000,
                    2,
                )
                if not transcript:
                    result = {
                        "status": "unclear",
                        "message": "No speech was recognized. Please try again.",
                    }
                    outcome = "unclear"
                else:
                    decision = _spoken_decision(transcript)
                    pipeline_started = time.perf_counter()
                    try:
                        if decision is not None:
                            if pending_id is None:
                                result = {
                                    "status": "pending_id_required",
                                    "message": (
                                        "A pending transaction ID is required "
                                        "for spoken confirmation or cancellation."
                                    ),
                                }
                            elif decision == "confirm":
                                result = pipeline.confirm_pending(int(pending_id))
                            else:
                                result = pipeline.cancel_pending(int(pending_id))
                        elif pending_id is not None:
                            clarified = pipeline.clarify_pending(
                                int(pending_id),
                                transcript,
                                request_id=request_id,
                            )
                            if clarified.get("status") == "cancelled":
                                result = {
                                    **clarified,
                                    "status": "already_cancelled",
                                }
                            elif clarified.get("status") != "not_awaiting_clarification":
                                result = clarified
                            else:
                                result = pipeline.handle_text(
                                    transcript,
                                    request_id=request_id,
                                )
                        else:
                            result = pipeline.handle_text(
                                transcript,
                                request_id=request_id,
                            )
                    except sqlite3.OperationalError as error:
                        message = str(error).lower()
                        if "locked" in message or "busy" in message:
                            result = {
                                "status": "retryable_error",
                                "pending_id": (
                                    int(pending_id) if pending_id is not None else None
                                ),
                                "retryable": True,
                            }
                        else:
                            result = {
                                "status": "pipeline_failed",
                                "message": "Transaction processing is temporarily unavailable.",
                            }
                            response_status = 500
                    except ValueError:
                        result = {
                            "status": "pipeline_failed",
                            "message": "Transaction processing could not be completed.",
                        }
                        response_status = 500
                    except errors.ExtractionConfigurationError:
                        result = {
                            "status": "extraction_not_configured",
                            "error": "gemini_not_configured",
                            "message": (
                                "Transaction extraction is not configured. "
                                "Set GEMINI_API_KEY to enable natural-language extraction."
                            ),
                        }
                        response_status = 503
                    except RuntimeError:
                        result = {
                            "status": "pipeline_failed",
                            "message": "Transaction processing is temporarily unavailable.",
                        }
                        response_status = 502
                    finally:
                        timings_ms["extraction"] = pipeline.consume_last_extraction_ms()
                        timings_ms["pipeline"] = round(
                            (time.perf_counter() - pipeline_started) * 1000,
                            2,
                        )
                    outcome = str(result.get("status", "completed"))
                    response_status = _voice_http_status(result, response_status)

    reply_text = _voice_reply(result, language)
    audio_data: dict[str, str] | None = None
    if reply_text is not None and outcome not in {
        "invalid_request",
        "invalid_audio",
        "invalid_language",
        "stt_timeout",
        "stt_not_configured",
        "stt_unavailable",
        "extraction_not_configured",
    }:
        tts_started = time.perf_counter()
        try:
            generated_audio = tts.speak(reply_text, language)
            audio_data = {
                "content_type": "audio/wav",
                "data": base64.b64encode(generated_audio).decode("ascii"),
            }
        except tts.TTSError:
            result["audio_error"] = "tts_unavailable"
            outcome = "tts_unavailable"
        finally:
            timings_ms["tts"] = round(
                (time.perf_counter() - tts_started) * 1000,
                2,
            )

    timings_ms["total"] = round(
        (time.perf_counter() - request_started) * 1000,
        2,
    )
    response_body = {
        "transcript": transcript,
        "result": result,
        "spoken_reply": reply_text,
        "audio": audio_data,
        "timings_ms": timings_ms,
    }

    try:
        error_code = result.get("error") or result.get("audio_error")
        _write_voice_log(
            request_id=request_id,
            timings_ms=timings_ms,
            outcome=outcome,
            error_code=str(error_code) if error_code else None,
        )
    except OSError:
        _LOGGER.exception("Unable to write the local voice request log")
        response_body["logging_error"] = "voice_log_unavailable"
        return JSONResponse(status_code=500, content=response_body)

    return JSONResponse(status_code=response_status, content=response_body)
