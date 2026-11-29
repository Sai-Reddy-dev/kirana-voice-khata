from datetime import datetime
import re
from typing import Any
import unicodedata

from . import ledger
from .database import db_session
from .intents import VoiceIntent
from .models import CommandExtraction, Item, PurchaseReminderCreate, PurchaseReminderUpdate
from .money import normalize_quantity_text, resolve_relative_date, utc_now_iso


_VALID_REMINDER_STATUSES = {"pending", "completed", "cancelled"}


class DuplicateReminderError(ValueError):
    """Raised when adding a purchase item that matches an active pending reminder."""

    def __init__(self, item_name: str, duplicates: list[dict[str, Any]]) -> None:
        self.item_name = item_name
        self.duplicates = duplicates
        super().__init__(
            f"Pending purchase reminder already exists for {item_name}"
        )


def _normalize_item_key(name: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def _is_duplicate_item_name(left: str, right: str) -> bool:
    a = _normalize_item_key(left)
    b = _normalize_item_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) > 3 and f"{a}s" == b:
        return True
    if len(b) > 3 and f"{b}s" == a:
        return True
    return False


def _find_duplicates_on_connection(
    connection: Any,
    item_name: str,
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT id, item_name, quantity, unit, reminder_date, status,
               notes, created_at, updated_at
        FROM purchase_reminders
        WHERE status = 'pending'
        ORDER BY id DESC
        """
    ).fetchall()
    return [
        _reminder_dict_from_row(row)
        for row in rows
        if _is_duplicate_item_name(row[1], item_name)
    ]


def find_duplicate_pending_reminders(item_name: str) -> list[dict[str, Any]]:
    """Return active pending purchase reminders matching item_name."""
    if not item_name or not item_name.strip():
        return []
    with db_session(write=False) as connection:
        return _find_duplicates_on_connection(connection, item_name)


_COMPOUND_ITEM_SPLIT = re.compile(r"\s*(?:,|(?:\s+(?:and|మరియు)\s+))\s*", re.IGNORECASE)


def _expand_purchase_items(items: list[Item], fallback_description: str | None) -> list[Item]:
    raw_items = list(items)
    if not raw_items and fallback_description and fallback_description.strip():
        raw_items = [Item(name=fallback_description.strip())]

    expanded: list[Item] = []
    for item in raw_items:
        trimmed = item.name.strip()
        if not trimmed:
            continue
        if item.quantity is None and item.unit is None and (
            "," in trimmed or re.search(r"\s+(?:and|మరియు)\s+", trimmed, re.IGNORECASE)
        ):
            parts = [p.strip() for p in _COMPOUND_ITEM_SPLIT.split(trimmed) if p.strip()]
            if parts:
                expanded.extend(Item(name=part) for part in parts)
                continue
        expanded.append(item.model_copy(update={"name": trimmed}))
    return expanded


def create_reminders_from_command(
    command: CommandExtraction,
    *,
    reference_dt: datetime | None = None,
    confirm_duplicate: bool = False,
) -> dict[str, Any]:
    """Persist purchase reminders from ADD_PURCHASE_ITEM while detecting pending duplicates."""
    if command.intent is not VoiceIntent.ADD_PURCHASE_ITEM:
        raise ValueError("command intent must be ADD_PURCHASE_ITEM")

    items = _expand_purchase_items(command.items, command.description)
    if not items:
        raise ValueError("At least one purchase item is required")

    reminder_date = command.resolve_required_date(reference=reference_dt)
    notes = (
        command.notes.strip()
        if isinstance(command.notes, str) and command.notes.strip()
        else None
    )
    now_iso = utc_now_iso()

    validated_payloads: list[dict[str, Any]] = []
    for item in items:
        qty_text = (
            normalize_quantity_text(
                int(item.quantity) if float(item.quantity).is_integer() else str(item.quantity)
            )
            if item.quantity is not None
            else None
        )
        cleaned_unit = (
            item.unit.strip()
            if isinstance(item.unit, str) and item.unit.strip()
            else None
        )
        validated = PurchaseReminderCreate(
            item_name=item.name,
            quantity=qty_text,
            unit=cleaned_unit,
            reminder_date=reminder_date,
            notes=notes,
            confirm_duplicate=confirm_duplicate,
        )
        validated_payloads.append(
            {
                "item_name": validated.item_name,
                "quantity": validated.quantity,
                "unit": cleaned_unit,
                "reminder_date": validated.reminder_date,
                "notes": validated.notes,
            }
        )

    created_ids: list[int] = []
    duplicate_matches: list[dict[str, Any]] = []
    proposed_duplicates: list[dict[str, Any]] = []
    with db_session(immediate=True) as connection:
        for payload in validated_payloads:
            if not confirm_duplicate:
                existing = _find_duplicates_on_connection(connection, payload["item_name"])
                if existing:
                    for match in existing:
                        if all(m["id"] != match["id"] for m in duplicate_matches):
                            duplicate_matches.append(match)
                    proposed_duplicates.append(payload)
                    continue
            cursor = connection.execute(
                """
                INSERT INTO purchase_reminders (
                    item_name, quantity, unit, reminder_date, status, notes,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
                """,
                (
                    payload["item_name"],
                    payload["quantity"],
                    payload["unit"],
                    payload["reminder_date"],
                    payload["notes"],
                    now_iso,
                    now_iso,
                ),
            )
            created_ids.append(int(cursor.lastrowid))

        created_rows: list[dict[str, Any]] = []
        if created_ids:
            placeholders = ", ".join("?" for _ in created_ids)
            rows = connection.execute(
                f"""
                SELECT id, item_name, quantity, unit, reminder_date, status,
                       notes, created_at, updated_at
                FROM purchase_reminders
                WHERE id IN ({placeholders})
                ORDER BY id ASC
                """,
                created_ids,
            ).fetchall()
            created_rows = [_reminder_dict_from_row(row) for row in rows]

    return {
        "created": created_rows,
        "duplicates": duplicate_matches,
        "proposed_duplicates": proposed_duplicates,
    }


def _reminder_dict_from_row(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": int(row[0]),
        "item_name": row[1],
        "quantity": row[2],
        "unit": row[3],
        "reminder_date": row[4],
        "status": row[5],
        "notes": row[6],
        "created_at": row[7],
        "updated_at": row[8],
    }


def create_reminder(payload: PurchaseReminderCreate) -> dict[str, Any]:
    now_iso = utc_now_iso()
    cleaned_unit = (
        payload.unit.strip()
        if isinstance(payload.unit, str) and payload.unit.strip()
        else None
    )
    with db_session(immediate=True) as connection:
        if not payload.confirm_duplicate:
            duplicates = _find_duplicates_on_connection(connection, payload.item_name)
            if duplicates:
                raise DuplicateReminderError(payload.item_name, duplicates)
        cursor = connection.execute(
            """
            INSERT INTO purchase_reminders (
                item_name, quantity, unit, reminder_date, status, notes,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                payload.item_name,
                payload.quantity,
                cleaned_unit,
                payload.reminder_date,
                payload.notes,
                now_iso,
                now_iso,
            ),
        )
        reminder_id = int(cursor.lastrowid)
        row = connection.execute(
            """
            SELECT id, item_name, quantity, unit, reminder_date, status,
                   notes, created_at, updated_at
            FROM purchase_reminders
            WHERE id = ?
            """,
            (reminder_id,),
        ).fetchone()
    return _reminder_dict_from_row(row)


def list_reminders(
    status: str | None = None,
    reminder_date: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None and status.strip():
        normalized_status = status.strip().lower()
        if normalized_status not in _VALID_REMINDER_STATUSES:
            raise ValueError("status must be pending, completed, or cancelled")
        clauses.append("status = ?")
        params.append(normalized_status)
    if reminder_date is not None and reminder_date.strip():
        resolved_date = resolve_relative_date(reminder_date.strip())
        if resolved_date is None:
            raise ValueError("reminder_date must be YYYY-MM-DD or relative date")
        clauses.append("reminder_date = ?")
        params.append(resolved_date)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(write=False) as connection:
        rows = connection.execute(
            f"""
            SELECT id, item_name, quantity, unit, reminder_date, status,
                   notes, created_at, updated_at
            FROM purchase_reminders
            {where_sql}
            ORDER BY id DESC
            """,
            params,
        ).fetchall()
    return [_reminder_dict_from_row(row) for row in rows]


def update_reminder_from_command(
    command: CommandExtraction,
    *,
    reference_dt: datetime | None = None,
) -> dict[str, Any]:
    """Update a matching pending purchase reminder from an UPDATE_PURCHASE_ITEM command."""
    if command.intent is not VoiceIntent.UPDATE_PURCHASE_ITEM:
        raise ValueError("command intent must be UPDATE_PURCHASE_ITEM")

    target_item = command.items[0] if command.items else None
    raw_name = (
        target_item.name
        if target_item is not None
        else (command.description or "")
    ).strip()
    if not raw_name:
        return {"status": "missing_item"}

    target_norm = " ".join(raw_name.casefold().split())
    pending_rows = list_reminders(status="pending")
    exact = [
        r for r in pending_rows if " ".join(r["item_name"].casefold().split()) == target_norm
    ]
    candidates = exact
    if not candidates:
        candidates = [
            r
            for r in pending_rows
            if target_norm in " ".join(r["item_name"].casefold().split())
            or " ".join(r["item_name"].casefold().split()) in target_norm
        ]

    if not candidates:
        return {"status": "not_found", "item_name": raw_name}
    if len(candidates) > 1:
        return {"status": "multiple_matches", "item_name": raw_name, "matches": candidates}

    matched = candidates[0]
    patch: dict[str, Any] = {}
    if command.purchase_status is not None:
        patch["status"] = command.purchase_status
    elif (
        target_item is None
        or (target_item.quantity is None and target_item.unit is None)
    ) and command.required_date is None and command.notes is None:
        patch["status"] = "completed"

    if target_item is not None:
        if target_item.quantity is not None:
            patch["quantity"] = (
                int(target_item.quantity)
                if float(target_item.quantity).is_integer()
                else str(target_item.quantity)
            )
        if target_item.unit is not None:
            patch["unit"] = target_item.unit

    resolved_date = command.resolve_required_date(reference=reference_dt)
    if resolved_date is not None:
        patch["reminder_date"] = resolved_date
    if command.notes is not None:
        patch["notes"] = command.notes

    if not patch:
        patch["status"] = "completed"

    updated = update_reminder(int(matched["id"]), PurchaseReminderUpdate(**patch))
    return {"status": "updated", "reminder": updated}


def update_reminder(
    reminder_id: int, update: PurchaseReminderUpdate
) -> dict[str, Any]:
    ledger._validate_positive_integer(reminder_id, "reminder_id")
    fields = update.model_fields_set
    now_iso = utc_now_iso()
    with db_session(immediate=True) as connection:
        row = connection.execute(
            """
            SELECT id, item_name, quantity, unit, reminder_date, status,
                   notes, created_at, updated_at
            FROM purchase_reminders
            WHERE id = ?
            """,
            (reminder_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Unknown reminder ID: {reminder_id}")

        item_name = (
            update.item_name
            if "item_name" in fields and update.item_name is not None
            else row[1]
        )
        quantity = (
            normalize_quantity_text(update.quantity)
            if "quantity" in fields and update.quantity is not None
            else (None if "quantity" in fields else row[2])
        )
        unit = (
            (update.unit.strip() or None)
            if "unit" in fields and isinstance(update.unit, str)
            else (None if "unit" in fields else row[3])
        )
        reminder_date = update.reminder_date if "reminder_date" in fields else row[4]
        status = (
            update.status
            if "status" in fields and update.status is not None
            else row[5]
        )
        notes = update.notes if "notes" in fields else row[6]

        connection.execute(
            """
            UPDATE purchase_reminders
            SET item_name = ?,
                quantity = ?,
                unit = ?,
                reminder_date = ?,
                status = ?,
                notes = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (
                item_name,
                quantity,
                unit,
                reminder_date,
                status,
                notes,
                now_iso,
                reminder_id,
            ),
        )
        updated = connection.execute(
            """
            SELECT id, item_name, quantity, unit, reminder_date, status,
                   notes, created_at, updated_at
            FROM purchase_reminders
            WHERE id = ?
            """,
            (reminder_id,),
        ).fetchone()
    return _reminder_dict_from_row(updated)
