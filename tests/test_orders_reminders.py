from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from backend import database, ledger, main, resolver


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "orders_test.db")
    database.init_db()
    return TestClient(main.app)


def test_customer_management_honorific_review_and_archiving(client: TestClient) -> None:
    # Optional non-unique phone numbers are allowed.
    r1 = client.post(
        "/api/customers",
        json={"name": "Ramesh", "phone": "9876543210", "notes": "Regular"},
    )
    assert r1.status_code == 201
    c1 = r1.json()["customer"]
    assert c1["phone"] == "9876543210"
    assert c1["is_active"] is True

    # Honorific-equivalent name flags for shopkeeper review instead of auto-merging.
    r2 = client.post(
        "/api/customers",
        json={"name": "Ramesh anna", "phone": "9876543210"},
    )
    assert r2.status_code == 409
    assert r2.json()["detail"]["status"] == "similar_customers_found"
    assert r2.json()["detail"]["similar_customers"][0]["customer_id"] == c1["id"]

    # Confirming creates a separate customer even with the same phone number.
    r2_confirmed = client.post(
        "/api/customers",
        json={"name": "Ramesh anna", "phone": "9876543210", "confirm_similar": True},
    )
    assert r2_confirmed.status_code == 201
    c2 = r2_confirmed.json()["customer"]
    assert c2["id"] != c1["id"]
    assert c2["phone"] == "9876543210"

    # NFKC + case/whitespace duplicate check stays consistent.
    dup = client.post("/api/customers", json={"name": "  ｒａｍｅｓｈ  "})
    assert dup.status_code == 409

    # Edit + archive customer.
    patched = client.patch(
        f"/api/customers/{c2['id']}",
        json={"notes": "Moved away", "is_active": False},
    )
    assert patched.status_code == 200
    assert patched.json()["customer"]["is_active"] is False
    assert patched.json()["customer"]["archived_at"] is not None

    active_list = client.get("/api/customers").json()["customers"]
    assert [c["id"] for c in active_list] == [c1["id"]]

    full_list = client.get("/api/customers?include_archived=true").json()["customers"]
    assert [c["id"] for c in full_list] == [c1["id"], c2["id"]]

    # Archived customers are excluded from resolver and rejected for new orders/transactions.
    assert resolver.resolve_customer("Ramesh anna")["matches"][0]["customer_id"] == c1["id"]
    with pytest.raises(ledger.ArchivedCustomerError):
        ledger.add_credit(c2["id"], 100)

    order_denied = client.post(
        "/api/orders",
        json={
            "customer_id": c2["id"],
            "items": [{"item_name": "Rice", "quantity": "1", "unit": "kg", "unit_price": "60"}],
        },
    )
    assert order_denied.status_code == 409
    assert order_denied.json()["detail"]["code"] == "customer_archived"

    # Reactivating restores eligibility and ledger metadata includes customer_name.
    reactivated = client.patch(f"/api/customers/{c2['id']}", json={"is_active": True})
    assert reactivated.status_code == 200
    assert reactivated.json()["customer"]["is_active"] is True
    assert reactivated.json()["customer"]["archived_at"] is None

    ledger_resp = client.get(f"/api/customers/{c2['id']}/ledger")
    assert ledger_resp.status_code == 200
    assert ledger_resp.json()["customer_name"] == "Ramesh anna"
    assert ledger_resp.json()["is_active"] is True


def test_order_lifecycle_single_original_billing_void_before_cancel_and_audited_rebill(
    client: TestClient,
) -> None:
    cid = ledger.add_customer("Sita")

    # Order must have at least 1 item.
    empty_resp = client.post("/api/orders", json={"customer_id": cid, "items": []})
    assert empty_resp.status_code == 422

    create_resp = client.post(
        "/api/orders",
        json={
            "customer_id": cid,
            "items": [
                {"item_name": "Toor Dal", "quantity": "0.5", "unit": "kg", "unit_price": "155"},
                {"item_name": "Oil", "quantity": "1", "unit": "litre", "unit_price": "120.50"},
            ],
            "notes": "Evening delivery",
            "confirm": False,
        },
    )
    assert create_resp.status_code == 201
    order = create_resp.json()["order"]
    order_id = order["id"]
    assert order["status"] == "draft"
    assert order["billing_status"] == "unbilled"
    # 0.5 * 155 + 1 * 120.50 = 77.50 + 120.50 = 198
    assert order["total_amount"] == 198
    assert order["items"][0]["line_total"] == 77.5
    assert order["items"][1]["line_total"] == 120.5

    # Advance order status.
    pack_resp = client.patch(f"/api/orders/{order_id}", json={"status": "packed"})
    assert pack_resp.status_code == 200
    assert pack_resp.json()["order"]["status"] == "packed"

    # Bill the order once -> creates 'original' credit transaction.
    bill_resp = client.post(f"/api/orders/{order_id}/bill")
    assert bill_resp.status_code == 200
    bill_data = bill_resp.json()
    orig_tx_id = bill_data["transaction"]["id"]
    assert bill_data["transaction"]["billing_kind"] == "original"
    assert bill_data["transaction"]["amount"] == 198
    assert bill_data["order"]["billing_status"] == "billed"
    assert bill_data["order"]["billed_transaction_id"] == orig_tx_id
    assert ledger.get_balance(cid) == 198

    # Second bill is rejected.
    dup_bill = client.post(f"/api/orders/{order_id}/bill")
    assert dup_bill.status_code == 409
    assert dup_bill.json()["detail"]["code"] == "order_already_billed"

    # Cancellation of billed order is blocked until linked credit is explicitly voided.
    cancel_blocked = client.post(f"/api/orders/{order_id}/cancel")
    assert cancel_blocked.status_code == 409
    assert cancel_blocked.json()["detail"]["code"] == "order_billing_active"

    # Explicitly void billing.
    void_resp = client.post(
        f"/api/orders/{order_id}/void-billing",
        json={"reason": "Customer revised quantity"},
    )
    assert void_resp.status_code == 200
    assert void_resp.json()["order"]["billing_status"] == "billing_voided"
    assert ledger.get_balance(cid) == 0

    # Even after voiding, original billing endpoint cannot create a second original credit.
    second_orig_api = client.post(f"/api/orders/{order_id}/bill")
    assert second_orig_api.status_code == 409
    assert second_orig_api.json()["detail"]["code"] == "rebill_required"

    # DB partial unique index also prevents a second 'original' transaction for this order.
    with closing(database.get_connection()) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO transactions (
                    customer_id, transaction_type, amount_paise, order_id, billing_kind
                )
                VALUES (?, 'credit', 19800, ?, 'original')
                """,
                (cid, order_id),
            )

    # Rebill requires a non-blank reason.
    bad_rebill = client.post(f"/api/orders/{order_id}/rebill", json={"reason": "   "})
    assert bad_rebill.status_code == 422

    rebill_resp = client.post(
        f"/api/orders/{order_id}/rebill",
        json={"reason": "Confirmed replacement items"},
    )
    assert rebill_resp.status_code == 200
    rebill_data = rebill_resp.json()
    rebill_tx_id = rebill_data["transaction"]["id"]
    assert rebill_tx_id != orig_tx_id
    assert rebill_data["transaction"]["billing_kind"] == "rebill"
    assert rebill_data["order"]["billing_status"] == "rebilled"
    assert rebill_data["order"]["billed_transaction_id"] == orig_tx_id
    assert rebill_data["order"]["latest_transaction_id"] == rebill_tx_id
    assert len(rebill_data["order"]["billing_events"]) == 3
    assert ledger.get_balance(cid) == 198

    # Voiding via existing /api/undo voids the rebilled tx and syncs order billing_status.
    undo_resp = client.post("/api/undo", json={"customer_id": cid})
    assert undo_resp.status_code == 200
    assert client.get(f"/api/orders/{order_id}").json()["order"]["billing_status"] == "billing_voided"
    assert ledger.get_balance(cid) == 0

    # Now order cancellation succeeds and retains order + items permanently.
    cancel_ok = client.post(f"/api/orders/{order_id}/cancel")
    assert cancel_ok.status_code == 200
    cancelled_order = cancel_ok.json()["order"]
    assert cancelled_order["status"] == "cancelled"
    assert cancelled_order["order_number"].startswith("ORD-")
    assert len(cancelled_order["items"]) == 2

    # Deleting order rows directly is restricted by FK ON DELETE RESTRICT.
    with closing(database.get_connection()) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM orders WHERE id = ?", (order_id,))


def test_purchase_reminders_crud(client: TestClient) -> None:
    created = client.post(
        "/api/reminders",
        json={
            "item_name": "Sugar",
            "quantity": "25.50",
            "unit": "kg",
            "reminder_date": "2026-12-01",
            "notes": "Morning wholesale market",
        },
    )
    assert created.status_code == 201
    reminder = created.json()["reminder"]
    assert reminder["quantity"] == "25.5"
    assert reminder["status"] == "pending"

    listed = client.get("/api/reminders?status=pending").json()["reminders"]
    assert len(listed) == 1
    assert listed[0]["id"] == reminder["id"]

    completed = client.patch(
        f"/api/reminders/{reminder['id']}",
        json={"status": "completed", "quantity": "30"},
    )
    assert completed.status_code == 200
    updated = completed.json()["reminder"]
    assert updated["status"] == "completed"
    assert updated["quantity"] == "30"
