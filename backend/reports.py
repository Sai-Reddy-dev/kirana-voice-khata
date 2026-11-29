from datetime import date, datetime, timedelta, timezone
from typing import Any

from . import orders, reminders
from .database import db_session
from .money import IST_TIMEZONE, ist_day_utc_bounds, paise_to_rupees


SUPPORTED_DATE_PRESETS = frozenset(
    {"today", "yesterday", "last_7_days", "this_month", "custom"}
)


def ist_range_utc_bounds(start_date: date, end_date: date) -> tuple[str, str]:
    """Return [start_utc, end_utc) ISO-8601 bounds for inclusive IST calendar dates."""
    if start_date > end_date:
        raise ValueError("start_date cannot be after end_date")
    start_ist = datetime(
        start_date.year, start_date.month, start_date.day, 0, 0, 0, tzinfo=IST_TIMEZONE
    )
    end_ist = datetime(
        end_date.year, end_date.month, end_date.day, 0, 0, 0, tzinfo=IST_TIMEZONE
    ) + timedelta(days=1)
    return (
        start_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        end_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _parse_iso_date(value: str | None, field_name: str) -> date:
    if value is None or not value.strip():
        raise ValueError(f"{field_name} is required for custom date range")
    text = value.strip()
    try:
        return date.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"{field_name} must be a valid YYYY-MM-DD date") from error


def resolve_date_range(
    preset: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    reference_dt: datetime | None = None,
) -> tuple[str, date, date]:
    """Resolve preset or custom YYYY-MM-DD bounds into (preset, start_date, end_date) in IST."""
    now_ist = (
        reference_dt.astimezone(IST_TIMEZONE)
        if reference_dt is not None
        else datetime.now(IST_TIMEZONE)
    )
    today_date = now_ist.date()

    preset_norm = (preset or "").strip().lower()
    if not preset_norm:
        preset_norm = "custom" if (start_date or end_date) else "today"

    if preset_norm not in SUPPORTED_DATE_PRESETS:
        raise ValueError(
            f"Unsupported date filter preset '{preset}'. "
            "Supported presets: today, yesterday, last_7_days, this_month, custom"
        )

    if preset_norm == "today":
        return preset_norm, today_date, today_date
    if preset_norm == "yesterday":
        yday = today_date - timedelta(days=1)
        return preset_norm, yday, yday
    if preset_norm == "last_7_days":
        return preset_norm, today_date - timedelta(days=6), today_date
    if preset_norm == "this_month":
        return preset_norm, today_date.replace(day=1), today_date

    parsed_start = _parse_iso_date(start_date, "start_date")
    parsed_end = _parse_iso_date(end_date, "end_date")
    if parsed_start > parsed_end:
        raise ValueError("start_date cannot be after end_date")
    return preset_norm, parsed_start, parsed_end


def _query_activity(
    connection: Any,
    start_utc: str,
    end_utc: str,
    *,
    limit: int = 10,
) -> dict[str, Any]:
    """Query integer-paise transaction totals and recent rows in [start_utc, end_utc)."""
    totals_row = connection.execute(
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

    activity_rows = connection.execute(
        """
        SELECT t.id, t.customer_id, c.name, t.transaction_type,
               t.amount_paise, t.description, t.created_at
        FROM transactions t
        JOIN customers c ON c.id = t.customer_id
        WHERE t.is_voided = 0
          AND datetime(t.created_at) >= datetime(?)
          AND datetime(t.created_at) < datetime(?)
        ORDER BY t.id DESC
        LIMIT ?
        """,
        (start_utc, end_utc, limit),
    ).fetchall()

    credits_paise = int(totals_row[0])
    payments_paise = int(totals_row[1])
    return {
        "total_credits": paise_to_rupees(credits_paise),
        "total_payments": paise_to_rupees(payments_paise),
        "net_credit": paise_to_rupees(credits_paise - payments_paise),
        "transaction_count": int(totals_row[2]),
        "recent_transactions": [_serialize_tx_row(r) for r in activity_rows],
    }


def _serialize_tx_row(row: Any) -> dict[str, Any]:
    return {
        "id": int(row[0]),
        "customer_id": int(row[1]),
        "customer_name": row[2],
        "transaction_type": row[3],
        "amount": paise_to_rupees(int(row[4])),
        "description": row[5],
        "created_at": row[6],
    }


def _in_period(
    explicit_date: str | None,
    created_at: str | None,
    start_iso: str,
    end_iso: str,
    start_utc: str,
    end_utc: str,
) -> bool:
    if explicit_date:
        return start_iso <= explicit_date <= end_iso
    if created_at:
        return start_utc <= created_at < end_utc
    return False


def get_dashboard_summary(
    preset: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    reference_dt: datetime | None = None,
) -> dict[str, Any]:
    """Return a single-shop dashboard snapshot using integer-paise SQLite aggregation."""
    now_ist = (
        reference_dt.astimezone(IST_TIMEZONE)
        if reference_dt is not None
        else datetime.now(IST_TIMEZONE)
    )
    today_date = now_ist.date()
    today_iso = today_date.isoformat()
    today_start_utc, today_end_utc = ist_day_utc_bounds(now_ist)

    resolved_preset, range_start, range_end = resolve_date_range(
        preset, start_date, end_date, reference_dt=now_ist
    )
    range_start_iso = range_start.isoformat()
    range_end_iso = range_end.isoformat()
    period_start_utc, period_end_utc = ist_range_utc_bounds(range_start, range_end)

    with db_session(write=False) as connection:
        today_activity = _query_activity(
            connection, today_start_utc, today_end_utc, limit=10
        )
        if resolved_preset == "today":
            period_activity = today_activity
        else:
            period_activity = _query_activity(
                connection, period_start_utc, period_end_utc, limit=25
            )

        # Outstanding customer balances across active customers (positive dues only)
        balance_rows = connection.execute(
            """
            SELECT
                c.id,
                c.name,
                COALESCE(SUM(
                    CASE
                        WHEN t.is_voided = 0 AND t.transaction_type = 'credit' THEN t.amount_paise
                        WHEN t.is_voided = 0 AND t.transaction_type = 'payment' THEN -t.amount_paise
                        ELSE 0
                    END
                ), 0) AS balance_paise
            FROM customers c
            LEFT JOIN transactions t ON t.customer_id = c.id
            WHERE c.is_active = 1
            GROUP BY c.id, c.name
            HAVING balance_paise > 0
            ORDER BY balance_paise DESC, c.id ASC
            """
        ).fetchall()

    total_outstanding_paise = sum(int(row[2]) for row in balance_rows)
    top_customers = [
        {
            "customer_id": int(row[0]),
            "customer_name": row[1],
            "balance": paise_to_rupees(int(row[2])),
        }
        for row in balance_rows[:10]
    ]

    all_reminders = reminders.list_reminders()
    pending_purchases = [r for r in all_reminders if r.get("status") == "pending"]
    period_purchases = [
        r
        for r in all_reminders
        if _in_period(
            r.get("reminder_date"),
            r.get("created_at"),
            range_start_iso,
            range_end_iso,
            period_start_utc,
            period_end_utc,
        )
    ]

    all_orders = orders.list_orders(reference_dt=now_ist)
    due_today = [
        ord_row
        for ord_row in all_orders
        if ord_row.get("required_date") == today_iso
        and ord_row["status"] not in ("delivered", "cancelled")
    ]
    upcoming_future = [
        ord_row
        for ord_row in all_orders
        if ord_row.get("required_date")
        and ord_row["required_date"] > today_iso
        and ord_row["status"] not in ("delivered", "cancelled")
    ]
    period_orders = [
        ord_row
        for ord_row in all_orders
        if ord_row["status"] != "cancelled"
        and _in_period(
            ord_row.get("required_date"),
            ord_row.get("created_at"),
            range_start_iso,
            range_end_iso,
            period_start_utc,
            period_end_utc,
        )
    ]

    return {
        "today": {
            "date": today_iso,
            "total_credits": today_activity["total_credits"],
            "total_payments": today_activity["total_payments"],
            "transaction_count": today_activity["transaction_count"],
            "recent_transactions": today_activity["recent_transactions"],
        },
        "period": {
            "preset": resolved_preset,
            "start_date": range_start_iso,
            "end_date": range_end_iso,
            "total_credits": period_activity["total_credits"],
            "total_payments": period_activity["total_payments"],
            "net_credit": period_activity["net_credit"],
            "transaction_count": period_activity["transaction_count"],
            "recent_transactions": period_activity["recent_transactions"],
            "purchase_items_count": len(period_purchases),
            "purchase_items": period_purchases[:10],
            "orders_count": len(period_orders),
            "orders": period_orders[:10],
        },
        "outstanding": {
            "total_outstanding": paise_to_rupees(total_outstanding_paise),
            "customer_count": len(balance_rows),
            "top_customers": top_customers,
        },
        "purchase_items": {
            "pending_count": len(pending_purchases),
            "items": pending_purchases[:10],
        },
        "orders": {
            "due_today_count": len(due_today),
            "due_today": due_today,
            "upcoming_count": len(upcoming_future),
            "upcoming": upcoming_future[:10],
        },
    }


def get_financial_report(
    preset: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    customer_id: int | None = None,
    transaction_type: str | None = None,
    reference_dt: datetime | None = None,
) -> dict[str, Any]:
    """Return credit/payment transactions, customer outstanding balances, and ledger activity."""
    tx_type_norm = (transaction_type or "all").strip().lower()
    if tx_type_norm not in ("all", "credit", "payment"):
        raise ValueError("transaction_type must be one of: all, credit, payment")

    resolved_preset, range_start, range_end = resolve_date_range(
        preset, start_date, end_date, reference_dt=reference_dt
    )
    range_start_iso = range_start.isoformat()
    range_end_iso = range_end.isoformat()
    period_start_utc, period_end_utc = ist_range_utc_bounds(range_start, range_end)

    where_clauses = [
        "t.is_voided = 0",
        "datetime(t.created_at) >= datetime(?)",
        "datetime(t.created_at) < datetime(?)",
    ]
    params: list[Any] = [period_start_utc, period_end_utc]
    if customer_id is not None:
        where_clauses.append("t.customer_id = ?")
        params.append(customer_id)

    where_sql = " AND ".join(where_clauses)

    with db_session(write=False) as connection:
        rows = connection.execute(
            f"""
            SELECT t.id, t.customer_id, c.name, t.transaction_type,
                   t.amount_paise, t.description, t.created_at
            FROM transactions t
            JOIN customers c ON c.id = t.customer_id
            WHERE {where_sql}
            ORDER BY datetime(t.created_at) DESC, t.id DESC
            """,
            tuple(params),
        ).fetchall()

        cust_where = "c.is_active = 1"
        cust_params: list[Any] = [period_start_utc, period_end_utc, period_start_utc, period_end_utc]
        if customer_id is not None:
            cust_where += " AND c.id = ?"
            cust_params.append(customer_id)

        balance_rows = connection.execute(
            f"""
            SELECT
                c.id,
                c.name,
                COALESCE(SUM(
                    CASE
                        WHEN t.is_voided = 0 AND t.transaction_type = 'credit' THEN t.amount_paise
                        WHEN t.is_voided = 0 AND t.transaction_type = 'payment' THEN -t.amount_paise
                        ELSE 0
                    END
                ), 0) AS balance_paise,
                COALESCE(SUM(
                    CASE
                        WHEN t.is_voided = 0
                         AND t.transaction_type = 'credit'
                         AND datetime(t.created_at) >= datetime(?)
                         AND datetime(t.created_at) < datetime(?)
                        THEN t.amount_paise
                        ELSE 0
                    END
                ), 0) AS period_credits_paise,
                COALESCE(SUM(
                    CASE
                        WHEN t.is_voided = 0
                         AND t.transaction_type = 'payment'
                         AND datetime(t.created_at) >= datetime(?)
                         AND datetime(t.created_at) < datetime(?)
                        THEN t.amount_paise
                        ELSE 0
                    END
                ), 0) AS period_payments_paise
            FROM customers c
            LEFT JOIN transactions t ON t.customer_id = c.id
            WHERE {cust_where}
            GROUP BY c.id, c.name
            HAVING balance_paise > 0 OR period_credits_paise > 0 OR period_payments_paise > 0
            ORDER BY balance_paise DESC, c.id ASC
            """,
            tuple(cust_params),
        ).fetchall()

    credit_transactions: list[dict[str, Any]] = []
    payment_transactions: list[dict[str, Any]] = []
    all_activity: list[dict[str, Any]] = []
    total_credits_paise = 0
    total_payments_paise = 0

    for row in rows:
        item = _serialize_tx_row(row)
        all_activity.append(item)
        amount_paise = int(row[4])
        if item["transaction_type"] == "credit":
            total_credits_paise += amount_paise
            credit_transactions.append(item)
        elif item["transaction_type"] == "payment":
            total_payments_paise += amount_paise
            payment_transactions.append(item)

    if tx_type_norm == "credit":
        filtered_activity = credit_transactions
    elif tx_type_norm == "payment":
        filtered_activity = payment_transactions
    else:
        filtered_activity = all_activity

    total_outstanding_paise = 0
    outstanding_customer_count = 0
    customer_balances: list[dict[str, Any]] = []
    for row in balance_rows:
        bal_paise = int(row[2])
        if bal_paise > 0:
            total_outstanding_paise += bal_paise
            outstanding_customer_count += 1
        customer_balances.append(
            {
                "customer_id": int(row[0]),
                "customer_name": row[1],
                "outstanding_balance": paise_to_rupees(bal_paise),
                "period_credits": paise_to_rupees(int(row[3])),
                "period_payments": paise_to_rupees(int(row[4])),
            }
        )

    return {
        "period": {
            "preset": resolved_preset,
            "start_date": range_start_iso,
            "end_date": range_end_iso,
        },
        "summary": {
            "total_credits": paise_to_rupees(total_credits_paise),
            "credit_count": len(credit_transactions),
            "total_payments": paise_to_rupees(total_payments_paise),
            "payment_count": len(payment_transactions),
            "net_credit": paise_to_rupees(total_credits_paise - total_payments_paise),
            "transaction_count": len(all_activity),
            "total_outstanding": paise_to_rupees(total_outstanding_paise),
            "outstanding_customer_count": outstanding_customer_count,
        },
        "credit_transactions": credit_transactions,
        "payment_transactions": payment_transactions,
        "customer_balances": customer_balances,
        "ledger_activity": filtered_activity,
        "sales_reporting": {
            "included": False,
            "decision": "excluded_in_first_release",
            "reason": (
                "Credit and payment ledger entries are not treated as completed sales; "
                "sales totals are excluded until an explicit sales workflow exists."
            ),
        },
    }


def get_operations_report(
    preset: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    reference_dt: datetime | None = None,
) -> dict[str, Any]:
    """Return pending/completed purchases and today/tomorrow/overdue/completed orders."""
    now_ist = (
        reference_dt.astimezone(IST_TIMEZONE)
        if reference_dt is not None
        else datetime.now(IST_TIMEZONE)
    )
    today_date = now_ist.date()
    today_iso = today_date.isoformat()
    tomorrow_iso = (today_date + timedelta(days=1)).isoformat()

    resolved_preset, range_start, range_end = resolve_date_range(
        preset, start_date, end_date, reference_dt=now_ist
    )
    range_start_iso = range_start.isoformat()
    range_end_iso = range_end.isoformat()
    period_start_utc, period_end_utc = ist_range_utc_bounds(range_start, range_end)

    all_reminders = reminders.list_reminders()
    pending_purchases = [r for r in all_reminders if r.get("status") == "pending"]
    completed_purchases = [
        r
        for r in all_reminders
        if r.get("status") == "completed"
        and _in_period(
            r.get("reminder_date"),
            r.get("updated_at") or r.get("created_at"),
            range_start_iso,
            range_end_iso,
            period_start_utc,
            period_end_utc,
        )
    ]

    all_orders = orders.list_orders(reference_dt=now_ist)
    active_orders = [
        o for o in all_orders if o["status"] not in ("delivered", "cancelled")
    ]
    orders_due_today = [o for o in active_orders if o.get("required_date") == today_iso]
    orders_due_tomorrow = [
        o for o in active_orders if o.get("required_date") == tomorrow_iso
    ]
    overdue_orders = [
        o
        for o in active_orders
        if o.get("required_date") and o["required_date"] < today_iso
    ]
    completed_orders = [
        o
        for o in all_orders
        if o["status"] == "delivered"
        and _in_period(
            None,
            o.get("updated_at") or o.get("created_at"),
            range_start_iso,
            range_end_iso,
            period_start_utc,
            period_end_utc,
        )
    ]

    return {
        "period": {
            "preset": resolved_preset,
            "start_date": range_start_iso,
            "end_date": range_end_iso,
        },
        "purchases": {
            "pending_count": len(pending_purchases),
            "pending": pending_purchases,
            "completed_count": len(completed_purchases),
            "completed": completed_purchases,
        },
        "orders": {
            "due_today_count": len(orders_due_today),
            "due_today": orders_due_today,
            "due_tomorrow_count": len(orders_due_tomorrow),
            "due_tomorrow": orders_due_tomorrow,
            "overdue_count": len(overdue_orders),
            "overdue": overdue_orders,
            "completed_count": len(completed_orders),
            "completed": completed_orders,
        },
    }
