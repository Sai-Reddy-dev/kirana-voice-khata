from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _load_ist_timezone() -> timezone | ZoneInfo:
    try:
        return ZoneInfo("Asia/Kolkata")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=5, minutes=30), name="IST")


IST_TIMEZONE = _load_ist_timezone()
_PAISE_PER_RUPEE = Decimal("100")


def rupees_to_paise(
    value: int | str | Decimal,
    *,
    allow_zero: bool = False,
) -> int:
    """Convert a rupee value into exact integer paise without float math."""
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError("amount must be an integer, Decimal, or decimal string")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as error:
        raise ValueError("amount must be a valid decimal value") from error

    if not dec.is_finite():
        raise ValueError("amount must be finite")
    if allow_zero:
        if dec < 0:
            raise ValueError("amount must be non-negative")
    elif dec <= 0:
        raise ValueError("amount must be positive")

    scaled = dec * _PAISE_PER_RUPEE
    if scaled != scaled.to_integral_value():
        raise ValueError("amount supports at most 2 decimal places (paise)")
    return int(scaled)


def paise_to_rupees(paise: int) -> int | float:
    """Convert integer paise to whole int rupees or exact 2-decimal rupee value."""
    if type(paise) is not int:
        raise ValueError("paise must be an integer")
    if paise % 100 == 0:
        return paise // 100
    return float((Decimal(paise) / _PAISE_PER_RUPEE).quantize(Decimal("0.01")))


def normalize_quantity_text(value: int | str | Decimal) -> str:
    """Validate and canonicalize a positive quantity as decimal TEXT."""
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError("quantity must be a decimal string, integer, or Decimal")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as error:
        raise ValueError("quantity must be a valid decimal value") from error

    if not dec.is_finite() or dec <= 0:
        raise ValueError("quantity must be positive")

    normalized = format(dec.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized


def calculate_line_total_paise(
    quantity_text: str,
    unit_price_paise: int | None,
) -> int | None:
    """Calculate exact item subtotal in integer paise using Decimal."""
    if unit_price_paise is None:
        return None
    if type(unit_price_paise) is not int or unit_price_paise < 0:
        raise ValueError("unit_price_paise must be a non-negative integer")
    qty = Decimal(normalize_quantity_text(quantity_text))
    total = (qty * Decimal(unit_price_paise)).quantize(
        Decimal("1"), rounding=ROUND_HALF_UP
    )
    return int(total)


def calculate_order_total_paise(
    items: list[dict[str, Any]],
) -> int | None:
    """Sum priced order line totals in integer paise; None if any item is unpriced."""
    if not items:
        return None
    total = 0
    for item in items:
        line_total = item.get("line_total_paise")
        if line_total is None:
            return None
        total += int(line_total)
    return total


def utc_now_iso() -> str:
    """Return current UTC timestamp formatted as YYYY-MM-DDTHH:MM:SSZ."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_timestamp(value: str) -> datetime:
    """Parse both legacy space-separated and ISO-8601 UTC timestamps safely."""
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def resolve_relative_date(
    value: str | None,
    *,
    reference: datetime | None = None,
) -> str | None:
    """Resolve Telugu/English relative dates or YYYY-MM-DD into YYYY-MM-DD in IST."""
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    now_ist = (
        reference.astimezone(IST_TIMEZONE)
        if reference is not None
        else datetime.now(IST_TIMEZONE)
    )
    lowered = cleaned.lower()
    if lowered in {"today", "ivala", "eeroju", "ఈరోజు", "ఇవాళ"}:
        return now_ist.strftime("%Y-%m-%d")
    if lowered in {"tomorrow", "repu", "రేపు"}:
        return (now_ist + timedelta(days=1)).strftime("%Y-%m-%d")
    if lowered in {"yesterday", "ninna", "నిన్న"}:
        return (now_ist - timedelta(days=1)).strftime("%Y-%m-%d")
    if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
        year, month, day = map(int, cleaned.split("-"))
        return datetime(year, month, day).strftime("%Y-%m-%d")
    raise ValueError(
        "date must be today, tomorrow, yesterday, or YYYY-MM-DD"
    )


def resolve_transaction_timestamp(transaction_date: str | None = None) -> str:
    """Resolve an optional YYYY-MM-DD or ISO-8601 date into UTC YYYY-MM-DDTHH:MM:SSZ."""
    if transaction_date is None or not transaction_date.strip():
        return utc_now_iso()
    text = transaction_date.strip()
    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        try:
            year, month, day = map(int, text.split("-"))
            ist_noon = datetime(year, month, day, 12, 0, 0, tzinfo=IST_TIMEZONE)
        except ValueError as error:
            raise ValueError("transaction_date must be a valid YYYY-MM-DD date") from error
        return ist_noon.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        return parse_utc_timestamp(text).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise ValueError(
            "transaction_date must be YYYY-MM-DD or an ISO-8601 timestamp"
        ) from error


def ist_day_utc_bounds(reference: datetime | None = None) -> tuple[str, str]:
    """Return [start_utc, end_utc) ISO-8601 bounds for the current IST calendar day."""
    now_ist = (
        reference.astimezone(IST_TIMEZONE)
        if reference is not None
        else datetime.now(IST_TIMEZONE)
    )
    start_ist = now_ist.replace(hour=0, minute=0, second=0, microsecond=0)
    end_ist = start_ist.replace(day=start_ist.day)  # handled via timedelta below
    from datetime import timedelta

    end_ist = start_ist + timedelta(days=1)
    return (
        start_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        end_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
