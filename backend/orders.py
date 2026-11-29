from datetime import datetime, timedelta
import json
import sqlite3
from typing import Any

from . import ledger
from .database import db_session
from .errors import OrderConflictError
from .intents import VoiceIntent
from .models import CommandExtraction, OrderCreate, OrderItemInput, OrderUpdate
from .money import (
    IST_TIMEZONE,
    calculate_line_total_paise,
    calculate_order_total_paise,
    normalize_quantity_text,
    paise_to_rupees,
    resolve_relative_date,
    utc_now_iso,
)


ORDER_STATUS_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"pending", "packed", "ready", "delivered", "cancelled"},
    "pending": {"packed", "ready", "delivered", "cancelled"},
    "packed": {"ready", "delivered", "cancelled"},
    "ready": {"delivered", "cancelled"},
    "delivered": {"cancelled"},
    "cancelled": set(),
}


def _prepare_order_items(
    items: list[OrderItemInput],
) -> tuple[list[dict[str, Any]], int | None]:
    if not items:
        raise OrderConflictError("order_empty", "An order must contain at least one item")
    prepared: list[dict[str, Any]] = []
    for item in items:
        quantity_text = normalize_quantity_text(item.quantity)
        unit_price_paise = item.unit_price
        line_total_paise = calculate_line_total_paise(quantity_text, unit_price_paise)
        prepared.append(
            {
                "item_name": item.item_name,
                "quantity": quantity_text,
                "unit": item.unit.strip() if isinstance(item.unit, str) and item.unit.strip() else None,
                "unit_price_paise": unit_price_paise,
                "line_total_paise": line_total_paise,
            }
        )
    total_amount_paise = calculate_order_total_paise(prepared)
    return prepared, total_amount_paise


def _insert_order_items(
    connection: sqlite3.Connection,
    order_id: int,
    prepared_items: list[dict[str, Any]],
) -> None:
    connection.executemany(
        """
        INSERT INTO order_items (
            order_id, item_name, quantity, unit, unit_price_paise, line_total_paise
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        [
            (
                order_id,
                item["item_name"],
                item["quantity"],
                item["unit"],
                item["unit_price_paise"],
                item["line_total_paise"],
            )
            for item in prepared_items
        ],
    )


def _fetch_order_items_on_connection(
    connection: sqlite3.Connection,
    order_id: int,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT id, order_id, item_name, quantity, unit, unit_price_paise,
               line_total_paise
        FROM order_items
        WHERE order_id = ?
        ORDER BY id ASC
        """,
        (order_id,),
    ).fetchall()
    return [
        {
            "id": int(row[0]),
            "order_id": int(row[1]),
            "item_name": row[2],
            "quantity": row[3],
            "unit": row[4],
            "unit_price": paise_to_rupees(int(row[5])) if row[5] is not None else None,
            "line_total": paise_to_rupees(int(row[6])) if row[6] is not None else None,
        }
        for row in rows
    ]


def _fetch_billing_events_on_connection(
    connection: sqlite3.Connection,
    order_id: int,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT id, order_id, transaction_id, event_type, reason, created_at
        FROM order_billing_events
        WHERE order_id = ?
        ORDER BY id ASC
        """,
        (order_id,),
    ).fetchall()
    return [
        {
            "id": int(row[0]),
            "order_id": int(row[1]),
            "transaction_id": int(row[2]),
            "event_type": row[3],
            "reason": row[4],
            "created_at": row[5],
        }
        for row in rows
    ]


def _order_dict_from_row(
    connection: sqlite3.Connection,
    row: tuple[Any, ...],
    *,
    include_details: bool = True,
) -> dict[str, Any]:
    order_id = int(row[0])
    result: dict[str, Any] = {
        "id": order_id,
        "order_number": row[1],
        "customer_id": int(row[2]) if row[2] is not None else None,
        "customer_name": row[3],
        "customer_phone": row[13] if len(row) > 13 else None,
        "is_registered_customer": row[2] is not None,
        "status": row[4],
        "billing_status": row[5],
        "total_amount": paise_to_rupees(int(row[6])) if row[6] is not None else None,
        "billed_transaction_id": int(row[7]) if row[7] is not None else None,
        "latest_transaction_id": int(row[8]) if row[8] is not None else None,
        "notes": row[9],
        "special_instructions": row[14] if len(row) > 14 else None,
        "order_date": row[15] if len(row) > 15 else None,
        "required_date": row[12] if len(row) > 12 else None,
        "created_at": row[10],
        "updated_at": row[11],
    }
    if include_details:
        result["items"] = _fetch_order_items_on_connection(connection, order_id)
        result["billing_events"] = _fetch_billing_events_on_connection(connection, order_id)
    return result


def _get_order_row(
    connection: sqlite3.Connection,
    order_id: int,
) -> tuple[Any, ...]:
    ledger._validate_positive_integer(order_id, "order_id")
    row = connection.execute(
        """
        SELECT o.id, o.order_number, o.customer_id,
               COALESCE(c.name, o.guest_customer_name), o.status, o.billing_status,
               o.total_amount_paise, o.billed_transaction_id, o.latest_transaction_id,
               o.notes, o.created_at, o.updated_at, o.required_date,
               COALESCE(c.phone, o.guest_customer_phone), o.special_instructions, o.order_date
        FROM orders o
        LEFT JOIN customers c ON c.id = o.customer_id
        WHERE o.id = ?
        """,
        (order_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown order ID: {order_id}")
    return row


def _items_snapshot_json(items: list[dict[str, Any]]) -> str:
    return json.dumps(
        [
            {
                "name": item["item_name"],
                "quantity": item["quantity"],
                "unit": item["unit"],
                "unit_price": item["unit_price"],
                "line_total": item["line_total"],
            }
            for item in items
        ],
        ensure_ascii=False,
    )


def create_order(payload: OrderCreate) -> dict[str, Any]:
    prepared_items, total_amount_paise = _prepare_order_items(payload.items)
    initial_status = "pending" if payload.confirm else "draft"
    now_iso = utc_now_iso()
    order_date = payload.order_date or datetime.now(IST_TIMEZONE).date().isoformat()
    with db_session(immediate=True) as connection:
        guest_name: str | None = None
        guest_phone: str | None = None
        if payload.customer_id is not None:
            ledger._require_customer(connection, payload.customer_id, require_active=True)
        else:
            guest_name = payload.customer_name
            guest_phone = payload.customer_phone
        next_num = int(
            connection.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM orders").fetchone()[0]
        )
        order_number = f"ORD-{next_num:04d}"
        cursor = connection.execute(
            """
            INSERT INTO orders (
                order_number, customer_id, guest_customer_name, guest_customer_phone,
                status, billing_status, total_amount_paise, notes, special_instructions,
                order_date, required_date, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'unbilled', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_number,
                payload.customer_id,
                guest_name,
                guest_phone,
                initial_status,
                total_amount_paise,
                payload.notes,
                payload.special_instructions,
                order_date,
                payload.required_date,
                now_iso,
                now_iso,
            ),
        )
        order_id = int(cursor.lastrowid)
        _insert_order_items(connection, order_id, prepared_items)
        row = _get_order_row(connection, order_id)
        return _order_dict_from_row(connection, row)


def create_order_from_command(
    command: CommandExtraction,
    customer_id: int | None,
    *,
    guest_customer_name: str | None = None,
    guest_customer_phone: str | None = None,
    reference_dt: datetime | None = None,
) -> dict[str, Any]:
    """Create a flexible customer order from a CREATE_ORDER CommandExtraction."""
    if command.intent is not VoiceIntent.CREATE_ORDER:
        raise ValueError("command intent must be CREATE_ORDER")
    if not command.items:
        raise OrderConflictError("order_empty", "An order must contain at least one item")

    order_items: list[OrderItemInput] = []
    for item in command.items:
        if item.quantity is None:
            raise ValueError(f"Quantity is required for order item: {item.name}")
        qty = (
            int(item.quantity)
            if float(item.quantity).is_integer()
            else str(item.quantity)
        )
        order_items.append(
            OrderItemInput(
                item_name=item.name,
                quantity=qty,
                unit=item.unit,
                unit_price=None,
            )
        )

    required_date = command.resolve_required_date(reference=reference_dt)
    order_date = (
        resolve_relative_date(command.transaction_date, reference=reference_dt)
        if command.transaction_date
        else (reference_dt.astimezone(IST_TIMEZONE).date().isoformat() if reference_dt else datetime.now(IST_TIMEZONE).date().isoformat())
    )
    special_instructions = (
        command.special_instructions
        if command.special_instructions
        else command.description
    )
    notes = command.notes

    return create_order(
        OrderCreate(
            customer_id=customer_id,
            customer_name=guest_customer_name,
            customer_phone=guest_customer_phone,
            items=order_items,
            order_date=order_date,
            required_date=required_date,
            notes=notes,
            special_instructions=special_instructions,
            confirm=True,
        )
    )


def get_order(order_id: int) -> dict[str, Any]:
    ledger._validate_positive_integer(order_id, "order_id")
    with db_session(write=False) as connection:
        row = _get_order_row(connection, order_id)
        return _order_dict_from_row(connection, row)


def list_orders(
    customer_id: int | None = None,
    status: str | None = None,
    required_date: str | None = None,
    scope: str | None = None,
    q: str | None = None,
    *,
    reference_dt: datetime | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    order_by_sql = "o.id DESC"
    today_date = (
        reference_dt.astimezone(IST_TIMEZONE).date()
        if reference_dt is not None
        else datetime.now(IST_TIMEZONE).date()
    )

    if customer_id is not None:
        ledger._validate_positive_integer(customer_id, "customer_id")
        clauses.append("o.customer_id = ?")
        params.append(customer_id)
    if status is not None and status.strip():
        normalized_status = status.strip().lower()
        if normalized_status not in ORDER_STATUS_TRANSITIONS:
            raise ValueError("Invalid order status filter")
        clauses.append("o.status = ?")
        params.append(normalized_status)
    if required_date is not None and required_date.strip():
        resolved_date = resolve_relative_date(
            required_date.strip(),
            reference=reference_dt,
        )
        clauses.append("o.required_date = ?")
        params.append(resolved_date)
    if scope is not None and scope.strip():
        normalized_scope = scope.strip().lower()
        if normalized_scope == "today":
            clauses.append("o.required_date = ?")
            params.append(today_date.isoformat())
        elif normalized_scope == "tomorrow":
            clauses.append("o.required_date = ?")
            params.append((today_date + timedelta(days=1)).isoformat())
        elif normalized_scope == "upcoming":
            clauses.append(
                "o.required_date IS NOT NULL AND o.required_date >= ? AND o.status NOT IN ('delivered', 'cancelled')"
            )
            params.append(today_date.isoformat())
            order_by_sql = "o.required_date ASC, o.id DESC"
        else:
            raise ValueError("scope must be today, tomorrow, or upcoming")
    if q is not None and q.strip():
        pattern = f"%{q.strip().casefold()}%"
        clauses.append("(LOWER(COALESCE(c.name, o.guest_customer_name)) LIKE ? OR LOWER(o.order_number) LIKE ?)")
        params.extend([pattern, pattern])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(write=False) as connection:
        rows = connection.execute(
            f"""
            SELECT o.id, o.order_number, o.customer_id,
                   COALESCE(c.name, o.guest_customer_name), o.status, o.billing_status,
                   o.total_amount_paise, o.billed_transaction_id, o.latest_transaction_id,
                   o.notes, o.created_at, o.updated_at, o.required_date,
                   COALESCE(c.phone, o.guest_customer_phone), o.special_instructions, o.order_date
            FROM orders o
            LEFT JOIN customers c ON c.id = o.customer_id
            {where_sql}
            ORDER BY {order_by_sql}
            """,
            params,
        ).fetchall()
        return [_order_dict_from_row(connection, row) for row in rows]


def update_order(order_id: int, update: OrderUpdate) -> dict[str, Any]:
    ledger._validate_positive_integer(order_id, "order_id")
    fields = update.model_fields_set
    now_iso = utc_now_iso()
    with db_session(immediate=True) as connection:
        row = _get_order_row(connection, order_id)
        current_status = row[4]
        billing_status = row[5]
        total_amount_paise = row[6]
        notes = row[9]
        required_date = row[12] if len(row) > 12 else None
        special_instructions = row[14] if len(row) > 14 else None
        order_date = row[15] if len(row) > 15 else None

        if current_status == "cancelled":
            raise OrderConflictError(
                "order_cancelled", "Cancelled orders cannot be modified"
            )

        if "items" in fields:
            if update.items is None:
                raise OrderConflictError("order_empty", "items must not be null")
            if billing_status in ("billed", "rebilled"):
                raise OrderConflictError(
                    "order_already_billed",
                    "Void linked billing before editing order items",
                )
            prepared_items, total_amount_paise = _prepare_order_items(update.items)
            connection.execute("DELETE FROM order_items WHERE order_id = ?", (order_id,))
            _insert_order_items(connection, order_id, prepared_items)

        if "notes" in fields:
            notes = update.notes
        if "special_instructions" in fields:
            special_instructions = update.special_instructions
        if "order_date" in fields:
            order_date = update.order_date
        if "required_date" in fields:
            required_date = update.required_date

        next_status = current_status
        if "status" in fields and update.status is not None and update.status != current_status:
            allowed = ORDER_STATUS_TRANSITIONS.get(current_status, set())
            if update.status not in allowed:
                raise OrderConflictError(
                    "invalid_status_transition",
                    f"Cannot transition order from '{current_status}' to '{update.status}'",
                )
            if update.status == "cancelled":
                active_tx = connection.execute(
                    """
                    SELECT id FROM transactions
                    WHERE order_id = ? AND is_voided = 0
                    LIMIT 1
                    """,
                    (order_id,),
                ).fetchone()
                if billing_status in ("billed", "rebilled") or active_tx is not None:
                    raise OrderConflictError(
                        "order_billing_active",
                        "Void the linked credit transaction before cancelling this billed order",
                    )
            else:
                item_count = int(
                    connection.execute(
                        "SELECT COUNT(*) FROM order_items WHERE order_id = ?",
                        (order_id,),
                    ).fetchone()[0]
                )
                if item_count < 1:
                    raise OrderConflictError(
                        "order_empty",
                        "An order must have at least one item before progression",
                    )
            next_status = update.status

        connection.execute(
            """
            UPDATE orders
            SET status = ?,
                total_amount_paise = ?,
                notes = ?,
                special_instructions = ?,
                order_date = ?,
                required_date = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                next_status,
                total_amount_paise,
                notes,
                special_instructions,
                order_date,
                required_date,
                now_iso,
                order_id,
            ),
        )
        updated_row = _get_order_row(connection, order_id)
        return _order_dict_from_row(connection, updated_row)


def cancel_order(order_id: int) -> dict[str, Any]:
    return update_order(order_id, OrderUpdate(status="cancelled"))


def delete_order(order_id: int) -> dict[str, Any]:
    """Delete an unbilled order and its items permanently from the database."""
    ledger._validate_positive_integer(order_id, "order_id")
    with db_session(immediate=True) as connection:
        row = _get_order_row(connection, order_id)
        billing_status = row[5]
        has_tx = connection.execute(
            "SELECT 1 FROM transactions WHERE order_id = ? LIMIT 1",
            (order_id,),
        ).fetchone()
        if billing_status != "unbilled" or has_tx is not None:
            raise OrderConflictError(
                "order_has_billing_history",
                "Orders with billing transactions cannot be deleted from the ledger",
            )
        connection.execute("DELETE FROM order_items WHERE order_id = ?", (order_id,))
        connection.execute("DELETE FROM orders WHERE id = ?", (order_id,))
    return {"deleted_order_id": order_id}


def bill_order(order_id: int, description: str | None = None) -> dict[str, Any]:
    ledger._validate_positive_integer(order_id, "order_id")
    now_iso = utc_now_iso()
    with db_session(immediate=True) as connection:
        row = _get_order_row(connection, order_id)
        if row[2] is None:
            raise OrderConflictError(
                "customer_required",
                "Register or link a customer before billing this order to ledger",
            )
        customer_id = int(row[2])
        order_status = row[4]
        billing_status = row[5]
        total_amount_paise = row[6]
        billed_tx_id = row[7]

        if order_status == "cancelled":
            raise OrderConflictError(
                "order_cancelled", "Cancelled orders cannot be billed"
            )
        if billing_status in ("billed", "rebilled"):
            raise OrderConflictError(
                "order_already_billed", "Order already has an active credit transaction"
            )
        if billing_status == "billing_voided" or billed_tx_id is not None:
            raise OrderConflictError(
                "rebill_required",
                "Order was previously billed and voided; use explicit rebill with a reason",
            )

        ledger._require_customer(connection, customer_id, require_active=True)
        items = _fetch_order_items_on_connection(connection, order_id)
        if not items:
            raise OrderConflictError(
                "order_empty", "Cannot bill an order with no items"
            )
        if total_amount_paise is None or int(total_amount_paise) <= 0:
            raise OrderConflictError(
                "order_total_missing",
                "All order items must be priced with a positive total before billing",
            )

        tx_description = (
            description.strip()
            if isinstance(description, str) and description.strip()
            else f"Order #{order_id}"
        )
        tx_cursor = connection.execute(
            """
            INSERT INTO transactions (
                customer_id, transaction_type, amount_paise, description,
                items_json, order_id, billing_kind, created_at
            )
            VALUES (?, 'credit', ?, ?, ?, ?, 'original', ?)
            """,
            (
                customer_id,
                int(total_amount_paise),
                tx_description,
                _items_snapshot_json(items),
                order_id,
                now_iso,
            ),
        )
        transaction_id = int(tx_cursor.lastrowid)
        connection.execute(
            """
            UPDATE orders
            SET billing_status = 'billed',
                billed_transaction_id = ?,
                latest_transaction_id = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (transaction_id, transaction_id, now_iso, order_id),
        )
        connection.execute(
            """
            INSERT INTO order_billing_events (
                order_id, transaction_id, event_type, reason, created_at
            )
            VALUES (?, ?, 'billed', ?, ?)
            """,
            (order_id, transaction_id, "Initial order billing", now_iso),
        )
        updated_row = _get_order_row(connection, order_id)
        return {
            "order": _order_dict_from_row(connection, updated_row),
            "transaction": ledger._transaction_dict_from_row(
                connection.execute(
                    """
                    SELECT id, customer_id, transaction_type, amount_paise, description,
                           items_json, order_id, billing_kind, created_at, is_voided,
                           voided_at, void_reason
                    FROM transactions
                    WHERE id = ?
                    """,
                    (transaction_id,),
                ).fetchone()
            ),
        }


def void_order_billing(
    order_id: int, reason: str | None = None
) -> dict[str, Any]:
    ledger._validate_positive_integer(order_id, "order_id")
    now_iso = utc_now_iso()
    cleaned_reason = (
        reason.strip()
        if isinstance(reason, str) and reason.strip()
        else "Order billing voided"
    )
    with db_session(immediate=True) as connection:
        row = _get_order_row(connection, order_id)
        billing_status = row[5]
        latest_tx_id = row[8]
        if billing_status not in ("billed", "rebilled") or latest_tx_id is None:
            raise OrderConflictError(
                "order_not_billed", "Order does not have an active billed transaction"
            )

        tx_row = connection.execute(
            "SELECT id, is_voided FROM transactions WHERE id = ? AND order_id = ?",
            (int(latest_tx_id), order_id),
        ).fetchone()
        if tx_row is None or int(tx_row[1]) == 1:
            raise OrderConflictError(
                "order_not_billed", "Linked order transaction is already voided"
            )

        connection.execute(
            """
            UPDATE transactions
            SET is_voided = 1,
                voided_at = ?,
                void_reason = ?
            WHERE id = ?
            """,
            (now_iso, cleaned_reason, int(latest_tx_id)),
        )
        connection.execute(
            """
            UPDATE orders
            SET billing_status = 'billing_voided',
                updated_at = ?
            WHERE id = ?
            """,
            (now_iso, order_id),
        )
        connection.execute(
            """
            INSERT INTO order_billing_events (
                order_id, transaction_id, event_type, reason, created_at
            )
            VALUES (?, ?, 'billing_voided', ?, ?)
            """,
            (order_id, int(latest_tx_id), cleaned_reason, now_iso),
        )
        updated_row = _get_order_row(connection, order_id)
        return _order_dict_from_row(connection, updated_row)


def rebill_order(order_id: int, reason: str) -> dict[str, Any]:
    ledger._validate_positive_integer(order_id, "order_id")
    cleaned_reason = reason.strip() if isinstance(reason, str) else ""
    if not cleaned_reason:
        raise ValueError("reason is required for rebilling")
    now_iso = utc_now_iso()
    with db_session(immediate=True) as connection:
        row = _get_order_row(connection, order_id)
        if row[2] is None:
            raise OrderConflictError(
                "customer_required",
                "Register or link a customer before billing this order to ledger",
            )
        customer_id = int(row[2])
        order_status = row[4]
        billing_status = row[5]
        total_amount_paise = row[6]

        if order_status == "cancelled":
            raise OrderConflictError(
                "order_cancelled", "Cancelled orders cannot be rebilled"
            )
        if billing_status in ("billed", "rebilled"):
            raise OrderConflictError(
                "order_already_billed", "Void current order billing before rebilling"
            )
        if billing_status != "billing_voided":
            raise OrderConflictError(
                "order_billing_not_voided",
                "Rebilling is only permitted after prior order billing was voided",
            )

        active_tx = connection.execute(
            "SELECT id FROM transactions WHERE order_id = ? AND is_voided = 0 LIMIT 1",
            (order_id,),
        ).fetchone()
        if active_tx is not None:
            raise OrderConflictError(
                "order_already_billed", "An active transaction already exists for this order"
            )

        ledger._require_customer(connection, customer_id, require_active=True)
        items = _fetch_order_items_on_connection(connection, order_id)
        if not items:
            raise OrderConflictError(
                "order_empty", "Cannot rebill an order with no items"
            )
        if total_amount_paise is None or int(total_amount_paise) <= 0:
            raise OrderConflictError(
                "order_total_missing",
                "All order items must be priced with a positive total before rebilling",
            )

        tx_cursor = connection.execute(
            """
            INSERT INTO transactions (
                customer_id, transaction_type, amount_paise, description,
                items_json, order_id, billing_kind, created_at
            )
            VALUES (?, 'credit', ?, ?, ?, ?, 'rebill', ?)
            """,
            (
                customer_id,
                int(total_amount_paise),
                f"Order #{order_id} (rebill: {cleaned_reason})",
                _items_snapshot_json(items),
                order_id,
                now_iso,
            ),
        )
        transaction_id = int(tx_cursor.lastrowid)
        connection.execute(
            """
            UPDATE orders
            SET billing_status = 'rebilled',
                latest_transaction_id = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (transaction_id, now_iso, order_id),
        )
        connection.execute(
            """
            INSERT INTO order_billing_events (
                order_id, transaction_id, event_type, reason, created_at
            )
            VALUES (?, ?, 'rebilled', ?, ?)
            """,
            (order_id, transaction_id, cleaned_reason, now_iso),
        )
        updated_row = _get_order_row(connection, order_id)
        return {
            "order": _order_dict_from_row(connection, updated_row),
            "transaction": ledger._transaction_dict_from_row(
                connection.execute(
                    """
                    SELECT id, customer_id, transaction_type, amount_paise, description,
                           items_json, order_id, billing_kind, created_at, is_voided,
                           voided_at, void_reason
                    FROM transactions
                    WHERE id = ?
                    """,
                    (transaction_id,),
                ).fetchone()
            ),
        }
