import json
import re
import sqlite3
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import time
from typing import Any, Callable, Literal

from pydantic import ValidationError

from . import config, errors, extractor, ledger, orders, reminders
from .database import get_connection
from .intents import VoiceIntent, normalize_intent
from .models import (
    CommandExtraction,
    CustomerResolution,
    OrderItemInput,
    OrderUpdate,
    TransactionExtraction,
)
from .money import paise_to_rupees, parse_utc_timestamp, rupees_to_paise, utc_now_iso
from .numbers import extract_telugu_amount_from_command, parse_telugu_number
from .resolver import resolve_customer, resolve_customer_on_connection


_PENDING_ENTRY_TTL = config.PENDING_ENTRY_TTL
_LAST_EXTRACTION_MS: ContextVar[float | None] = ContextVar(
    "last_extraction_ms", default=None
)


def consume_last_extraction_ms() -> float | None:
    value = _LAST_EXTRACTION_MS.get()
    _LAST_EXTRACTION_MS.set(None)
    return value


def _serialize_extraction(extraction: TransactionExtraction) -> dict[str, Any]:
    return extraction.model_dump(mode="json")


def _validate_pending_id(pending_id: int) -> None:
    if type(pending_id) is not int or pending_id <= 0:
        raise ValueError("pending_id must be a positive integer")


def _expiration(created_at: str) -> datetime:
    return parse_utc_timestamp(created_at) + _PENDING_ENTRY_TTL


def _rupees_from_paise(value: int | None) -> int | float | None:
    if value is None:
        return None
    return paise_to_rupees(int(value))


def _unavailable_result(
    pending_id: int,
    status: str,
    created_at: str,
) -> dict[str, Any]:
    mapped_status = {
        "confirmed": "already_confirmed",
        "processing": "confirmation_in_progress",
    }.get(status, status)
    return {
        "status": mapped_status,
        "pending_id": pending_id,
        "expires_at": _expiration(created_at).isoformat(),
    }


def _pending_row(
    connection: sqlite3.Connection,
    pending_id: int,
) -> tuple[Any, ...] | None:
    connection.execute(
        """
        UPDATE pending_entries
        SET status = 'expired',
            updated_at = ?
        WHERE id = ?
          AND status = 'pending'
          AND cancelled_at IS NULL
          AND (
              datetime(created_at) <= datetime('now', '-5 minutes')
              OR datetime(expires_at) <= datetime('now')
          )
        """,
        (utc_now_iso(), pending_id),
    )
    return connection.execute(
        """
        SELECT id, customer_id, transaction_type, amount_paise, description,
               created_at, status, extraction_json,
               candidate_customer_ids_json, cancelled_at,
               interaction_state, resumed_pending_id,
               intent, expires_at, updated_at, resolved_transaction_id
        FROM pending_entries
        WHERE id = ?
        """,
        (pending_id,),
    ).fetchone()


def _entry_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    if row[7] is None:
        raise ValueError(f"Pending entry {row[0]} has no recoverable extraction")
    extraction = TransactionExtraction.model_validate_json(row[7])
    candidate_customer_ids = json.loads(row[8])
    return {
        "status": "pending",
        "pending_id": int(row[0]),
        "customer_id": row[1],
        "transaction_type": row[2],
        "amount": _rupees_from_paise(row[3]),
        "description": row[4],
        "extraction": _serialize_extraction(extraction),
        "candidate_customer_ids": candidate_customer_ids,
        "expires_at": _expiration(row[5]).isoformat(),
        "interaction_state": row[10],
        "resumed_pending_id": row[11],
    }


def _insert_pending_entry(
    connection: sqlite3.Connection,
    extraction: TransactionExtraction,
    customer_id: int | None,
    candidate_customer_ids: list[int],
    created_at: str,
    interaction_state: str = "transaction_confirmation",
    *,
    transaction_type_override: str | None = None,
    amount_override: int | float | None = None,
    description_override: str | None = None,
    expires_at: str | None = None,
) -> int:
    if extraction.intent == "undo_last":
        transaction_type = transaction_type_override
        amount = amount_override
        description = description_override
    else:
        transaction_type = {
            "add_credit": "credit",
            "add_payment": "payment",
        }.get(extraction.intent)
        if transaction_type is None:
            raise ValueError("pending entries require a transaction intent")
        amount = None if extraction.amount_ambiguous else extraction.amount
        description = extraction.description

    amount_paise = (
        rupees_to_paise(str(amount), allow_zero=False)
        if amount is not None
        else None
    )
    resolved_expires_at = expires_at or _expiration(created_at).strftime("%Y-%m-%dT%H:%M:%SZ")
    cursor = connection.execute(
        """
        INSERT INTO pending_entries (
            customer_id, intent, transaction_type, amount_paise, description,
            created_at, expires_at, updated_at, extraction_json,
            candidate_customer_ids_json, interaction_state
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            customer_id,
            extraction.intent,
            transaction_type,
            amount_paise,
            description,
            created_at,
            resolved_expires_at,
            created_at,
            json.dumps(_serialize_extraction(extraction), ensure_ascii=False),
            json.dumps(candidate_customer_ids),
            interaction_state,
        ),
    )
    return int(cursor.lastrowid)


def _create_pending_entry(
    extraction: TransactionExtraction,
    customer_id: int | None,
    candidate_customer_ids: list[int] | None = None,
    interaction_state: str = "transaction_confirmation",
    *,
    transaction_type_override: str | None = None,
    amount_override: int | float | None = None,
    description_override: str | None = None,
) -> tuple[int, str]:
    created_at = datetime.now(timezone.utc).replace(microsecond=0)
    expires_at = created_at + _PENDING_ENTRY_TTL
    created_iso = created_at.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_iso = expires_at.isoformat()
    candidates = candidate_customer_ids or (
        [customer_id] if customer_id is not None else []
    )

    with closing(get_connection()) as connection, connection:
        connection.execute(
            """
            UPDATE pending_entries
            SET status = 'expired',
                updated_at = ?
            WHERE status = 'pending'
              AND cancelled_at IS NULL
              AND (
                  datetime(created_at) <= datetime('now', '-5 minutes')
                  OR datetime(expires_at) <= datetime('now')
              )
            """,
            (utc_now_iso(),),
        )
        pending_id = _insert_pending_entry(
            connection,
            extraction,
            customer_id,
            candidates,
            created_iso,
            interaction_state,
            transaction_type_override=transaction_type_override,
            amount_override=amount_override,
            description_override=description_override,
            expires_at=expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    return pending_id, expires_iso


def _transaction_details(
    extraction: TransactionExtraction,
    *,
    transaction_type: str | None = None,
    amount: int | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    resolved_type = transaction_type or (
        "credit"
        if extraction.intent == "add_credit"
        else ("payment" if extraction.intent == "add_payment" else None)
    )
    return {
        "transaction_type": resolved_type,
        "amount": amount if amount is not None else extraction.amount,
        "description": description if description is not None else extraction.description,
        "items": [item.model_dump(mode="json") for item in extraction.items],
        "confidence": extraction.confidence,
        "amount_ambiguous": extraction.amount_ambiguous,
        "customer_name": extraction.customer_name,
    }


def _resolve(customer_name: str) -> CustomerResolution:
    return CustomerResolution.model_validate(resolve_customer(customer_name))


def _customer_not_found(
    extraction: TransactionExtraction,
    pending_id: int | None = None,
    expires_at: str | None = None,
    *,
    invite_to_add: bool = True,
) -> dict[str, Any]:
    customer_name = extraction.customer_name or ""
    question = f"I couldn't find {customer_name}."
    if invite_to_add:
        question = (
            f"{customer_name} అనే కస్టమర్ లేరు. "
            "కొత్త కస్టమర్‌గా సృష్టించాలా?"
        )
    result: dict[str, Any] = {
        "status": (
            "customer_creation_confirmation" if invite_to_add else "customer_not_found"
        ),
        "intent": extraction.intent,
        "customer_name": customer_name,
        "question": question,
    }
    if invite_to_add:
        result["question_en"] = (
            f"Customer {customer_name} does not exist. "
            "Would you like to create this customer?"
        )
    if pending_id is not None:
        result["pending_id"] = pending_id
        result["expires_at"] = expires_at
        result["transaction"] = _transaction_details(extraction)
        result["interaction_state"] = "customer_creation_confirmation"
    return result


def _transaction_confirmation_result(
    connection: sqlite3.Connection,
    pending_row: tuple[Any, ...],
) -> dict[str, Any]:
    extraction = TransactionExtraction.model_validate_json(pending_row[7])
    customer_row = connection.execute(
        "SELECT id, name FROM customers WHERE id = ?",
        (pending_row[1],),
    ).fetchone()
    if customer_row is None:
        raise ValueError(f"Unknown customer ID: {pending_row[1]}")
    return {
        "status": "confirmation_required",
        "intent": extraction.intent,
        "pending_id": int(pending_row[0]),
        "expires_at": _expiration(pending_row[5]).isoformat(),
        "customer": {
            "customer_id": int(customer_row[0]),
            "customer_name": customer_row[1],
        },
        "transaction": _transaction_details(
            extraction,
            transaction_type=pending_row[2],
            amount=_rupees_from_paise(pending_row[3]),
            description=pending_row[4],
        ),
        "interaction_state": "transaction_confirmation",
    }


def _resumed_confirmation_result(
    connection: sqlite3.Connection,
    pending_id: int,
) -> dict[str, Any]:
    row = _pending_row(connection, pending_id)
    if row is None:
        return {"status": "not_found", "pending_id": pending_id}
    if row[9] is not None or row[6] == "cancelled":
        return _unavailable_result(pending_id, "cancelled", row[5])
    if row[6] != "pending":
        return _unavailable_result(pending_id, row[6], row[5])
    return _transaction_confirmation_result(connection, row)


def get_pending_entry(pending_id: int) -> dict[str, Any]:
    _validate_pending_id(pending_id)
    with closing(get_connection()) as connection, connection:
        row = _pending_row(connection, pending_id)
        if row is None:
            return {"status": "not_found", "pending_id": pending_id}
        if row[9] is not None or row[6] == "cancelled":
            return _unavailable_result(pending_id, "cancelled", row[5])
        if row[6] != "pending":
            return _unavailable_result(pending_id, row[6], row[5])
        return _entry_from_row(row)


def select_pending_customer(
    pending_id: int,
    customer_id: int,
) -> dict[str, Any]:
    _validate_pending_id(pending_id)
    if type(customer_id) is not int or customer_id <= 0:
        raise ValueError("customer_id must be a positive integer")

    with closing(get_connection()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        row = _pending_row(connection, pending_id)
        if row is None:
            return {"status": "not_found", "pending_id": pending_id}
        if row[9] is not None or row[6] == "cancelled":
            return _unavailable_result(pending_id, "cancelled", row[5])
        if row[6] != "pending":
            return _unavailable_result(pending_id, row[6], row[5])
        entry = _entry_from_row(row)
        if customer_id not in entry["candidate_customer_ids"]:
            return {
                "status": "invalid_customer_selection",
                "pending_id": pending_id,
                "question": "Please select one of the listed customers.",
            }

        customer_row = connection.execute(
            "SELECT id, name, is_active FROM customers WHERE id = ?",
            (customer_id,),
        ).fetchone()
        if customer_row is None:
            raise ValueError(f"Unknown customer ID: {customer_id}")

        extraction = TransactionExtraction.model_validate(entry["extraction"])
        if extraction.intent != "undo_last" and int(customer_row[2]) != 1:
            return {
                "status": "customer_archived",
                "pending_id": pending_id,
                "customer_id": customer_id,
                "expires_at": entry["expires_at"],
            }

        tx_type_override = row[2]
        amount_override_paise = row[3]
        amount_override = _rupees_from_paise(row[3])
        desc_override = row[4]
        if extraction.intent == "undo_last":
            latest_tx = ledger._get_latest_active_transaction_on_connection(
                connection, customer_id
            )
            if latest_tx is None:
                return {
                    "status": "nothing_to_undo",
                    "intent": "undo_last",
                    "pending_id": pending_id,
                    "customer_id": customer_id,
                    "question": "No non-voided transactions to undo for this customer.",
                }
            tx_type_override = latest_tx["transaction_type"]
            amount_override = latest_tx["amount"]
            amount_override_paise = rupees_to_paise(str(amount_override), allow_zero=False)
            desc_override = latest_tx["description"]

        now_iso = utc_now_iso()
        cursor = connection.execute(
            """
            UPDATE pending_entries
            SET customer_id = ?,
                transaction_type = ?,
                amount_paise = ?,
                description = ?,
                interaction_state = 'transaction_confirmation',
                updated_at = ?
            WHERE id = ?
              AND status = 'pending'
              AND cancelled_at IS NULL
              AND datetime(created_at) > datetime('now', '-5 minutes')
              AND datetime(expires_at) > datetime('now')
            """,
            (
                customer_id,
                tx_type_override,
                amount_override_paise,
                desc_override,
                now_iso,
                pending_id,
            ),
        )
        if cursor.rowcount != 1:
            return _unavailable_result(pending_id, "expired", row[5])

    return {
        "status": "confirmation_required",
        "intent": extraction.intent,
        "pending_id": pending_id,
        "expires_at": entry["expires_at"],
        "customer": {
            "customer_id": int(customer_row[0]),
            "customer_name": customer_row[1],
        },
        "transaction": _transaction_details(
            extraction,
            transaction_type=tx_type_override,
            amount=amount_override,
            description=desc_override,
        ),
        "interaction_state": "transaction_confirmation",
    }


def correct_pending(
    pending_id: int,
    *,
    customer_id: int | None = None,
    transaction_type: Literal["credit", "payment"] | None = None,
    amount: int | Decimal | str | None = None,
    description: str | None = None,
    fields_set: set[str] | None = None,
) -> dict[str, Any]:
    """Edit an active pending transaction's customer, type, amount, or description before saving."""
    _validate_pending_id(pending_id)
    provided_fields = (
        set(fields_set)
        if fields_set is not None
        else {
            name
            for name, val in (
                ("customer_id", customer_id),
                ("transaction_type", transaction_type),
                ("amount", amount),
                ("description", description),
            )
            if val is not None
        }
    )
    if not provided_fields:
        return {
            "status": "invalid_correction",
            "pending_id": pending_id,
            "question": "Provide at least one field to correct.",
        }

    if "customer_id" in provided_fields and (type(customer_id) is not int or customer_id <= 0):
        raise ValueError("customer_id must be a positive integer")
    if "transaction_type" in provided_fields and transaction_type not in ("credit", "payment"):
        raise ValueError("transaction_type must be 'credit' or 'payment'")

    new_amount_paise: int | None = None
    if "amount" in provided_fields:
        if amount is None:
            raise ValueError("amount must not be null")
        new_amount_paise = rupees_to_paise(amount, allow_zero=False)

    with closing(get_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = _pending_row(connection, pending_id)
            if row is None:
                connection.rollback()
                return {"status": "not_found", "pending_id": pending_id}
            if row[9] is not None or row[6] == "cancelled":
                connection.rollback()
                return _unavailable_result(pending_id, "cancelled", row[5])
            if row[6] == "expired":
                connection.commit()
                return _unavailable_result(pending_id, row[6], row[5])
            if row[6] != "pending":
                connection.rollback()
                return _unavailable_result(pending_id, row[6], row[5])

            extraction = TransactionExtraction.model_validate_json(row[7])
            if extraction.intent == "undo_last":
                connection.rollback()
                return {
                    "status": "correction_not_supported",
                    "pending_id": pending_id,
                    "question": "Undo confirmation cannot be edited. Cancel or confirm instead.",
                }

            updated_customer_id = customer_id if "customer_id" in provided_fields else row[1]
            updated_customer_name: str | None = extraction.customer_name
            if updated_customer_id is not None:
                customer_row = connection.execute(
                    "SELECT id, name, is_active FROM customers WHERE id = ?",
                    (updated_customer_id,),
                ).fetchone()
                if customer_row is None:
                    connection.rollback()
                    raise ValueError(f"Unknown customer ID: {updated_customer_id}")
                if int(customer_row[2]) != 1:
                    connection.rollback()
                    return {
                        "status": "customer_archived",
                        "pending_id": pending_id,
                        "customer_id": int(updated_customer_id),
                        "expires_at": _expiration(row[5]).isoformat(),
                    }
                updated_customer_name = customer_row[1]

            updated_type = (
                transaction_type if "transaction_type" in provided_fields else row[2]
            )
            if updated_type not in ("credit", "payment"):
                updated_type = "credit" if extraction.intent == "add_credit" else "payment"
            updated_intent: Literal["add_credit", "add_payment"] = (
                "add_credit" if updated_type == "credit" else "add_payment"
            )

            updated_amount_paise = (
                new_amount_paise if "amount" in provided_fields else row[3]
            )
            if "description" in provided_fields:
                updated_description = (
                    description.strip()
                    if isinstance(description, str) and description.strip()
                    else None
                )
            else:
                updated_description = row[4]

            extraction_amount = (
                int(updated_amount_paise // 100)
                if updated_amount_paise is not None and updated_amount_paise % 100 == 0
                else None
            )
            updated_extraction = extraction.model_copy(
                update={
                    "intent": updated_intent,
                    "customer_name": updated_customer_name,
                    "amount": extraction_amount,
                    "amount_ambiguous": (
                        False if updated_amount_paise is not None else extraction.amount_ambiguous
                    ),
                    "description": updated_description,
                }
            )
            candidate_ids_json = (
                json.dumps([updated_customer_id])
                if updated_customer_id is not None
                else row[8]
            )
            next_state = (
                "transaction_confirmation"
                if updated_customer_id is not None and updated_amount_paise is not None
                else row[10]
            )

            cursor = connection.execute(
                """
                UPDATE pending_entries
                SET customer_id = ?,
                    intent = ?,
                    transaction_type = ?,
                    amount_paise = ?,
                    description = ?,
                    extraction_json = ?,
                    candidate_customer_ids_json = ?,
                    interaction_state = ?,
                    updated_at = ?
                WHERE id = ?
                  AND status = 'pending'
                  AND cancelled_at IS NULL
                  AND datetime(created_at) > datetime('now', '-5 minutes')
                  AND datetime(expires_at) > datetime('now')
                """,
                (
                    updated_customer_id,
                    updated_intent,
                    updated_type,
                    updated_amount_paise,
                    updated_description,
                    json.dumps(_serialize_extraction(updated_extraction), ensure_ascii=False),
                    candidate_ids_json,
                    next_state,
                    utc_now_iso(),
                    pending_id,
                ),
            )
            if cursor.rowcount != 1:
                connection.rollback()
                return _unavailable_result(pending_id, "expired", row[5])

            updated_row = _pending_row(connection, pending_id)
            if updated_row is None:
                raise RuntimeError(f"Pending entry {pending_id} disappeared after update")

            if updated_customer_id is None:
                result = {
                    "status": "clarification_required",
                    "intent": updated_intent,
                    "pending_id": pending_id,
                    "expires_at": _expiration(updated_row[5]).isoformat(),
                    "missing_field": "customer",
                    "question": "Which customer is this transaction for?",
                    "transaction": _transaction_details(
                        updated_extraction,
                        transaction_type=updated_type,
                        amount=_rupees_from_paise(updated_amount_paise),
                        description=updated_description,
                    ),
                    "interaction_state": updated_row[10],
                }
            elif updated_amount_paise is None:
                result = {
                    "status": "clarification_required",
                    "intent": updated_intent,
                    "pending_id": pending_id,
                    "expires_at": _expiration(updated_row[5]).isoformat(),
                    "missing_field": "amount",
                    "question": "What amount should I record?",
                    "customer": {
                        "customer_id": int(updated_customer_id),
                        "customer_name": updated_customer_name,
                    },
                    "transaction": _transaction_details(
                        updated_extraction,
                        transaction_type=updated_type,
                        amount=None,
                        description=updated_description,
                    ),
                    "interaction_state": updated_row[10],
                }
            else:
                result = _transaction_confirmation_result(connection, updated_row)

            connection.commit()
            return result
        except Exception:
            connection.rollback()
            raise


def confirm_pending(pending_id: int) -> dict[str, Any]:
    _validate_pending_id(pending_id)
    connection: sqlite3.Connection | None = None

    try:
        with closing(get_connection()) as connection:
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = _pending_row(connection, pending_id)
                if row is None:
                    connection.rollback()
                    return {"status": "not_found", "pending_id": pending_id}
                if row[6] == "expired":
                    connection.commit()
                    return _unavailable_result(pending_id, row[6], row[5])
                if row[9] is not None or row[6] == "cancelled":
                    connection.rollback()
                    return _unavailable_result(pending_id, "cancelled", row[5])
                if row[6] != "pending":
                    connection.rollback()
                    return _unavailable_result(pending_id, row[6], row[5])
                if row[10] == "customer_created":
                    if row[11] is None:
                        raise ValueError(
                            f"Pending entry {pending_id} has no resumed transaction"
                        )
                    result = _resumed_confirmation_result(connection, row[11])
                    connection.commit()
                    result["customer_creation_pending_id"] = pending_id
                    return result
                if row[10] == "customer_creation_confirmation":
                    extraction = TransactionExtraction.model_validate_json(row[7])
                    if row[3] is None or extraction.amount_ambiguous:
                        connection.rollback()
                        return {
                            "status": "amount_required",
                            "pending_id": pending_id,
                            "expires_at": _expiration(row[5]).isoformat(),
                        }
                    customer_name = extraction.customer_name
                    if not customer_name or not customer_name.strip():
                        connection.rollback()
                        return {
                            "status": "customer_required",
                            "pending_id": pending_id,
                            "expires_at": _expiration(row[5]).isoformat(),
                        }

                    resolution = CustomerResolution.model_validate(
                        resolve_customer_on_connection(connection, customer_name)
                    )
                    if resolution.status == "multiple_matches":
                        candidates = [
                            match.customer_id for match in resolution.matches
                        ]
                        connection.execute(
                            """
                            UPDATE pending_entries
                            SET candidate_customer_ids_json = ?,
                                updated_at = ?
                            WHERE id = ? AND status = 'pending'
                            """,
                            (json.dumps(candidates), utc_now_iso(), pending_id),
                        )
                        connection.commit()
                        return {
                            "status": "clarification_required",
                            "intent": extraction.intent,
                            "pending_id": pending_id,
                            "expires_at": _expiration(row[5]).isoformat(),
                            "question": "Which customer did you mean?",
                            "matches": [
                                match.model_dump(mode="json")
                                for match in resolution.matches
                            ],
                            "transaction": _transaction_details(
                                extraction, amount=_rupees_from_paise(row[3])
                            ),
                        }

                    customer_created = resolution.status == "not_found"
                    if customer_created:
                        customer_id = ledger._add_customer_on_connection(
                            connection,
                            customer_name,
                        )
                    else:
                        customer_id = resolution.matches[0].customer_id

                    now_iso = utc_now_iso()
                    resumed_pending_id = _insert_pending_entry(
                        connection,
                        extraction,
                        customer_id,
                        [customer_id],
                        now_iso,
                        amount_override=_rupees_from_paise(row[3]),
                    )
                    connection.execute(
                        """
                        UPDATE pending_entries
                        SET customer_id = ?,
                            interaction_state = 'customer_created',
                            resumed_pending_id = ?,
                            updated_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (customer_id, resumed_pending_id, now_iso, pending_id),
                    )
                    resumed_row = _pending_row(connection, resumed_pending_id)
                    if resumed_row is None:
                        raise RuntimeError(
                            f"Resumed pending entry {resumed_pending_id} disappeared"
                        )
                    result = _transaction_confirmation_result(
                        connection,
                        resumed_row,
                    )
                    result["customer_creation_pending_id"] = pending_id
                    result["customer_created"] = customer_created
                    connection.commit()
                    return result
                if row[1] is None:
                    connection.rollback()
                    return {
                        "status": "customer_required",
                        "pending_id": pending_id,
                        "expires_at": _expiration(row[5]).isoformat(),
                    }
                extraction = TransactionExtraction.model_validate_json(row[7])
                if extraction.intent == "undo_last":
                    try:
                        transaction_id = ledger._void_last_on_connection(
                            connection, row[1]
                        )
                    except ValueError:
                        connection.rollback()
                        return {
                            "status": "nothing_to_undo",
                            "intent": "undo_last",
                            "pending_id": pending_id,
                            "customer_id": row[1],
                            "expires_at": _expiration(row[5]).isoformat(),
                        }
                    transaction_row = connection.execute(
                        """
                        SELECT id, customer_id, transaction_type, amount_paise, description,
                               items_json, order_id, billing_kind, created_at, is_voided,
                               voided_at, void_reason
                        FROM transactions
                        WHERE id = ?
                        """,
                        (transaction_id,),
                    ).fetchone()
                    if transaction_row is None:
                        raise RuntimeError(
                            f"Voided transaction {transaction_id} could not be read"
                        )
                    transaction = ledger._transaction_dict_from_row(transaction_row)
                    balance = ledger._get_balance_on_connection(connection, row[1])
                    cursor = connection.execute(
                        """
                        UPDATE pending_entries
                        SET status = 'confirmed',
                            resolved_transaction_id = ?,
                            updated_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (transaction_id, utc_now_iso(), pending_id),
                    )
                    if cursor.rowcount != 1:
                        raise RuntimeError(
                            f"Pending entry {pending_id} lost its confirmation state"
                        )
                    connection.commit()
                    return {
                        "status": "voided",
                        "intent": "undo_last",
                        "pending_id": pending_id,
                        "transaction_id": transaction_id,
                        "transaction": transaction,
                        "balance": balance,
                    }

                if row[3] is None:
                    connection.rollback()
                    return {
                        "status": "amount_required",
                        "pending_id": pending_id,
                        "expires_at": _expiration(row[5]).isoformat(),
                    }

                if extraction.amount_ambiguous:
                    connection.rollback()
                    return {
                        "status": "amount_required",
                        "pending_id": pending_id,
                        "expires_at": _expiration(row[5]).isoformat(),
                    }

                customer_row = connection.execute(
                    "SELECT id, is_active FROM customers WHERE id = ?",
                    (row[1],),
                ).fetchone()
                if customer_row is not None and int(customer_row[1]) != 1:
                    connection.rollback()
                    return {
                        "status": "customer_archived",
                        "pending_id": pending_id,
                        "customer_id": row[1],
                        "expires_at": _expiration(row[5]).isoformat(),
                    }

                transaction_type = {
                    "credit": "credit",
                    "payment": "payment",
                }.get(row[2])
                if transaction_type is None:
                    raise ValueError(
                        f"Unsupported pending transaction type: {row[2]}"
                    )

                transaction_id = ledger._add_transaction_on_connection(
                    connection,
                    row[1],
                    Decimal(int(row[3])) / Decimal(100),
                    transaction_type,
                    row[4],
                )
                if extraction.items:
                    connection.execute(
                        "UPDATE transactions SET items_json = ? WHERE id = ?",
                        (
                            json.dumps(
                                [item.model_dump(mode="json") for item in extraction.items],
                                ensure_ascii=False,
                            ),
                            transaction_id,
                        ),
                    )
                transaction_row = connection.execute(
                    """
                    SELECT id, customer_id, transaction_type, amount_paise, description,
                           items_json, order_id, billing_kind, created_at, is_voided,
                           voided_at, void_reason
                    FROM transactions
                    WHERE id = ?
                    """,
                    (transaction_id,),
                ).fetchone()
                if transaction_row is None:
                    raise RuntimeError(
                        f"Inserted transaction {transaction_id} could not be read"
                    )
                transaction = ledger._transaction_dict_from_row(transaction_row)
                balance = ledger._get_balance_on_connection(connection, row[1])
                cursor = connection.execute(
                    """
                    UPDATE pending_entries
                    SET status = 'confirmed',
                        resolved_transaction_id = ?,
                        updated_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (transaction_id, utc_now_iso(), pending_id),
                )
                if cursor.rowcount != 1:
                    raise RuntimeError(
                        f"Pending entry {pending_id} lost its confirmation state"
                    )
                connection.commit()
            except sqlite3.OperationalError as error:
                if connection.in_transaction:
                    connection.rollback()
                message = str(error).lower()
                if "locked" in message or "busy" in message:
                    return {
                        "status": "retryable_error",
                        "pending_id": pending_id,
                        "retryable": True,
                    }
                raise
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise
    except sqlite3.OperationalError as error:
        message = str(error).lower()
        if "locked" in message or "busy" in message:
            return {
                "status": "retryable_error",
                "pending_id": pending_id,
                "retryable": True,
            }
        raise

    return {
        "status": "confirmed",
        "pending_id": pending_id,
        "transaction_id": transaction_id,
        "transaction": transaction,
        "balance": balance,
    }


def cancel_pending(pending_id: int) -> dict[str, Any]:
    _validate_pending_id(pending_id)

    try:
        with closing(get_connection()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                row = _pending_row(connection, pending_id)
                if row is None:
                    connection.rollback()
                    return {"status": "not_found", "pending_id": pending_id}
                if row[9] is not None or row[6] == "cancelled":
                    connection.rollback()
                    return _unavailable_result(pending_id, "already_cancelled", row[5])
                if row[6] == "expired":
                    connection.commit()
                    return _unavailable_result(pending_id, row[6], row[5])
                if row[6] != "pending":
                    connection.rollback()
                    return _unavailable_result(pending_id, row[6], row[5])

                now_iso = utc_now_iso()
                if row[10] == "customer_created" and row[11] is not None:
                    resumed_row = _pending_row(connection, row[11])
                    if resumed_row is None:
                        connection.rollback()
                        return {"status": "not_found", "pending_id": row[11]}
                    if resumed_row[9] is not None or resumed_row[6] == "cancelled":
                        connection.rollback()
                        return _unavailable_result(
                            row[11],
                            "already_cancelled",
                            resumed_row[5],
                        )
                    if resumed_row[6] != "pending":
                        connection.rollback()
                        return _unavailable_result(
                            row[11],
                            resumed_row[6],
                            resumed_row[5],
                        )
                    resumed_cursor = connection.execute(
                        """
                        UPDATE pending_entries
                        SET status = 'cancelled',
                            cancelled_at = ?,
                            updated_at = ?
                        WHERE id = ? AND status = 'pending'
                          AND cancelled_at IS NULL
                        """,
                        (now_iso, now_iso, row[11]),
                    )
                    if resumed_cursor.rowcount != 1:
                        connection.rollback()
                        return _unavailable_result(
                            row[11],
                            "already_cancelled",
                            resumed_row[5],
                        )

                cursor = connection.execute(
                    """
                    UPDATE pending_entries
                    SET status = 'cancelled',
                        cancelled_at = ?,
                        updated_at = ?
                    WHERE id = ? AND status = 'pending' AND cancelled_at IS NULL
                    """,
                    (now_iso, now_iso, pending_id),
                )
                if cursor.rowcount != 1:
                    connection.rollback()
                    fallback = get_pending_entry(pending_id)
                    if fallback.get("status") == "cancelled":
                        return {**fallback, "status": "already_cancelled"}
                    return fallback
                connection.commit()
            except sqlite3.OperationalError as error:
                if connection.in_transaction:
                    connection.rollback()
                message = str(error).lower()
                if "locked" in message or "busy" in message:
                    return {
                        "status": "retryable_error",
                        "pending_id": pending_id,
                        "retryable": True,
                    }
                raise
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise
    except sqlite3.OperationalError as error:
        message = str(error).lower()
        if "locked" in message or "busy" in message:
            return {
                "status": "retryable_error",
                "pending_id": pending_id,
                "retryable": True,
            }
        raise

    return {
        "status": "cancelled",
        "pending_id": pending_id,
        "expires_at": _expiration(row[5]).isoformat(),
    }


_ENGLISH_CURRENCY_PREFIX = re.compile(r"^(?:rs\.?|inr)\s+", re.IGNORECASE)
_ENGLISH_CURRENCY_SUFFIX = re.compile(
    r"\s+(?:rupayalu?|rupees?|rs\.?|inr)$", re.IGNORECASE
)


def _parse_standalone_amount(text: str) -> int | None:
    normalized = " ".join(text.split())
    if not normalized:
        return None
    direct = parse_telugu_number(normalized)
    if direct is not None:
        return direct
    stripped = _ENGLISH_CURRENCY_PREFIX.sub("", normalized)
    stripped = _ENGLISH_CURRENCY_SUFFIX.sub("", stripped).strip()
    if stripped != normalized:
        return parse_telugu_number(stripped)
    return None


def _needs_amount(row: tuple[Any, ...], extraction: TransactionExtraction) -> bool:
    if extraction.intent == "undo_last":
        return False
    return row[3] is None or extraction.amount is None or extraction.amount_ambiguous


def _needs_customer(
    row: tuple[Any, ...],
    extraction: TransactionExtraction,
    candidate_customer_ids: list[int],
) -> bool:
    if row[10] != "transaction_confirmation":
        return False
    if row[1] is not None or candidate_customer_ids:
        return False
    return not (extraction.customer_name and extraction.customer_name.strip())


def clarify_pending(
    pending_id: int,
    text: str,
    *,
    request_id: str | None = None,
) -> dict[str, Any]:
    """Supply missing amount or customer details on an active pending entry."""
    _validate_pending_id(pending_id)
    cleaned_text = text.strip()
    if not cleaned_text:
        return {
            "status": "invalid_input",
            "pending_id": pending_id,
            "question": "Please provide the missing transaction detail.",
        }

    with closing(get_connection()) as connection:
        row = _pending_row(connection, pending_id)
        if row is None:
            return {"status": "not_found", "pending_id": pending_id}
        if row[9] is not None or row[6] == "cancelled":
            return _unavailable_result(pending_id, "cancelled", row[5])
        if row[6] == "expired":
            connection.commit()
            return _unavailable_result(pending_id, row[6], row[5])
        if row[6] != "pending":
            return _unavailable_result(pending_id, row[6], row[5])

        extraction = TransactionExtraction.model_validate_json(row[7])
        candidate_ids = json.loads(row[8])
        needs_amount = _needs_amount(row, extraction)
        needs_customer = _needs_customer(row, extraction, candidate_ids)
        if not needs_amount and not needs_customer:
            return {
                "status": "not_awaiting_clarification",
                "pending_id": pending_id,
            }

    parsed_amount = _parse_standalone_amount(cleaned_text) if needs_amount else None
    extracted_followup: TransactionExtraction | None = None
    if parsed_amount is None:
        raw_followup = (
            extractor.extract_transaction(cleaned_text)
            if request_id is None
            else extractor.extract_transaction(cleaned_text, request_id=request_id)
        )
        try:
            extracted_followup = TransactionExtraction.model_validate(raw_followup)
        except ValidationError:
            extracted_followup = None

    with closing(get_connection()) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            row = _pending_row(connection, pending_id)
            if row is None:
                connection.rollback()
                return {"status": "not_found", "pending_id": pending_id}
            if row[9] is not None or row[6] == "cancelled":
                connection.rollback()
                return _unavailable_result(pending_id, "cancelled", row[5])
            if row[6] == "expired":
                connection.commit()
                return _unavailable_result(pending_id, row[6], row[5])
            if row[6] != "pending":
                connection.rollback()
                return _unavailable_result(pending_id, row[6], row[5])

            extraction = TransactionExtraction.model_validate_json(row[7])
            candidate_ids = json.loads(row[8])
            needs_amount = _needs_amount(row, extraction)
            needs_customer = _needs_customer(row, extraction, candidate_ids)
            if not needs_amount and not needs_customer:
                connection.rollback()
                return {
                    "status": "not_awaiting_clarification",
                    "pending_id": pending_id,
                }

            updated_amount = _rupees_from_paise(row[3])
            if needs_amount:
                if parsed_amount is not None:
                    updated_amount = parsed_amount
                    extraction = extraction.model_copy(
                        update={"amount": parsed_amount, "amount_ambiguous": False}
                    )
                elif (
                    extracted_followup is not None
                    and not extracted_followup.amount_ambiguous
                    and extracted_followup.amount is not None
                ):
                    updated_amount = extracted_followup.amount
                    extraction = extraction.model_copy(
                        update={
                            "amount": extracted_followup.amount,
                            "amount_ambiguous": False,
                        }
                    )
                elif extracted_followup is not None and extracted_followup.amount_ambiguous:
                    updated_amount = None
                    extraction = extraction.model_copy(
                        update={"amount": None, "amount_ambiguous": True}
                    )

            if needs_customer:
                candidate_name: str | None = None
                if (
                    extracted_followup is not None
                    and extracted_followup.customer_name
                    and extracted_followup.customer_name.strip()
                ):
                    candidate_name = extracted_followup.customer_name.strip()
                elif (
                    parsed_amount is None
                    and _parse_standalone_amount(cleaned_text) is None
                    and not any(ch.isdigit() for ch in cleaned_text)
                ):
                    # Treat bare name replies (e.g., "రాము" or "Ramesh anna") as customer name.
                    candidate_name = cleaned_text

                if candidate_name:
                    extraction = extraction.model_copy(
                        update={"customer_name": candidate_name}
                    )

            # Also allow a follow-up that included a customer name when amount was asked first.
            if (
                not needs_customer
                and row[1] is None
                and not (extraction.customer_name and extraction.customer_name.strip())
                and extracted_followup is not None
                and extracted_followup.customer_name
                and extracted_followup.customer_name.strip()
            ):
                extraction = extraction.model_copy(
                    update={"customer_name": extracted_followup.customer_name.strip()}
                )

            customer_id = row[1]
            interaction_state = row[10]
            customer_resolution: CustomerResolution | None = None
            if customer_id is None and extraction.customer_name and extraction.customer_name.strip():
                customer_resolution = CustomerResolution.model_validate(
                    resolve_customer_on_connection(connection, extraction.customer_name)
                )
                if customer_resolution.status == "matched":
                    customer_id = customer_resolution.matches[0].customer_id
                    candidate_ids = [customer_id]
                elif customer_resolution.status == "multiple_matches":
                    candidate_ids = [
                        match.customer_id for match in customer_resolution.matches
                    ]
                else:
                    candidate_ids = []

            if (
                customer_resolution is not None
                and customer_resolution.status == "not_found"
                and extraction.intent != "undo_last"
                and updated_amount is not None
                and not extraction.amount_ambiguous
            ):
                interaction_state = "customer_creation_confirmation"

            tx_type_to_store = row[2]
            desc_to_store = row[4]
            if extraction.intent == "undo_last":
                if customer_resolution is not None and customer_resolution.status == "not_found":
                    connection.rollback()
                    return _customer_not_found(extraction, invite_to_add=False)
                if customer_id is not None:
                    latest_tx = ledger._get_latest_active_transaction_on_connection(
                        connection, customer_id
                    )
                    if latest_tx is None:
                        connection.rollback()
                        customer_name_row = connection.execute(
                            "SELECT name FROM customers WHERE id = ?",
                            (customer_id,),
                        ).fetchone()
                        return {
                            "status": "nothing_to_undo",
                            "intent": "undo_last",
                            "customer": {
                                "customer_id": customer_id,
                                "customer_name": (
                                    customer_name_row[0]
                                    if customer_name_row is not None
                                    else extraction.customer_name
                                ),
                            },
                            "question": "No non-voided transactions to undo for this customer.",
                        }
                    tx_type_to_store = latest_tx["transaction_type"]
                    updated_amount = latest_tx["amount"]
                    desc_to_store = latest_tx["description"]

            stored_amount_paise = (
                rupees_to_paise(str(updated_amount), allow_zero=False)
                if (updated_amount is not None and not extraction.amount_ambiguous)
                else None
            )
            connection.execute(
                """
                UPDATE pending_entries
                SET customer_id = ?,
                    transaction_type = ?,
                    amount_paise = ?,
                    description = ?,
                    extraction_json = ?,
                    candidate_customer_ids_json = ?,
                    interaction_state = ?,
                    updated_at = ?
                WHERE id = ? AND status = 'pending'
                """,
                (
                    customer_id,
                    tx_type_to_store,
                    stored_amount_paise,
                    desc_to_store,
                    json.dumps(_serialize_extraction(extraction), ensure_ascii=False),
                    json.dumps(candidate_ids),
                    interaction_state,
                    utc_now_iso(),
                    pending_id,
                ),
            )
            updated_row = _pending_row(connection, pending_id)
            if updated_row is None:
                raise RuntimeError(f"Pending entry {pending_id} disappeared")

            expires_at = _expiration(updated_row[5]).isoformat()
            details = _transaction_details(
                extraction,
                transaction_type=updated_row[2],
                amount=_rupees_from_paise(updated_row[3]),
                description=updated_row[4],
            )

            if extraction.intent != "undo_last" and (
                extraction.amount_ambiguous or updated_amount is None
            ):
                connection.commit()
                return {
                    "status": "clarification_required",
                    "intent": extraction.intent,
                    "pending_id": pending_id,
                    "expires_at": expires_at,
                    "question": "What amount should I record?",
                    "missing_field": "amount",
                    "transaction": details,
                }

            if customer_id is None:
                if customer_resolution is None:
                    connection.commit()
                    question = (
                        "Which customer's last transaction would you like to undo?"
                        if extraction.intent == "undo_last"
                        else "Which customer is this transaction for?"
                    )
                    return {
                        "status": "clarification_required",
                        "intent": extraction.intent,
                        "pending_id": pending_id,
                        "expires_at": expires_at,
                        "question": question,
                        "missing_field": "customer",
                        "transaction": details,
                    }
                if customer_resolution.status == "multiple_matches":
                    connection.commit()
                    return {
                        "status": "clarification_required",
                        "intent": extraction.intent,
                        "pending_id": pending_id,
                        "expires_at": expires_at,
                        "question": "Which customer did you mean?",
                        "matches": [
                            match.model_dump(mode="json")
                            for match in customer_resolution.matches
                        ],
                        "transaction": details,
                    }
                if customer_resolution.status == "not_found":
                    connection.commit()
                    return _customer_not_found(extraction, pending_id, expires_at)

            result = _transaction_confirmation_result(connection, updated_row)
            connection.commit()
            return result
        except sqlite3.OperationalError as error:
            if connection.in_transaction:
                connection.rollback()
            message = str(error).lower()
            if "locked" in message or "busy" in message:
                return {
                    "status": "retryable_error",
                    "pending_id": pending_id,
                    "retryable": True,
                }
            raise
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise


_DIRECT_COMMAND_INTENTS = {
    VoiceIntent.ADD_PURCHASE_ITEM,
    VoiceIntent.UPDATE_PURCHASE_ITEM,
    VoiceIntent.CREATE_ORDER,
    VoiceIntent.UPDATE_ORDER,
    VoiceIntent.CHECK_ORDERS,
}


def _is_direct_command_payload(extracted: object) -> bool:
    if isinstance(extracted, CommandExtraction):
        return extracted.intent in _DIRECT_COMMAND_INTENTS
    if isinstance(extracted, dict):
        raw_intent = extracted.get("intent")
        if isinstance(raw_intent, str):
            try:
                return normalize_intent(raw_intent) in _DIRECT_COMMAND_INTENTS
            except ValueError:
                return False
    return False


def _handle_create_order_command(command: CommandExtraction) -> dict[str, Any]:
    if not command.items or any(item.quantity is None for item in command.items):
        return {
            "status": "clarification_required",
            "intent": "create_order",
            "missing_field": "items",
            "question": "ఆర్డర్‌లో ఏ వస్తువులు మరియు ఎంత పరిమాణం కావాలో చెప్పండి? (Which items and quantities should I add to this order?)",
        }

    if not command.customer_name or not command.customer_name.strip():
        return {
            "status": "clarification_required",
            "intent": "create_order",
            "missing_field": "customer",
            "question": "ఈ ఆర్డర్ ఏ కస్టమర్ కోసం? (Which customer is this order for?)",
        }

    resolution = _resolve(command.customer_name)
    if resolution.status == "multiple_matches":
        return {
            "status": "clarification_required",
            "intent": "create_order",
            "question": "Which customer did you mean?",
            "matches": [match.model_dump(mode="json") for match in resolution.matches],
        }
    if resolution.status == "not_found":
        created = orders.create_order_from_command(
            command,
            None,
            guest_customer_name=command.customer_name.strip(),
        )
        return {
            "status": "order_created",
            "intent": "create_order",
            "order": created,
            "customer": {
                "customer_id": None,
                "customer_name": created["customer_name"],
            },
            "message": f"{created['customer_name']} ఆర్డర్ ({created['order_number']}) నమోదైంది.",
        }

    customer = resolution.matches[0]
    try:
        created = orders.create_order_from_command(command, customer.customer_id)
    except ledger.ArchivedCustomerError:
        return {
            "status": "customer_archived",
            "intent": "create_order",
            "customer_id": customer.customer_id,
            "question": f"{customer.customer_name} ఆర్కైవ్ చేయబడ్డారు.",
        }

    return {
        "status": "order_created",
        "intent": "create_order",
        "order": created,
        "customer": customer.model_dump(mode="json"),
        "message": f"{customer.customer_name} ఆర్డర్ ({created['order_number']}) నమోదైంది.",
    }


def _handle_check_orders_command(command: CommandExtraction) -> dict[str, Any]:
    customer_id: int | None = None
    customer_payload: dict[str, Any] | None = None
    if command.customer_name and command.customer_name.strip():
        resolution = _resolve(command.customer_name)
        if resolution.status == "multiple_matches":
            return {
                "status": "clarification_required",
                "intent": "check_orders",
                "question": "Which customer did you mean?",
                "matches": [m.model_dump(mode="json") for m in resolution.matches],
            }
        if resolution.status == "not_found":
            return {
                "status": "customer_not_found",
                "intent": "check_orders",
                "customer_name": command.customer_name,
                "question": f"{command.customer_name} అనే కస్టమర్ లేరు.",
            }
        customer = resolution.matches[0]
        customer_id = customer.customer_id
        customer_payload = customer.model_dump(mode="json")

    req_date = command.resolve_required_date() or command.resolve_report_date()
    matched = orders.list_orders(
        customer_id=customer_id,
        status=command.order_status,
        required_date=req_date,
    )
    return {
        "status": "orders_list",
        "intent": "check_orders",
        "orders": matched,
        "count": len(matched),
        "customer": customer_payload,
        "message": f"{len(matched)} ఆర్డర్లు కనిపించాయి.",
    }


def _handle_update_order_command(command: CommandExtraction) -> dict[str, Any]:
    target_order_id = command.order_id
    if target_order_id is None:
        if not command.customer_name or not command.customer_name.strip():
            return {
                "status": "clarification_required",
                "intent": "update_order",
                "missing_field": "order_id",
                "question": "ఏ కస్టమర్ ఆర్డర్‌ను అప్‌డేట్ చేయాలి? (Which customer's order should I update?)",
            }
        resolution = _resolve(command.customer_name)
        if resolution.status == "multiple_matches":
            return {
                "status": "clarification_required",
                "intent": "update_order",
                "question": "Which customer did you mean?",
                "matches": [m.model_dump(mode="json") for m in resolution.matches],
            }
        if resolution.status == "not_found":
            return {
                "status": "customer_not_found",
                "intent": "update_order",
                "customer_name": command.customer_name,
                "question": f"{command.customer_name} అనే కస్టమర్ లేరు.",
            }
        cust_id = resolution.matches[0].customer_id
        active_orders = [
            o
            for o in orders.list_orders(customer_id=cust_id)
            if o["status"] not in ("delivered", "cancelled")
        ]
        if not active_orders:
            return {
                "status": "clarification_required",
                "intent": "update_order",
                "missing_field": "order_id",
                "question": f"{resolution.matches[0].customer_name} కి యాక్టివ్ ఆర్డర్లు లేవు.",
            }
        if len(active_orders) > 1:
            return {
                "status": "clarification_required",
                "intent": "update_order",
                "missing_field": "order_id",
                "question": "ఒకటి కంటే ఎక్కువ యాక్టివ్ ఆర్డర్లు ఉన్నాయి. ఏ ఆర్డర్ నంబర్ అప్‌డేట్ చేయాలి?",
                "orders": active_orders,
            }
        target_order_id = int(active_orders[0]["id"])

    patch: dict[str, Any] = {}
    if command.order_status is not None:
        patch["status"] = command.order_status
    if command.items:
        order_items = []
        for item in command.items:
            if item.quantity is None:
                return {
                    "status": "clarification_required",
                    "intent": "update_order",
                    "missing_field": "items",
                    "question": "ఆర్డర్ వస్తువులకు పరిమాణం చెప్పండి.",
                }
            qty = int(item.quantity) if float(item.quantity).is_integer() else str(item.quantity)
            order_items.append(OrderItemInput(item_name=item.name, quantity=qty, unit=item.unit))
        patch["items"] = order_items
    resolved_req = command.resolve_required_date()
    if resolved_req is not None:
        patch["required_date"] = resolved_req
    if command.notes is not None:
        patch["notes"] = command.notes
    if command.special_instructions is not None:
        patch["special_instructions"] = command.special_instructions

    if not patch:
        return {
            "status": "clarification_required",
            "intent": "update_order",
            "missing_field": "order_status",
            "question": "ఆర్డర్‌లో ఏ మార్పు చేయాలో చెప్పండి (ఉదా: ready, packed, cancelled).",
        }

    try:
        updated = orders.update_order(target_order_id, OrderUpdate(**patch))
    except (ValueError, errors.OrderConflictError) as error:
        return {
            "status": "order_update_rejected",
            "intent": "update_order",
            "question": str(error),
        }

    return {
        "status": "order_updated",
        "intent": "update_order",
        "order": updated,
        "message": f"{updated['order_number']} స్థితి {updated['status']} గా అప్‌డేట్ చేయబడింది.",
    }


def _handle_direct_command(command: CommandExtraction) -> dict[str, Any]:
    if command.intent is VoiceIntent.CREATE_ORDER:
        return _handle_create_order_command(command)
    if command.intent is VoiceIntent.UPDATE_ORDER:
        return _handle_update_order_command(command)
    if command.intent is VoiceIntent.CHECK_ORDERS:
        return _handle_check_orders_command(command)
    return _handle_purchase_item_command(command)


def _handle_purchase_item_command(command: CommandExtraction) -> dict[str, Any]:
    if command.intent is VoiceIntent.UPDATE_PURCHASE_ITEM:
        outcome = reminders.update_reminder_from_command(command)
        status = outcome["status"]
        if status == "missing_item":
            return {
                "status": "clarification_required",
                "intent": "update_purchase_item",
                "missing_field": "item_name",
                "question": "ఏ వస్తువును మార్చాలో చెప్పండి? (Which purchase item should I update?)",
            }
        if status == "not_found":
            return {
                "status": "clarification_required",
                "intent": "update_purchase_item",
                "missing_field": "item_name",
                "question": f"{outcome['item_name']} కొనుగోలు జాబితాలో పెండింగ్‌లో లేదు.",
            }
        if status == "multiple_matches":
            return {
                "status": "clarification_required",
                "intent": "update_purchase_item",
                "missing_field": "item_name",
                "question": "కొనుగోలు జాబితాలో ఒకటి కంటే ఎక్కువ మ్యాచ్‌లు ఉన్నాయి. ఏది అప్‌డేట్ చేయాలి?",
                "reminders": outcome["matches"],
            }
        updated = outcome["reminder"]
        return {
            "status": "purchase_item_updated",
            "intent": "update_purchase_item",
            "reminder": updated,
            "message": f"{updated['item_name']} స్థితి {updated['status']} గా అప్‌డేట్ చేయబడింది.",
        }

    try:
        outcome = reminders.create_reminders_from_command(command)
    except ValueError:
        return {
            "status": "clarification_required",
            "intent": "add_purchase_item",
            "missing_field": "item_name",
            "question": "ఏ వస్తువు purchase list లో చేర్చాలి?",
        }

    created = outcome["created"]
    duplicates = outcome["duplicates"]
    if duplicates:
        dup_names = ", ".join(item["item_name"] for item in outcome["proposed_duplicates"])
        return {
            "status": "purchase_duplicate_confirmation",
            "intent": "add_purchase_item",
            "reminders": created,
            "duplicates": duplicates,
            "proposed_items": outcome["proposed_duplicates"],
            "question": f"{dup_names} ఇప్పటికే కొనుగోలు జాబితాలో ఉంది. ఉన్నదాన్ని అప్‌డేట్ చేయాలా లేదా కొత్తగా చేర్చాలా?",
            "question_en": f"{dup_names} is already on the pending purchase list. Update existing item or add another entry?",
        }

    names = ", ".join(item["item_name"] for item in created)
    return {
        "status": "purchase_items_added",
        "intent": "add_purchase_item",
        "reminders": created,
        "count": len(created),
        "message": f"కొనుగోలు జాబితాలో {names} చేర్చబడింది.",
    }


def handle_text(
    text: str,
    *,
    extraction_observer: Callable[[TransactionExtraction], None] | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    if not text.strip():
        return {
            "status": "invalid_input",
            "question": "Please say or enter a transaction or question.",
        }

    _LAST_EXTRACTION_MS.set(None)
    extraction_elapsed_ms = 0.0
    ext_started = time.perf_counter()
    try:
        if request_id is None:
            extracted = extractor.extract_transaction(text)
        else:
            extracted = extractor.extract_transaction(
                text,
                request_id=request_id,
            )
    finally:
        extraction_elapsed_ms += (time.perf_counter() - ext_started) * 1000
        _LAST_EXTRACTION_MS.set(round(extraction_elapsed_ms, 2))
    if _is_direct_command_payload(extracted):
        try:
            command = (
                extracted
                if isinstance(extracted, CommandExtraction)
                else CommandExtraction.model_validate(extracted)
            )
        except ValidationError:
            return {
                "status": "invalid_extraction",
                "intent": "unknown",
                "question": "I couldn't understand that. Please try again.",
            }
        return _handle_direct_command(command)

    try:
        extraction = TransactionExtraction.model_validate(extracted)
    except ValidationError:
        return {
            "status": "invalid_extraction",
            "intent": "unknown",
            "question": "I couldn't understand that. Please try again.",
        }

    if extraction_observer is not None:
        extraction_observer(extraction)

    if extraction.intent == "unknown":
        cmd_started = time.perf_counter()
        try:
            raw_command = (
                extractor.extract_command(text)
                if request_id is None
                else extractor.extract_command(text, request_id=request_id)
            )
            command = CommandExtraction.model_validate(raw_command)
        except (errors.ExtractionConfigurationError, ValidationError):
            command = None
        finally:
            extraction_elapsed_ms += (time.perf_counter() - cmd_started) * 1000
            _LAST_EXTRACTION_MS.set(round(extraction_elapsed_ms, 2))
        if command is not None and command.intent in _DIRECT_COMMAND_INTENTS:
            return _handle_direct_command(command)

    if extraction.intent == "daily_summary":
        return {
            "status": "daily_summary",
            "intent": extraction.intent,
            "summary": ledger.daily_summary(),
        }

    if extraction.intent == "check_balance":
        if not extraction.customer_name or not extraction.customer_name.strip():
            return {
                "status": "clarification_required",
                "intent": extraction.intent,
                "question": "Whose balance would you like to check?",
            }

        resolution = _resolve(extraction.customer_name)
        if resolution.status == "multiple_matches":
            return {
                "status": "clarification_required",
                "intent": extraction.intent,
                "question": "Which customer did you mean?",
                "matches": [
                    match.model_dump(mode="json") for match in resolution.matches
                ],
            }
        if resolution.status == "not_found":
            return _customer_not_found(extraction, invite_to_add=False)

        customer = resolution.matches[0]
        return {
            "status": "balance",
            "intent": extraction.intent,
            "customer": customer.model_dump(mode="json"),
            "balance": ledger.get_balance(customer.customer_id),
        }

    if extraction.intent == "undo_last":
        if not extraction.customer_name or not extraction.customer_name.strip():
            with closing(get_connection()) as connection:
                has_active = (
                    connection.execute(
                        "SELECT 1 FROM transactions WHERE is_voided = 0 LIMIT 1"
                    ).fetchone()
                    is not None
                )
            if not has_active:
                return {
                    "status": "nothing_to_undo",
                    "intent": extraction.intent,
                    "question": "There are no active transactions to undo.",
                }
            pending_id, expires_at = _create_pending_entry(extraction, None, [])
            return {
                "status": "clarification_required",
                "intent": extraction.intent,
                "pending_id": pending_id,
                "expires_at": expires_at,
                "question": "Which customer's last transaction would you like to undo?",
                "missing_field": "customer",
                "transaction": _transaction_details(extraction),
            }

        resolution = _resolve(extraction.customer_name)
        if resolution.status == "not_found":
            return _customer_not_found(extraction, invite_to_add=False)
        if resolution.status == "multiple_matches":
            candidate_ids = [match.customer_id for match in resolution.matches]
            pending_id, expires_at = _create_pending_entry(
                extraction, None, candidate_ids
            )
            return {
                "status": "clarification_required",
                "intent": extraction.intent,
                "pending_id": pending_id,
                "expires_at": expires_at,
                "question": "Which customer did you mean?",
                "matches": [
                    match.model_dump(mode="json") for match in resolution.matches
                ],
                "transaction": _transaction_details(extraction),
            }

        customer = resolution.matches[0]
        with closing(get_connection()) as connection:
            latest_tx = ledger._get_latest_active_transaction_on_connection(
                connection, customer.customer_id
            )
        if latest_tx is None:
            return {
                "status": "nothing_to_undo",
                "intent": extraction.intent,
                "customer": customer.model_dump(mode="json"),
                "question": f"{customer.customer_name} has no active transactions to undo.",
            }

        pending_id, expires_at = _create_pending_entry(
            extraction,
            customer.customer_id,
            [customer.customer_id],
            transaction_type_override=latest_tx["transaction_type"],
            amount_override=latest_tx["amount"],
            description_override=latest_tx["description"],
        )
        return {
            "status": "confirmation_required",
            "intent": extraction.intent,
            "pending_id": pending_id,
            "expires_at": expires_at,
            "customer": customer.model_dump(mode="json"),
            "transaction": _transaction_details(
                extraction,
                transaction_type=latest_tx["transaction_type"],
                amount=latest_tx["amount"],
                description=latest_tx["description"],
            ),
        }

    if extraction.intent not in {"add_credit", "add_payment"}:
        return {
            "status": "unknown_intent",
            "intent": extraction.intent,
            "question": (
                "I can record a credit or payment, check a balance, "
                "or provide today's summary. What would you like to do?"
            ),
        }

    if extraction.amount is None and not extraction.amount_ambiguous:
        spoken_amount = extract_telugu_amount_from_command(text)
        if spoken_amount is not None:
            extraction = extraction.model_copy(update={"amount": spoken_amount})

    customer_resolution = (
        _resolve(extraction.customer_name)
        if extraction.customer_name and extraction.customer_name.strip()
        else None
    )
    customer_id = (
        customer_resolution.matches[0].customer_id
        if customer_resolution is not None
        and customer_resolution.status == "matched"
        else None
    )
    candidate_customer_ids = (
        [match.customer_id for match in customer_resolution.matches]
        if customer_resolution is not None
        and customer_resolution.status == "multiple_matches"
        else ([customer_id] if customer_id is not None else [])
    )
    customer_creation_confirmation = (
        customer_resolution is not None
        and customer_resolution.status == "not_found"
        and extraction.amount is not None
        and not extraction.amount_ambiguous
    )
    pending_id, expires_at = _create_pending_entry(
        extraction,
        customer_id,
        candidate_customer_ids,
        (
            "customer_creation_confirmation"
            if customer_creation_confirmation
            else "transaction_confirmation"
        ),
    )
    details = _transaction_details(extraction)

    if extraction.amount_ambiguous or extraction.amount is None:
        return {
            "status": "clarification_required",
            "intent": extraction.intent,
            "pending_id": pending_id,
            "expires_at": expires_at,
            "question": "What amount should I record?",
            "missing_field": "amount",
            "transaction": details,
        }

    if customer_resolution is None:
        return {
            "status": "clarification_required",
            "intent": extraction.intent,
            "pending_id": pending_id,
            "expires_at": expires_at,
            "question": "Which customer is this transaction for?",
            "missing_field": "customer",
            "transaction": details,
        }

    if customer_resolution.status == "multiple_matches":
        return {
            "status": "clarification_required",
            "intent": extraction.intent,
            "pending_id": pending_id,
            "expires_at": expires_at,
            "question": "Which customer did you mean?",
            "matches": [
                match.model_dump(mode="json")
                for match in customer_resolution.matches
            ],
            "transaction": details,
        }

    if customer_resolution.status == "not_found":
        return _customer_not_found(extraction, pending_id, expires_at)

    return {
        "status": "confirmation_required",
        "intent": extraction.intent,
        "pending_id": pending_id,
        "expires_at": expires_at,
        "customer": customer_resolution.matches[0].model_dump(mode="json"),
        "transaction": details,
    }
