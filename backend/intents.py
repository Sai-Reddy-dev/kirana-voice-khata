from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class VoiceIntent(StrEnum):
    """Canonical Phase 4 voice/text command intents for Kirana Voice Khata."""

    ADD_CREDIT = "ADD_CREDIT"
    RECORD_PAYMENT = "RECORD_PAYMENT"
    CHECK_BALANCE = "CHECK_BALANCE"
    CHECK_LEDGER = "CHECK_LEDGER"
    ADD_PURCHASE_ITEM = "ADD_PURCHASE_ITEM"
    UPDATE_PURCHASE_ITEM = "UPDATE_PURCHASE_ITEM"
    CREATE_ORDER = "CREATE_ORDER"
    UPDATE_ORDER = "UPDATE_ORDER"
    CHECK_ORDERS = "CHECK_ORDERS"
    DAILY_SUMMARY = "DAILY_SUMMARY"
    DATE_REPORT = "DATE_REPORT"
    UNDO_LAST = "UNDO_LAST"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class IntentDefinition:
    """Metadata describing a supported voice/text command intent."""

    intent: VoiceIntent
    legacy_key: str
    category: str
    requires_confirmation: bool
    executable_in_pipeline: bool
    required_entities: tuple[str, ...]
    optional_entities: tuple[str, ...]
    description: str


INTENT_REGISTRY: dict[VoiceIntent, IntentDefinition] = {
    VoiceIntent.ADD_CREDIT: IntentDefinition(
        intent=VoiceIntent.ADD_CREDIT,
        legacy_key="add_credit",
        category="ledger",
        requires_confirmation=True,
        executable_in_pipeline=True,
        required_entities=("customer_name", "amount"),
        optional_entities=("items", "description", "transaction_date"),
        description="Record a credit (appu/baaki) entry for a customer.",
    ),
    VoiceIntent.RECORD_PAYMENT: IntentDefinition(
        intent=VoiceIntent.RECORD_PAYMENT,
        legacy_key="add_payment",
        category="ledger",
        requires_confirmation=True,
        executable_in_pipeline=True,
        required_entities=("customer_name", "amount"),
        optional_entities=("description", "transaction_date"),
        description="Record a payment received from a customer.",
    ),
    VoiceIntent.CHECK_BALANCE: IntentDefinition(
        intent=VoiceIntent.CHECK_BALANCE,
        legacy_key="check_balance",
        category="ledger",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=("customer_name",),
        optional_entities=(),
        description="Look up a customer's current outstanding balance.",
    ),
    VoiceIntent.CHECK_LEDGER: IntentDefinition(
        intent=VoiceIntent.CHECK_LEDGER,
        legacy_key="check_ledger",
        category="ledger",
        requires_confirmation=False,
        executable_in_pipeline=False,
        required_entities=("customer_name",),
        optional_entities=("date_range",),
        description="Inspect a customer's full ledger transaction history.",
    ),
    VoiceIntent.ADD_PURCHASE_ITEM: IntentDefinition(
        intent=VoiceIntent.ADD_PURCHASE_ITEM,
        legacy_key="add_purchase_item",
        category="purchase",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=("items",),
        optional_entities=("quantity", "unit", "required_date", "notes"),
        description="Add a restock item to the shop purchase reminder list.",
    ),
    VoiceIntent.UPDATE_PURCHASE_ITEM: IntentDefinition(
        intent=VoiceIntent.UPDATE_PURCHASE_ITEM,
        legacy_key="update_purchase_item",
        category="purchase",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=("items",),
        optional_entities=("quantity", "unit", "purchase_status", "required_date", "notes"),
        description="Update or complete an existing shop purchase reminder item.",
    ),
    VoiceIntent.CREATE_ORDER: IntentDefinition(
        intent=VoiceIntent.CREATE_ORDER,
        legacy_key="create_order",
        category="order",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=("customer_name", "items"),
        optional_entities=("order_date", "required_date", "notes", "special_instructions"),
        description="Create a new multi-item customer order.",
    ),
    VoiceIntent.UPDATE_ORDER: IntentDefinition(
        intent=VoiceIntent.UPDATE_ORDER,
        legacy_key="update_order",
        category="order",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=("order_id",),
        optional_entities=("customer_name", "status", "items", "required_date", "notes", "special_instructions"),
        description="Update status or items on an existing customer order.",
    ),
    VoiceIntent.CHECK_ORDERS: IntentDefinition(
        intent=VoiceIntent.CHECK_ORDERS,
        legacy_key="check_orders",
        category="order",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=(),
        optional_entities=("customer_name", "status", "required_date"),
        description="List pending or recent customer orders.",
    ),
    VoiceIntent.DAILY_SUMMARY: IntentDefinition(
        intent=VoiceIntent.DAILY_SUMMARY,
        legacy_key="daily_summary",
        category="report",
        requires_confirmation=False,
        executable_in_pipeline=True,
        required_entities=(),
        optional_entities=(),
        description="Retrieve today's IST shop ledger credit/payment totals.",
    ),
    VoiceIntent.DATE_REPORT: IntentDefinition(
        intent=VoiceIntent.DATE_REPORT,
        legacy_key="date_report",
        category="report",
        requires_confirmation=False,
        executable_in_pipeline=False,
        required_entities=("date",),
        optional_entities=("end_date",),
        description="Retrieve shop ledger totals for a specific date or range.",
    ),
    VoiceIntent.UNDO_LAST: IntentDefinition(
        intent=VoiceIntent.UNDO_LAST,
        legacy_key="undo_last",
        category="ledger",
        requires_confirmation=True,
        executable_in_pipeline=True,
        required_entities=(),
        optional_entities=("customer_name",),
        description="Void the most recent active transaction cleanly with audit trail.",
    ),
    VoiceIntent.UNKNOWN: IntentDefinition(
        intent=VoiceIntent.UNKNOWN,
        legacy_key="unknown",
        category="system",
        requires_confirmation=False,
        executable_in_pipeline=False,
        required_entities=(),
        optional_entities=(),
        description="Fallback when utterance intent cannot be determined safely.",
    ),
}


_ALIAS_TO_CANONICAL: dict[str, VoiceIntent] = {
    **{defn.intent.value.lower(): defn.intent for defn in INTENT_REGISTRY.values()},
    **{defn.legacy_key.lower(): defn.intent for defn in INTENT_REGISTRY.values()},
    "record_payment": VoiceIntent.RECORD_PAYMENT,
}


def normalize_intent(raw_intent: str | VoiceIntent) -> VoiceIntent:
    """Normalize a canonical or legacy intent identifier into a VoiceIntent."""
    if isinstance(raw_intent, VoiceIntent):
        return raw_intent
    if not isinstance(raw_intent, str):
        raise ValueError(f"Unsupported intent value: {raw_intent!r}")
    cleaned = raw_intent.strip().lower()
    mapped = _ALIAS_TO_CANONICAL.get(cleaned)
    if mapped is None:
        raise ValueError(f"Unknown intent: {raw_intent!r}")
    return mapped


def to_legacy_intent(raw_intent: str | VoiceIntent) -> str:
    """Convert any canonical or legacy intent identifier to its legacy lowercase key."""
    return INTENT_REGISTRY[normalize_intent(raw_intent)].legacy_key


def get_intent_definition(raw_intent: str | VoiceIntent) -> IntentDefinition:
    """Return metadata definition for a supported intent."""
    return INTENT_REGISTRY[normalize_intent(raw_intent)]


def list_supported_intents(*, executable_only: bool = False) -> list[dict[str, Any]]:
    """Serialize all defined intents (optionally filtered to currently executable ones)."""
    items: list[dict[str, Any]] = []
    for intent in VoiceIntent:
        defn = INTENT_REGISTRY[intent]
        if executable_only and not defn.executable_in_pipeline:
            continue
        items.append(
            {
                "intent": defn.intent.value,
                "legacy_key": defn.legacy_key,
                "category": defn.category,
                "requires_confirmation": defn.requires_confirmation,
                "executable_in_pipeline": defn.executable_in_pipeline,
                "required_entities": list(defn.required_entities),
                "optional_entities": list(defn.optional_entities),
                "description": defn.description,
            }
        )
    return items
