from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import database, ledger, main


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ledger_undo.db")
    database.init_db()
    return TestClient(main.app)


def test_customer_ledger_shows_credits_payments_dates_balance_and_void_audit(
    client: TestClient,
) -> None:
    cid = ledger.add_customer("Lakshmi")

    client.post(
        f"/api/customers/{cid}/credit",
        json={
            "amount": 500,
            "description": "Rice bag",
            "transaction_date": "2026-11-28",
        },
    )
    client.post(
        f"/api/customers/{cid}/payment",
        json={
            "amount": 200,
            "description": "Partial cash",
            "transaction_date": "2026-11-29",
        },
    )
    undo_resp = client.post(
        "/api/undo",
        json={"customer_id": cid, "reason": "Wrong payment amount entered"},
    )
    assert undo_resp.status_code == 200
    assert undo_resp.json()["balance"] == 500
    voided_tx = undo_resp.json()["transaction"]
    assert voided_tx["is_voided"] == 1
    assert voided_tx["voided_at"].endswith("Z")
    assert voided_tx["void_reason"] == "Wrong payment amount entered"

    # Financial history retains all entries (never deleted) with audit trail.
    ledger_resp = client.get(f"/api/customers/{cid}/ledger")
    assert ledger_resp.status_code == 200
    body = ledger_resp.json()
    assert body["customer_name"] == "Lakshmi"
    assert body["balance"] == 500
    assert len(body["transactions"]) == 2
    assert body["transactions"][0]["transaction_type"] == "credit"
    assert body["transactions"][0]["transaction_date"] == "2026-11-28T06:30:00Z"
    assert body["transactions"][0]["is_voided"] == 0
    assert body["transactions"][1]["transaction_type"] == "payment"
    assert body["transactions"][1]["is_voided"] == 1
    assert body["transactions"][1]["void_reason"] == "Wrong payment amount entered"


def test_idempotency_key_and_expected_tx_id_prevent_duplicate_submissions(
    client: TestClient,
) -> None:
    cid = ledger.add_customer("Suresh")

    headers = {"Idempotency-Key": "submit-btn-123"}
    first = client.post(
        f"/api/customers/{cid}/credit",
        json={"amount": 350, "description": "Oil"},
        headers=headers,
    )
    second = client.post(
        f"/api/customers/{cid}/credit",
        json={"amount": 350, "description": "Oil"},
        headers=headers,
    )
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["transaction_id"] == second.json()["transaction_id"]
    assert client.get(f"/api/customers/{cid}/balance").json()["balance"] == 350
    assert len(client.get(f"/api/customers/{cid}/ledger").json()["transactions"]) == 1

    # Reusing same Idempotency-Key for a different amount is rejected cleanly.
    conflict = client.post(
        f"/api/customers/{cid}/credit",
        json={"amount": 999, "description": "Oil"},
        headers=headers,
    )
    assert conflict.status_code == 409

    # Guarded undo rejects stale/duplicate expected_transaction_id rather than voiding twice.
    tx1_id = first.json()["transaction_id"]
    tx2_id = client.post(
        f"/api/customers/{cid}/credit",
        json={"amount": 150},
    ).json()["transaction_id"]

    undo1 = client.post(
        "/api/undo",
        json={"customer_id": cid, "expected_transaction_id": tx2_id},
    )
    assert undo1.status_code == 200
    assert undo1.json()["balance"] == 350

    undo_duplicate = client.post(
        "/api/undo",
        json={"customer_id": cid, "expected_transaction_id": tx2_id},
    )
    assert undo_duplicate.status_code == 409
    # Original ₹350 credit remains untouched!
    assert client.get(f"/api/customers/{cid}/balance").json()["balance"] == 350
    assert ledger.get_transaction(tx1_id)["is_voided"] == 0


@pytest.mark.parametrize("bad_amount", [0, -1, "0", "-50.25", "1.999"])
def test_reject_zero_negative_and_invalid_amounts_over_api(
    client: TestClient, bad_amount: object
) -> None:
    cid = ledger.add_customer("Asha")
    assert (
        client.post(f"/api/customers/{cid}/credit", json={"amount": bad_amount}).status_code
        == 422
    )
    assert (
        client.post(f"/api/customers/{cid}/payment", json={"amount": bad_amount}).status_code
        == 422
    )
    assert client.get(f"/api/customers/{cid}/balance").json()["balance"] == 0


@pytest.mark.parametrize("bad_id", [0, -1, "abc"])
def test_reject_invalid_customer_ids_over_api(
    client: TestClient, bad_id: object
) -> None:
    assert client.get(f"/api/customers/{bad_id}").status_code == 422
    assert client.get(f"/api/customers/{bad_id}/balance").status_code == 422
    assert client.get(f"/api/customers/{bad_id}/ledger").status_code == 422
    assert client.post(f"/api/customers/{bad_id}/credit", json={"amount": 100}).status_code == 422
    assert client.post(f"/api/customers/{bad_id}/payment", json={"amount": 100}).status_code == 422
    if isinstance(bad_id, int):
        assert client.post("/api/undo", json={"customer_id": bad_id}).status_code == 422


def test_multiple_customers_independent_and_persist_across_app_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "restart_persist.db"
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    with TestClient(main.app) as first_boot:
        c1 = first_boot.post(
            "/api/customers", json={"name": "Ramesh", "phone": "9876543210"}
        ).json()["customer"]["id"]
        c2 = first_boot.post(
            "/api/customers", json={"name": "Lakshmi", "phone": "9123456789"}
        ).json()["customer"]["id"]

        assert (
            first_boot.post(
                f"/api/customers/{c1}/credit",
                json={"amount": "500.50", "description": "Rice"},
            ).status_code
            == 201
        )
        assert (
            first_boot.post(
                f"/api/customers/{c1}/payment",
                json={"amount": "200.25", "description": "Cash"},
            ).status_code
            == 201
        )
        assert (
            first_boot.post(
                f"/api/customers/{c2}/credit",
                json={"amount": 1000, "description": "Monthly"},
            ).status_code
            == 201
        )
        assert first_boot.post("/api/undo", json={"customer_id": c2}).status_code == 200

    # Simulate full backend restart opening the persisted SQLite database.
    with TestClient(main.app) as second_boot:
        assert second_boot.get(f"/api/customers/{c1}/balance").json()["balance"] == 300.25
        assert second_boot.get(f"/api/customers/{c2}/balance").json()["balance"] == 0

        c1_ledger = second_boot.get(f"/api/customers/{c1}/ledger").json()
        assert len(c1_ledger["transactions"]) == 2
        assert c1_ledger["balance"] == 300.25

        c2_ledger = second_boot.get(f"/api/customers/{c2}/ledger").json()
        assert len(c2_ledger["transactions"]) == 1
        assert c2_ledger["transactions"][0]["is_voided"] == 1
        assert c2_ledger["balance"] == 0

        assert second_boot.get("/api/summary/today").json() == {
            "total_credits": 500.5,
            "total_payments": 200.25,
            "transaction_count": 2,
        }
