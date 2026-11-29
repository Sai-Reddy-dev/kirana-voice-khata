from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import config, database, ledger, main, pipeline


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "credit_entries.db")
    database.init_db()
    return TestClient(main.app)


def test_prompt_includes_tenglish_credit_examples_and_standalone_rupayalu() -> None:
    prompt_text = config.EXTRACT_SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
    assert "Ramesh ki 500 rupayalu appu rayi." in prompt_text
    assert "Ramesh ki 1000 rupees credit add chey." in prompt_text
    assert pipeline._parse_standalone_amount("500 rupayalu") == 500
    assert pipeline._parse_standalone_amount("1000 rupees") == 1000


@pytest.mark.parametrize(
    ("command_text", "expected_amount", "expected_desc"),
    [
        ("Ramesh ki 500 rupayalu appu rayi.", 500, None),
        ("Ramesh ki 1000 rupees credit add chey.", 1000, None),
    ],
)
def test_voice_text_credit_commands_record_customer_amount_description_and_date(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    command_text: str,
    expected_amount: int,
    expected_desc: str | None,
) -> None:
    customer_id = ledger.add_customer("Ramesh")
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "add_credit",
            "customer_name": "Ramesh",
            "amount": expected_amount,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": expected_desc,
        },
    )

    submit = client.post("/api/text", json={"text": command_text})
    assert submit.status_code == 200
    pending = submit.json()
    assert pending["status"] == "confirmation_required"
    assert pending["transaction"]["transaction_type"] == "credit"
    assert pending["transaction"]["amount"] == expected_amount

    confirmed = client.post(f"/api/confirm/{pending['pending_id']}")
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["status"] == "confirmed"
    assert body["balance"] == expected_amount
    assert body["transaction"]["customer_id"] == customer_id
    assert body["transaction"]["amount"] == expected_amount
    assert body["transaction"]["description"] == expected_desc
    assert body["transaction"]["transaction_date"].endswith("Z")
    assert body["transaction"]["created_at"] == body["transaction"]["transaction_date"]


def test_direct_credit_endpoint_records_description_fractional_amount_and_date(
    client: TestClient,
) -> None:
    customer_id = ledger.add_customer("Ramesh")

    resp = client.post(
        f"/api/customers/{customer_id}/credit",
        json={
            "amount": "250.50",
            "description": "Toor dal & oil",
            "transaction_date": "2026-11-28",
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "created"
    assert data["balance"] == 250.5
    assert data["transaction"]["amount"] == 250.5
    assert data["transaction"]["description"] == "Toor dal & oil"
    # Noon IST 2026-11-28 maps cleanly to 2026-11-28T06:30:00Z.
    assert data["transaction"]["transaction_date"] == "2026-11-28T06:30:00Z"

    # Without description or date, description stays None and date defaults to current UTC ISO.
    resp2 = client.post(
        f"/api/customers/{customer_id}/credit",
        json={"amount": 100, "description": "   "},
    )
    assert resp2.status_code == 201
    assert resp2.json()["balance"] == 350.5
    assert resp2.json()["transaction"]["description"] is None
    assert resp2.json()["transaction"]["transaction_date"].endswith("Z")

    # Archived or unknown customer rejections.
    assert client.post("/api/customers/999/credit", json={"amount": 100}).status_code == 404
    client.patch(f"/api/customers/{customer_id}", json={"is_active": False})
    archived_resp = client.post(
        f"/api/customers/{customer_id}/credit", json={"amount": 100}
    )
    assert archived_resp.status_code == 409
    assert archived_resp.json()["detail"]["status"] == "customer_archived"
