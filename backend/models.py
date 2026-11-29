from decimal import Decimal
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .intents import VoiceIntent, normalize_intent, to_legacy_intent
from .money import (
    normalize_quantity_text,
    resolve_relative_date,
    resolve_transaction_timestamp,
    rupees_to_paise,
)


_DATE_YYYY_MM_DD = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Item(BaseModel):
    name: str
    quantity: float | None = None
    unit: str | None = None

    @field_validator("quantity")
    @classmethod
    def require_positive_quantity(cls, value: float | None) -> float | None:
        if value is not None and not value > 0:
            raise ValueError("quantity must be positive")
        return value


class TransactionExtraction(BaseModel):
    intent: Literal[
        "add_credit",
        "add_payment",
        "check_balance",
        "daily_summary",
        "undo_last",
        "unknown",
    ]
    customer_name: str | None = None
    amount: int | None = None
    items: list[Item] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"]
    amount_ambiguous: bool = False
    description: str | None = None

    @field_validator("intent", mode="before")
    @classmethod
    def normalize_extraction_intent(cls, value: object) -> object:
        if isinstance(value, str):
            try:
                return to_legacy_intent(value)
            except ValueError:
                return value
        return value

    @field_validator("amount")
    @classmethod
    def require_positive_amount(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("amount must be positive")
        return value

    @property
    def canonical_intent(self) -> VoiceIntent:
        return normalize_intent(self.intent)

    def to_command_extraction(self) -> "CommandExtraction":
        return CommandExtraction(
            intent=self.canonical_intent,
            customer_name=self.customer_name,
            amount=self.amount,
            items=list(self.items),
            confidence=self.confidence,
            amount_ambiguous=self.amount_ambiguous,
            description=self.description,
        )


class CommandExtraction(BaseModel):
    """Structured Phase 4 extraction model spanning ledger, order, purchase, and report intents."""

    intent: VoiceIntent
    customer_name: str | None = None
    amount: float | int | None = None
    items: list[Item] = Field(default_factory=list)
    required_date: str | None = None
    transaction_date: str | None = None
    report_date: str | None = None
    order_id: int | None = None
    order_status: Literal[
        "draft", "pending", "packed", "ready", "delivered", "cancelled"
    ] | None = None
    purchase_status: Literal["pending", "completed", "cancelled"] | None = None
    confidence: Literal["high", "medium", "low"] = "medium"
    amount_ambiguous: bool = False
    description: str | None = None
    notes: str | None = None
    special_instructions: str | None = None

    @field_validator("intent", mode="before")
    @classmethod
    def normalize_command_intent(cls, value: object) -> VoiceIntent:
        if isinstance(value, VoiceIntent):
            return value
        if isinstance(value, str):
            return normalize_intent(value)
        raise ValueError("intent must be a supported VoiceIntent")

    @field_validator("customer_name", "description", "notes", "special_instructions", mode="before")
    @classmethod
    def trim_optional_text(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        raise ValueError("text field must be a string")

    @field_validator("amount")
    @classmethod
    def validate_positive_command_amount(cls, value: float | int | None) -> float | int | None:
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError("amount must be numeric")
        if value <= 0:
            raise ValueError("amount must be positive")
        return int(value) if float(value).is_integer() else value

    @field_validator("order_id")
    @classmethod
    def validate_positive_order_id(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("order_id must be positive")
        return value

    @field_validator("required_date", "transaction_date", "report_date", mode="before")
    @classmethod
    def normalize_command_dates(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            lowered = stripped.lower()
            if lowered in {"repu", "రేపు", "tomorrow"}:
                return "tomorrow"
            if lowered in {"ivala", "eeroju", "ఈరోజు", "ఇవాళ", "today"}:
                return "today"
            if lowered in {"ninna", "నిన్న", "yesterday"}:
                return "yesterday"
            resolve_relative_date(stripped)
            return stripped
        raise ValueError("date must be a string")

    def resolve_required_date(self, reference=None) -> str | None:
        return resolve_relative_date(self.required_date, reference=reference)

    def resolve_report_date(self, reference=None) -> str | None:
        return resolve_relative_date(self.report_date, reference=reference)

    def to_transaction_extraction(self) -> TransactionExtraction:
        legacy = to_legacy_intent(self.intent)
        if legacy not in {
            "add_credit",
            "add_payment",
            "check_balance",
            "daily_summary",
            "undo_last",
            "unknown",
        }:
            legacy = "unknown"
        int_amount = int(self.amount) if isinstance(self.amount, (int, float)) and float(self.amount).is_integer() else None
        return TransactionExtraction(
            intent=legacy,
            customer_name=self.customer_name,
            amount=int_amount,
            items=list(self.items),
            confidence=self.confidence,
            amount_ambiguous=self.amount_ambiguous,
            description=self.description,
        )


class CustomerCreate(BaseModel):
    name: str = Field(min_length=1)
    phone: str | None = None
    notes: str | None = None
    confirm_similar: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def trim_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("phone", mode="before")
    @classmethod
    def normalize_phone(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            if len(stripped) < 10:
                raise ValueError("phone must have at least 10 characters")
            return stripped
        raise ValueError("phone must be a string")


class CustomerUpdate(BaseModel):
    name: str | None = None
    phone: str | None = None
    notes: str | None = None
    is_active: bool | None = None
    confirm_similar: bool = False

    @field_validator("name", mode="before")
    @classmethod
    def trim_optional_name(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            if not trimmed:
                raise ValueError("name must not be blank")
            return trimmed
        return value

    @field_validator("phone", mode="before")
    @classmethod
    def validate_optional_phone(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            if len(stripped) < 10:
                raise ValueError("phone must have at least 10 characters")
            return stripped
        raise ValueError("phone must be a string")


class TransactionCreate(BaseModel):
    customer_id: int = Field(gt=0)
    transaction_type: Literal["credit", "payment"]
    amount: int | Decimal | str
    description: str | None = None
    transaction_date: str | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def validate_positive_rupee_amount(
        cls, value: object
    ) -> object:
        rupees_to_paise(value, allow_zero=False)  # type: ignore[arg-type]
        return value

    @field_validator("transaction_date", mode="before")
    @classmethod
    def validate_transaction_date(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            resolve_transaction_timestamp(stripped)
            return stripped
        raise ValueError("transaction_date must be a string")


class LedgerEntryCreate(BaseModel):
    amount: int | Decimal | str
    description: str | None = None
    transaction_date: str | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def validate_positive_rupee_amount(cls, value: object) -> object:
        rupees_to_paise(value, allow_zero=False)  # type: ignore[arg-type]
        return value

    @field_validator("description", mode="before")
    @classmethod
    def trim_entry_description(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        raise ValueError("description must be a string")

    @field_validator("transaction_date", mode="before")
    @classmethod
    def validate_entry_date(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            resolve_transaction_timestamp(stripped)
            return stripped
        raise ValueError("transaction_date must be a string")


CreditEntryCreate = LedgerEntryCreate
PaymentEntryCreate = LedgerEntryCreate


class CustomerMatch(BaseModel):
    customer_id: int = Field(gt=0)
    customer_name: str
    score: float


class CustomerResolution(BaseModel):
    status: Literal["matched", "multiple_matches", "not_found"]
    matches: list[CustomerMatch] = Field(default_factory=list)


class PurchaseReminderCreate(BaseModel):
    item_name: str = Field(min_length=1)
    quantity: int | Decimal | str | None = None
    unit: str | None = None
    reminder_date: str | None = None
    notes: str | None = None
    confirm_duplicate: bool = False

    @field_validator("item_name", mode="before")
    @classmethod
    def trim_item_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("quantity", mode="before")
    @classmethod
    def validate_optional_quantity(cls, value: object) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_quantity_text(value)  # type: ignore[arg-type]

    @field_validator("reminder_date")
    @classmethod
    def validate_reminder_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if not _DATE_YYYY_MM_DD.fullmatch(stripped):
            raise ValueError("reminder_date must be YYYY-MM-DD")
        return stripped


class PurchaseReminderUpdate(BaseModel):
    item_name: str | None = None
    quantity: int | Decimal | str | None = None
    unit: str | None = None
    reminder_date: str | None = None
    status: Literal["pending", "completed", "cancelled"] | None = None
    notes: str | None = None

    @field_validator("item_name", mode="before")
    @classmethod
    def trim_opt_item_name(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            if not trimmed:
                raise ValueError("item_name must not be blank")
            return trimmed
        return value

    @field_validator("quantity", mode="before")
    @classmethod
    def validate_opt_quantity(cls, value: object) -> str | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return normalize_quantity_text(value)  # type: ignore[arg-type]

    @field_validator("reminder_date")
    @classmethod
    def validate_opt_reminder_date(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if not _DATE_YYYY_MM_DD.fullmatch(stripped):
            raise ValueError("reminder_date must be YYYY-MM-DD")
        return stripped


class OrderItemInput(BaseModel):
    item_name: str = Field(min_length=1)
    quantity: int | Decimal | str
    unit: str | None = None
    unit_price: int | Decimal | str | None = None

    @field_validator("item_name", mode="before")
    @classmethod
    def trim_order_item_name(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("quantity", mode="before")
    @classmethod
    def validate_order_quantity(cls, value: object) -> str:
        return normalize_quantity_text(value)  # type: ignore[arg-type]

    @field_validator("unit_price", mode="before")
    @classmethod
    def validate_unit_price(cls, value: object) -> int | None:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        return rupees_to_paise(value, allow_zero=True)  # type: ignore[arg-type]


class OrderCreate(BaseModel):
    customer_id: int | None = Field(default=None, gt=0)
    customer_name: str | None = None
    customer_phone: str | None = None
    items: list[OrderItemInput] = Field(min_length=1)
    order_date: str | None = None
    required_date: str | None = None
    notes: str | None = None
    special_instructions: str | None = None
    confirm: bool = True

    @field_validator("customer_name", mode="before")
    @classmethod
    def trim_guest_name(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        raise ValueError("customer_name must be a string")

    @field_validator("customer_phone", mode="before")
    @classmethod
    def validate_guest_phone(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            if len(stripped) < 10:
                raise ValueError("customer_phone must be at least 10 characters when provided")
            return stripped
        raise ValueError("customer_phone must be a string")

    @model_validator(mode="after")
    def require_customer_id_or_name(self) -> "OrderCreate":
        if self.customer_id is None and not self.customer_name:
            raise ValueError("Either customer_id or customer_name is required")
        return self

    @field_validator("order_date", "required_date", mode="before")
    @classmethod
    def validate_order_dates(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            return resolve_relative_date(stripped)
        raise ValueError("order date must be a string")

    @field_validator("notes", "special_instructions", mode="before")
    @classmethod
    def trim_order_notes(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        raise ValueError("order note text must be a string")


class OrderUpdate(BaseModel):
    items: list[OrderItemInput] | None = None
    status: Literal[
        "draft", "pending", "packed", "ready", "delivered", "cancelled"
    ] | None = None
    order_date: str | None = None
    required_date: str | None = None
    notes: str | None = None
    special_instructions: str | None = None

    @field_validator("order_date", "required_date", mode="before")
    @classmethod
    def validate_opt_order_dates(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            return resolve_relative_date(stripped)
        raise ValueError("order date must be a string")

    @field_validator("notes", "special_instructions", mode="before")
    @classmethod
    def trim_opt_order_notes(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        raise ValueError("order note text must be a string")


class OrderRebillRequest(BaseModel):
    reason: str = Field(min_length=1)

    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class PendingCorrection(BaseModel):
    customer_id: int | None = Field(default=None, gt=0)
    transaction_type: Literal["credit", "payment"] | None = None
    amount: int | Decimal | str | None = None
    description: str | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def validate_optional_rupee_amount(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            raise ValueError("amount must not be blank")
        rupees_to_paise(value, allow_zero=False)  # type: ignore[arg-type]
        return value

    @field_validator("description", mode="before")
    @classmethod
    def trim_correction_description(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else None
        raise ValueError("description must be a string")
