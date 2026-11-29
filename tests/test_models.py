from decimal import Decimal
import pytest
from pydantic import ValidationError

from backend.models import (
    CustomerCreate,
    CustomerUpdate,
    Item,
    OrderCreate,
    OrderItemInput,
    OrderRebillRequest,
    OrderUpdate,
    PurchaseReminderCreate,
    PurchaseReminderUpdate,
    TransactionCreate,
    TransactionExtraction,
)


def _extraction(**overrides: object) -> TransactionExtraction:
    data: dict[str, object] = {
        "intent": "add_credit",
        "confidence": "high",
        "amount": 100,
        "items": [{"name": "rice", "quantity": 2}],
    }
    data.update(overrides)
    return TransactionExtraction.model_validate(data)


def test_positive_amount_and_quantity_are_accepted() -> None:
    result = _extraction()

    assert result.amount == 100
    assert result.items[0].quantity == 2


@pytest.mark.parametrize("amount", [0, -1])
def test_nonpositive_amount_is_rejected(amount: int) -> None:
    with pytest.raises(ValidationError):
        _extraction(amount=amount)


@pytest.mark.parametrize("quantity", [0, -1])
def test_nonpositive_quantity_is_rejected(quantity: int) -> None:
    with pytest.raises(ValidationError):
        Item(name="rice", quantity=quantity)


def test_null_amount_and_quantity_are_accepted() -> None:
    result = _extraction(amount=None, items=[{"name": "rice", "quantity": None}])

    assert result.amount is None
    assert result.items[0].quantity is None


def test_amount_and_quantity_json_schema_has_no_exclusive_minimum() -> None:
    schema = TransactionExtraction.model_json_schema()

    assert "exclusiveMinimum" not in schema["properties"]["amount"]
    assert "exclusiveMinimum" not in schema["$defs"]["Item"]["properties"]["quantity"]


def test_customer_and_transaction_models_creation_and_validation() -> None:
    c = CustomerCreate(name="  Lakshmi  ", phone=" 9876543210 ", notes="Regular")
    assert c.name == "Lakshmi"
    assert c.phone == "9876543210"
    assert c.confirm_similar is False

    c_no_phone = CustomerCreate(name="Ravi", phone="   ")
    assert c_no_phone.phone is None

    with pytest.raises(ValidationError):
        CustomerCreate(name="   ")
    with pytest.raises(ValidationError):
        CustomerCreate(name="Ravi", phone="12345")

    u = CustomerUpdate(name="  New Name ", is_active=False)
    assert u.name == "New Name"
    assert u.is_active is False

    tx = TransactionCreate(
        customer_id=1,
        transaction_type="credit",
        amount=Decimal("22.50"),
        description="dal",
    )
    assert tx.amount == Decimal("22.50")

    with pytest.raises(ValidationError):
        TransactionCreate(customer_id=1, transaction_type="credit", amount=12.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        TransactionCreate(customer_id=1, transaction_type="payment", amount="0")


def test_order_and_reminder_models_creation_and_validation() -> None:
    item = OrderItemInput(item_name="  Sugar ", quantity="0.500", unit="kg", unit_price="45.50")
    assert item.item_name == "Sugar"
    assert item.quantity == "0.5"
    assert item.unit_price == 4550

    order = OrderCreate(customer_id=1, items=[item], confirm=False)
    assert order.confirm is False
    assert len(order.items) == 1

    with pytest.raises(ValidationError):
        OrderCreate(customer_id=1, items=[])

    with pytest.raises(ValidationError):
        OrderRebillRequest(reason="   ")
    rebill = OrderRebillRequest(reason="  Revised weight  ")
    assert rebill.reason == "Revised weight"

    update = OrderUpdate(status="packed", notes="Ready soon")
    assert update.status == "packed"

    rem = PurchaseReminderCreate(
        item_name="  Toor Dal ",
        quantity="10.00",
        unit="kg",
        reminder_date="2026-12-05",
    )
    assert rem.item_name == "Toor Dal"
    assert rem.quantity == "10"

    with pytest.raises(ValidationError):
        PurchaseReminderCreate(item_name="Rice", reminder_date="05-12-2026")
    rem_upd = PurchaseReminderUpdate(status="completed", quantity="12.5")
    assert rem_upd.quantity == "12.5"
