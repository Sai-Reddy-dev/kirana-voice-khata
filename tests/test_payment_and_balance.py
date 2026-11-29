from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import config, database, ledger, main, models, pipeline


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "payment_balance.db")
    database.init_db()
    return TestClient(main.app)


def test_prompt_includes_tenglish_payment_examples() -> None:
    prompt_text = config.EXTRACT_SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
    assert "Ramesh 200 rupees ichadu." in prompt_text
    assert "Suresh daggara 500 collect chesanu." in prompt_text


@pytest.mark.parametrize(
    ("customer_name", "command_text", "initial_credit", "payment_amount", "expected_balance"),
    [
        ("Ramesh", "Ramesh 200 rupees ichadu.", 500, 200, 300),
        ("Suresh", "Suresh daggara 500 collect chesanu.", 800, 500, 300),
    ],
)
def test_voice_text_payment_commands_update_balance(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    customer_name: str,
    command_text: str,
    initial_credit: int,
    payment_amount: int,
    expected_balance: int,
) -> None:
    customer_id = ledger.add_customer(customer_name)
    ledger.add_credit(customer_id, initial_credit)

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "add_payment",
            "customer_name": customer_name,
            "amount": payment_amount,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": None,
        },
    )

    submit = client.post("/api/text", json={"text": command_text})
    assert submit.status_code == 200
    pending = submit.json()
    assert pending["status"] == "confirmation_required"
    assert pending["transaction"]["transaction_type"] == "payment"
    assert pending["transaction"]["amount"] == payment_amount

    confirmed = client.post(f"/api/confirm/{pending['pending_id']}")
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["balance"] == expected_balance


def test_direct_payment_and_server_side_balance_calculation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Gemini extraction schema has no balance field; Python always calculates balance.
    assert "balance" not in models.TransactionExtraction.model_fields

    customer_id = ledger.add_customer("Ramesh")
    c_resp = client.post(
        f"/api/customers/{customer_id}/credit",
        json={"amount": 500, "description": "Groceries"},
    )
    assert c_resp.status_code == 201
    assert c_resp.json()["balance"] == 500

    p_resp = client.post(
        f"/api/customers/{customer_id}/payment",
        json={
            "amount": 200,
            "description": "Cash payment",
            "transaction_date": "2026-11-29",
        },
    )
    assert p_resp.status_code == 201
    p_data = p_resp.json()
    assert p_data["balance"] == 300
    assert p_data["transaction"]["transaction_type"] == "payment"
    assert p_data["transaction"]["amount"] == 200
    assert p_data["transaction"]["transaction_date"] == "2026-11-29T06:30:00Z"

    bal_resp = client.get(f"/api/customers/{customer_id}/balance")
    assert bal_resp.status_code == 200
    assert bal_resp.json() == {
        "customer_id": customer_id,
        "customer_name": "Ramesh",
        "balance": 300,
    }

    # Even if mocked Gemini payload attempts to include an extra 'balance' key,
    # check_balance computes balance strictly from valid ledger entries.
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "check_balance",
            "customer_name": "Ramesh",
            "amount": None,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": None,
            "balance": 999999,
        },
    )
    check_resp = client.post("/api/text", json={"text": "Ramesh balance entha?"})
    assert check_resp.status_code == 200
    assert check_resp.json()["status"] == "balance"
    assert check_resp.json()["balance"] == 300

    # Voiding the ₹200 payment restores ₹500 due.
    assert client.post("/api/undo", json={"customer_id": customer_id}).status_code == 200
    assert client.get(f"/api/customers/{customer_id}/balance").json()["balance"] == 500

    # Unknown and archived customer checks.
    assert client.get("/api/customers/999/balance").status_code == 404
    assert client.post("/api/customers/999/payment", json={"amount": 50}).status_code == 404
    client.patch(f"/api/customers/{customer_id}", json={"is_active": False})
    archived_resp = client.post(
        f"/api/customers/{customer_id}/payment", json={"amount": 50}
    )
    assert archived_resp.status_code == 409
    assert archived_resp.json()["detail"]["status"] == "customer_archived"
