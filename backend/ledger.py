from contextlib import closing
from decimal import Decimal
import json
import sqlite3
from typing import Any

from .database import get_connection
from .errors import ArchivedCustomerError, SimilarCustomerConflict
from .models import CustomerCreate, CustomerUpdate, TransactionCreate
from .money import (
    ist_day_utc_bounds,
    paise_to_rupees,
    resolve_transaction_timestamp,
    rupees_to_paise,
    utc_now_iso,
)
from .resolver import (
    find_similar_customers,
    normalize_customer_name,
    normalize_storage_name,
)
from rapidfuzz import fuzz


def _validate_positive_integer(value: int, field_name: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{field_name} must be a positive integer")


def _require_customer(
    connection: sqlite3.Connection,
    customer_id: int,
    *,
    require_active: bool = False,
) -> tuple[int, str, int]:
    row = connection.execute(
        "SELECT id, name, is_active FROM customers WHERE id = ?", (customer_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown customer ID: {customer_id}")
    if require_active and int(row[2]) != 1:
        raise ArchivedCustomerError(f"Customer ID {customer_id} is archived")
    return (int(row[0]), str(row[1]), int(row[2]))


def _parse_items_json(raw: str | None) -> list[Any] | None:
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else None
    except json.JSONDecodeError:
        return None


def _transaction_dict_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": int(row[0]),
        "customer_id": int(row[1]),
        "transaction_type": row[2],
        "amount": paise_to_rupees(int(row[3])),
        "description": row[4],
        "items": _parse_items_json(row[5]),
        "order_id": int(row[6]) if row[6] is not None else None,
        "billing_kind": row[7],
        "created_at": row[8],
        "transaction_date": row[8],
        "is_voided": int(row[9]),
        "voided_at": row[10],
        "void_reason": row[11],
    }


def _customer_dict_from_row(row: tuple[Any, ...], balance_paise: int) -> dict[str, Any]:
    return {
        "id": int(row[0]),
        "name": row[1],
        "phone": row[2],
        "notes": row[3],
        "is_active": bool(row[4]),
        "archived_at": row[5],
        "created_at": row[6],
        "updated_at": row[7],
        "balance": paise_to_rupees(balance_paise),
    }


def _add_customer_on_connection(
    connection: sqlite3.Connection,
    name: str,
    phone: str | None = None,
    notes: str | None = None,
) -> int:
    validated = CustomerCreate(name=name, phone=phone, notes=notes, confirm_similar=True)
    normalized_name = normalize_storage_name(validated.name)
    now_iso = utc_now_iso()
    try:
        cursor = connection.execute(
            """
            INSERT INTO customers (
                name, normalized_name, phone, notes, is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 1, ?, ?)
            """,
            (
                validated.name,
                normalized_name,
                validated.phone,
                validated.notes,
                now_iso,
                now_iso,
            ),
        )
    except sqlite3.IntegrityError as error:
        existing = connection.execute(
            "SELECT 1 FROM customers WHERE normalized_name = ?",
            (normalized_name,),
        ).fetchone()
        if existing is not None:
            raise ValueError(
                f"Customer already exists: {normalized_name}"
            ) from error
        raise
    return int(cursor.lastrowid)


def _add_transaction_on_connection(
    connection: sqlite3.Connection,
    customer_id: int,
    amount: int | Decimal | str,
    transaction_type: str,
    description: str | None,
    transaction_date: str | None = None,
) -> int:
    _validate_positive_integer(customer_id, "customer_id")
    transaction = TransactionCreate(
        customer_id=customer_id,
        transaction_type=transaction_type,
        amount=amount,
        description=description,
        transaction_date=transaction_date,
    )
    amount_paise = rupees_to_paise(transaction.amount, allow_zero=False)
    _require_customer(connection, transaction.customer_id, require_active=True)
    recorded_at = resolve_transaction_timestamp(transaction.transaction_date)
    cleaned_description = (
        transaction.description.strip()
        if isinstance(transaction.description, str) and transaction.description.strip()
        else None
    )
    cursor = connection.execute(
        """
        INSERT INTO transactions (
            customer_id, transaction_type, amount_paise, description, created_at
        )
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            transaction.customer_id,
            transaction.transaction_type,
            amount_paise,
            cleaned_description,
            recorded_at,
        ),
    )
    return int(cursor.lastrowid)


def _add_transaction(
    customer_id: int,
    amount: int | Decimal | str,
    transaction_type: str,
    description: str | None,
    transaction_date: str | None = None,
) -> int:
    with closing(get_connection()) as connection, connection:
        if transaction_date is None:
            return _add_transaction_on_connection(
                connection,
                customer_id,
                amount,
                transaction_type,
                description,
            )
        return _add_transaction_on_connection(
            connection,
            customer_id,
            amount,
            transaction_type,
            description,
            transaction_date=transaction_date,
        )


def add_customer(
    name: str,
    phone: str | None = None,
    notes: str | None = None,
) -> int:
    with closing(get_connection()) as connection, connection:
        return _add_customer_on_connection(connection, name, phone=phone, notes=notes)


def create_customer_with_review(
    name: str,
    phone: str | None = None,
    notes: str | None = None,
    confirm_similar: bool = False,
) -> dict[str, Any]:
    validated = CustomerCreate(
        name=name, phone=phone, notes=notes, confirm_similar=confirm_similar
    )
    normalized_name = normalize_storage_name(validated.name)
    with closing(get_connection()) as connection, connection:
        existing = connection.execute(
            "SELECT 1 FROM customers WHERE normalized_name = ?",
            (normalized_name,),
        ).fetchone()
        if existing is not None:
            raise ValueError(f"Customer already exists: {normalized_name}")

        similar = find_similar_customers(connection, validated.name)
        if similar and not validated.confirm_similar:
            raise SimilarCustomerConflict(similar)

        customer_id = _add_customer_on_connection(
            connection,
            validated.name,
            phone=validated.phone,
            notes=validated.notes,
        )
        customer = _get_customer_on_connection(connection, customer_id)
        return {
            "status": "created",
            "customer": customer,
            "similar_customers": similar,
        }


def update_customer(
    customer_id: int,
    update: CustomerUpdate,
) -> dict[str, Any]:
    _validate_positive_integer(customer_id, "customer_id")
    fields = update.model_fields_set
    with closing(get_connection()) as connection, connection:
        row = connection.execute(
            """
            SELECT id, name, normalized_name, phone, notes, is_active,
                   archived_at, created_at, updated_at
            FROM customers
            WHERE id = ?
            """,
            (customer_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown customer ID: {customer_id}")

        new_name = update.name if "name" in fields and update.name is not None else row[1]
        new_normalized = normalize_storage_name(new_name)
        similar: list[dict[str, Any]] = []
        if "name" in fields and update.name is not None:
            conflict = connection.execute(
                "SELECT 1 FROM customers WHERE normalized_name = ? AND id != ?",
                (new_normalized, customer_id),
            ).fetchone()
            if conflict is not None:
                raise ValueError(f"Customer already exists: {new_normalized}")
            similar = find_similar_customers(
                connection, new_name, exclude_customer_id=customer_id
            )
            if similar and not update.confirm_similar:
                raise SimilarCustomerConflict(similar)

        new_phone = update.phone if "phone" in fields else row[3]
        new_notes = update.notes if "notes" in fields else row[4]
        was_active = int(row[5])
        if "is_active" in fields and update.is_active is not None:
            new_is_active = 1 if update.is_active else 0
            if new_is_active == 0 and was_active == 1:
                new_archived_at = utc_now_iso()
            elif new_is_active == 1:
                new_archived_at = None
            else:
                new_archived_at = row[6]
        else:
            new_is_active = was_active
            new_archived_at = row[6]

        now_iso = utc_now_iso()
        connection.execute(
            """
            UPDATE customers
            SET name = ?,
                normalized_name = ?,
                phone = ?,
                notes = ?,
                is_active = ?,
                archived_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                new_name,
                new_normalized,
                new_phone,
                new_notes,
                new_is_active,
                new_archived_at,
                now_iso,
                customer_id,
            ),
        )
        customer = _get_customer_on_connection(connection, customer_id)
        if similar:
            customer["similar_customers"] = similar
        return customer


def add_credit(
    customer_id: int,
    amount: int | Decimal | str,
    description: str | None = None,
    transaction_date: str | None = None,
) -> int:
    return _add_transaction(
        customer_id,
        amount,
        "credit",
        description,
        transaction_date=transaction_date,
    )


def add_payment(
    customer_id: int,
    amount: int | Decimal | str,
    description: str | None = None,
    transaction_date: str | None = None,
) -> int:
    return _add_transaction(
        customer_id,
        amount,
        "payment",
        description,
        transaction_date=transaction_date,
    )


def get_transaction(transaction_id: int) -> dict[str, Any]:
    _validate_positive_integer(transaction_id, "transaction_id")
    with closing(get_connection()) as connection:
        row = connection.execute(
            """
            SELECT id, customer_id, transaction_type, amount_paise, description,
                   items_json, order_id, billing_kind, created_at, is_voided,
                   voided_at, void_reason
            FROM transactions
            WHERE id = ?
            """,
            (transaction_id,),
        ).fetchone()
    if row is None:
        raise ValueError(f"Unknown transaction ID: {transaction_id}")
    return _transaction_dict_from_row(row)


def _get_balance_paise_on_connection(
    connection: sqlite3.Connection,
    customer_id: int,
) -> int:
    _validate_positive_integer(customer_id, "customer_id")
    _require_customer(connection, customer_id)
    row = connection.execute(
        """
        SELECT COALESCE(
            SUM(
                CASE transaction_type
                    WHEN 'credit' THEN amount_paise
                    WHEN 'payment' THEN -amount_paise
                END
            ),
            0
        )
        FROM transactions
        WHERE customer_id = ? AND is_voided = 0
        """,
        (customer_id,),
    ).fetchone()
    return int(row[0])


def _get_balance_on_connection(
    connection: sqlite3.Connection,
    customer_id: int,
) -> int | float:
    return paise_to_rupees(_get_balance_paise_on_connection(connection, customer_id))


def _get_customer_on_connection(
    connection: sqlite3.Connection,
    customer_id: int,
) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT id, name, phone, notes, is_active, archived_at, created_at, updated_at
        FROM customers
        WHERE id = ?
        """,
        (customer_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown customer ID: {customer_id}")
    balance_paise = _get_balance_paise_on_connection(connection, customer_id)
    return _customer_dict_from_row(row, balance_paise)


def get_customer(customer_id: int) -> dict[str, Any]:
    _validate_positive_integer(customer_id, "customer_id")
    with closing(get_connection()) as connection:
        return _get_customer_on_connection(connection, customer_id)


def check_customer_duplicate(
    name: str,
    *,
    exclude_customer_id: int | None = None,
) -> dict[str, Any]:
    """Check whether a customer name has an exact duplicate or similar existing matches."""
    trimmed = name.strip()
    if not trimmed:
        raise ValueError("Customer name must not be blank")
    normalized = normalize_storage_name(trimmed)
    with closing(get_connection()) as connection:
        if exclude_customer_id is not None:
            exact_row = connection.execute(
                """
                SELECT id, name, phone, notes, is_active, archived_at, created_at, updated_at
                FROM customers
                WHERE normalized_name = ? AND id != ?
                """,
                (normalized, exclude_customer_id),
            ).fetchone()
        else:
            exact_row = connection.execute(
                """
                SELECT id, name, phone, notes, is_active, archived_at, created_at, updated_at
                FROM customers
                WHERE normalized_name = ?
                """,
                (normalized,),
            ).fetchone()

        exact_match = (
            _customer_dict_from_row(
                exact_row,
                _get_balance_paise_on_connection(connection, int(exact_row[0])),
            )
            if exact_row is not None
            else None
        )
        similar = find_similar_customers(
            connection,
            trimmed,
            exclude_customer_id=exclude_customer_id,
        )
    return {
        "normalized_name": normalized,
        "exact_match": exact_match,
        "similar_customers": similar,
    }


def list_customers(
    include_archived: bool = False,
    search: str | None = None,
) -> list[dict[str, Any]]:
    where_clause = "" if include_archived else "WHERE c.is_active = 1"
    with closing(get_connection()) as connection:
        rows = connection.execute(
            f"""
            SELECT
                c.id,
                c.name,
                c.phone,
                c.notes,
                c.is_active,
                c.archived_at,
                c.created_at,
                c.updated_at,
                COALESCE(
                    SUM(
                        CASE
                            WHEN t.id IS NOT NULL AND t.is_voided = 0 THEN
                                CASE t.transaction_type
                                    WHEN 'credit' THEN t.amount_paise
                                    WHEN 'payment' THEN -t.amount_paise
                                END
                            ELSE 0
                        END
                    ),
                    0
                ) AS balance_paise
            FROM customers c
            LEFT JOIN transactions t ON t.customer_id = c.id
            {where_clause}
            GROUP BY c.id, c.name, c.phone, c.notes, c.is_active, c.archived_at, c.created_at, c.updated_at
            ORDER BY c.id ASC
            """
        ).fetchall()
    customers = [
        _customer_dict_from_row(row[:8], int(row[8]))
        for row in rows
    ]
    cleaned_search = search.strip() if isinstance(search, str) else ""
    if not cleaned_search:
        return customers

    q_lower = normalize_storage_name(cleaned_search)
    q_base = normalize_customer_name(cleaned_search)
    direct_matches: list[dict[str, Any]] = []
    fuzzy_matches: list[tuple[float, dict[str, Any]]] = []
    for customer in customers:
        haystack = " ".join(
            part
            for part in (
                customer.get("name") or "",
                customer.get("phone") or "",
                customer.get("notes") or "",
            )
            if part
        )
        if q_lower in normalize_storage_name(haystack):
            direct_matches.append(customer)
        elif q_base:
            score = float(fuzz.ratio(q_base, normalize_customer_name(customer["name"])))
            if score >= 75.0:
                fuzzy_matches.append((score, customer))
    fuzzy_matches.sort(key=lambda item: (-item[0], item[1]["id"]))
    return direct_matches + [item[1] for item in fuzzy_matches]


def get_balance(customer_id: int) -> int | float:
    with closing(get_connection()) as connection, connection:
        return _get_balance_on_connection(connection, customer_id)


def get_customer_ledger(customer_id: int) -> list[dict[str, Any]]:
    _validate_positive_integer(customer_id, "customer_id")
    with closing(get_connection()) as connection, connection:
        _require_customer(connection, customer_id)
        rows = connection.execute(
            """
            SELECT id, customer_id, transaction_type, amount_paise, description,
                   items_json, order_id, billing_kind, created_at, is_voided,
                   voided_at, void_reason
            FROM transactions
            WHERE customer_id = ?
            ORDER BY id ASC
            """,
            (customer_id,),
        ).fetchall()
        return [_transaction_dict_from_row(row) for row in rows]


def _get_latest_active_transaction_on_connection(
    connection: sqlite3.Connection,
    customer_id: int,
) -> dict[str, Any] | None:
    _validate_positive_integer(customer_id, "customer_id")
    _require_customer(connection, customer_id)
    row = connection.execute(
        """
        SELECT id, customer_id, transaction_type, amount_paise, description,
               items_json, order_id, billing_kind, created_at, is_voided,
               voided_at, void_reason
        FROM transactions
        WHERE customer_id = ? AND is_voided = 0
        ORDER BY id DESC
        LIMIT 1
        """,
        (customer_id,),
    ).fetchone()
    if row is None:
        return None
    return _transaction_dict_from_row(row)


def _void_last_on_connection(
    connection: sqlite3.Connection,
    customer_id: int,
    void_reason: str | None = None,
    expected_transaction_id: int | None = None,
) -> int:
    latest = _get_latest_active_transaction_on_connection(connection, customer_id)
    if latest is None:
        raise ValueError(f"No non-voided transactions for customer ID: {customer_id}")

    transaction_id = int(latest["id"])
    if expected_transaction_id is not None and transaction_id != expected_transaction_id:
        raise ValueError(
            f"Latest active transaction ({transaction_id}) does not match expected ID ({expected_transaction_id})"
        )
    now_iso = utc_now_iso()
    cleaned_reason = (
        void_reason.strip()
        if isinstance(void_reason, str) and void_reason.strip()
        else "Voided last transaction"
    )
    cursor = connection.execute(
        """
        UPDATE transactions
        SET is_voided = 1,
            voided_at = ?,
            void_reason = ?
        WHERE id = ? AND is_voided = 0
        """,
        (now_iso, cleaned_reason, transaction_id),
    )
    if cursor.rowcount != 1:
        raise ValueError(f"Transaction {transaction_id} was already voided")
    order_id = latest.get("order_id")
    if order_id is not None:
        connection.execute(
            """
            UPDATE orders
            SET billing_status = 'billing_voided',
                updated_at = ?
            WHERE id = ?
              AND latest_transaction_id = ?
              AND billing_status IN ('billed', 'rebilled')
            """,
            (now_iso, int(order_id), transaction_id),
        )
        connection.execute(
            """
            INSERT INTO order_billing_events (
                order_id, transaction_id, event_type, reason, created_at
            )
            VALUES (?, ?, 'billing_voided', ?, ?)
            """,
            (int(order_id), transaction_id, cleaned_reason, now_iso),
        )
    return transaction_id


def void_last(
    customer_id: int,
    void_reason: str | None = None,
    expected_transaction_id: int | None = None,
) -> int:
    _validate_positive_integer(customer_id, "customer_id")
    if expected_transaction_id is not None:
        _validate_positive_integer(expected_transaction_id, "expected_transaction_id")
    with closing(get_connection()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        return _void_last_on_connection(
            connection,
            customer_id,
            void_reason=void_reason,
            expected_transaction_id=expected_transaction_id,
        )


def daily_summary() -> dict[str, int | float]:
    start_utc, end_utc = ist_day_utc_bounds()
    with closing(get_connection()) as connection, connection:
        row = connection.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN transaction_type = 'credit' THEN amount_paise ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN transaction_type = 'payment' THEN amount_paise ELSE 0 END), 0),
                COUNT(*)
            FROM transactions
            WHERE is_voided = 0
              AND datetime(created_at) >= datetime(?)
              AND datetime(created_at) < datetime(?)
            """,
            (start_utc, end_utc),
        ).fetchone()
        return {
            "total_credits": paise_to_rupees(int(row[0])),
            "total_payments": paise_to_rupees(int(row[1])),
            "transaction_count": int(row[2]),
        }
