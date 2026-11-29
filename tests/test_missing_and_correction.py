from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import database, ledger, main, pipeline


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "missing_correction.db")
    database.init_db()
    return TestClient(main.app)


def test_missing_amount_preserves_customer_type_description_and_never_guesses(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")

    def fake_extract(text: str, **_kw):
        if "konchem" in text.lower():
            return {
                "intent": "add_credit",
                "customer_name": "Ramesh",
                "amount": None,
                "items": [{"name": "biyyam", "quantity": 2.0, "unit": "kg"}],
                "confidence": "medium",
                "amount_ambiguous": True,
                "description": "Rice bag",
            }
        return {
            "intent": "unknown",
            "customer_name": None,
            "amount": None,
            "items": [],
            "confidence": "low",
            "amount_ambiguous": False,
            "description": None,
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_extract)

    initial = client.post(
        "/api/text",
        json={"text": "Ramesh ki konchem biyyam appu rayi"},
    )
    assert initial.status_code == 200
    body = initial.json()
    assert body["status"] == "clarification_required"
    assert body["missing_field"] == "amount"
    assert body["transaction"]["customer_name"] == "Ramesh"
    assert body["transaction"]["transaction_type"] == "credit"
    assert body["transaction"]["amount"] is None
    assert body["transaction"]["description"] == "Rice bag"
    assert body["transaction"]["items"][0]["name"] == "biyyam"
    pending_id = body["pending_id"]

    # Clarifying with an unclear phrase must not invent a number and keeps the same pending_id.
    unclear_followup = client.post(
        "/api/text",
        json={"text": "konchem", "pending_id": pending_id},
    )
    assert unclear_followup.status_code == 200
    unclear_body = unclear_followup.json()
    assert unclear_body["status"] == "clarification_required"
    assert unclear_body["pending_id"] == pending_id
    assert unclear_body["missing_field"] == "amount"
    assert unclear_body["transaction"]["amount"] is None

    # Supplying spoken Telugu number resolves cleanly on the same pending_id without losing details.
    resolved = client.post(
        "/api/text",
        json={"text": "vanda rupayalu", "pending_id": pending_id},
    )
    assert resolved.status_code == 200
    resolved_body = resolved.json()
    assert resolved_body["status"] == "confirmation_required"
    assert resolved_body["pending_id"] == pending_id
    assert resolved_body["customer"] == {"customer_id": ramesh_id, "customer_name": "Ramesh"}
    assert resolved_body["transaction"]["amount"] == 100
    assert resolved_body["transaction"]["description"] == "Rice bag"
    assert ledger.get_balance(ramesh_id) == 0


def test_missing_customer_preserves_amount_and_type_until_resolved(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suresh_id = ledger.add_customer("Suresh")

    def fake_extract(text: str, **_kw):
        if "collect" in text.lower():
            return {
                "intent": "add_payment",
                "customer_name": None,
                "amount": 350,
                "items": [],
                "confidence": "medium",
                "amount_ambiguous": False,
                "description": "Evening collection",
            }
        return {
            "intent": "unknown",
            "customer_name": "Suresh",
            "amount": None,
            "items": [],
            "confidence": "medium",
            "amount_ambiguous": False,
            "description": None,
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_extract)

    initial = client.post("/api/text", json={"text": "350 collect chesanu"})
    assert initial.status_code == 200
    body = initial.json()
    assert body["status"] == "clarification_required"
    assert body["missing_field"] == "customer"
    assert body["transaction"]["transaction_type"] == "payment"
    assert body["transaction"]["amount"] == 350
    assert body["transaction"]["description"] == "Evening collection"
    pending_id = body["pending_id"]

    resolved = client.post("/api/text", json={"text": "Suresh", "pending_id": pending_id})
    assert resolved.status_code == 200
    resolved_body = resolved.json()
    assert resolved_body["status"] == "confirmation_required"
    assert resolved_body["pending_id"] == pending_id
    assert resolved_body["customer"] == {"customer_id": suresh_id, "customer_name": "Suresh"}
    assert resolved_body["transaction"]["transaction_type"] == "payment"
    assert resolved_body["transaction"]["amount"] == 350
    assert resolved_body["transaction"]["description"] == "Evening collection"


def test_correct_pending_updates_customer_type_amount_and_description_before_saving(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    suresh_id = ledger.add_customer("Suresh")

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "add_credit",
            "customer_name": "Ramesh",
            "amount": 500,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": "Sugar",
        },
    )

    initial = client.post("/api/text", json={"text": "Ramesh ki 500 appu rayi"})
    assert initial.status_code == 200
    pending_id = initial.json()["pending_id"]
    assert initial.json()["status"] == "confirmation_required"

    # Nothing saved yet before Confirm.
    assert ledger.get_balance(ramesh_id) == 0
    assert ledger.get_balance(suresh_id) == 0

    # Correct customer, transaction_type, fractional amount, and description before saving.
    corrected = client.patch(
        f"/api/pending/{pending_id}",
        json={
            "customer_id": suresh_id,
            "transaction_type": "payment",
            "amount": "225.50",
            "description": "UPI cash",
        },
    )
    assert corrected.status_code == 200
    corrected_body = corrected.json()
    assert corrected_body["status"] == "confirmation_required"
    assert corrected_body["pending_id"] == pending_id
    assert corrected_body["intent"] == "add_payment"
    assert corrected_body["customer"] == {"customer_id": suresh_id, "customer_name": "Suresh"}
    assert corrected_body["transaction"]["transaction_type"] == "payment"
    assert corrected_body["transaction"]["amount"] == 225.5
    assert corrected_body["transaction"]["description"] == "UPI cash"

    # Still nothing committed until Confirm is called.
    assert ledger.get_balance(ramesh_id) == 0
    assert ledger.get_balance(suresh_id) == 0

    # Clear description cleanly before confirming.
    cleared = client.patch(
        f"/api/pending/{pending_id}",
        json={"description": ""},
    )
    assert cleared.status_code == 200
    assert cleared.json()["transaction"]["description"] is None

    # Confirm records the corrected payment on Suresh (not Ramesh).
    confirmed = client.post(f"/api/confirm/{pending_id}")
    assert confirmed.status_code == 200
    confirmed_body = confirmed.json()
    assert confirmed_body["status"] == "confirmed"
    assert confirmed_body["transaction"]["customer_id"] == suresh_id
    assert confirmed_body["transaction"]["transaction_type"] == "payment"
    assert confirmed_body["transaction"]["amount"] == 225.5
    assert confirmed_body["transaction"]["description"] is None
    assert ledger.get_balance(ramesh_id) == 0
    assert ledger.get_balance(suresh_id) == -225.5


def test_correct_pending_rejects_invalid_states_archived_customer_and_bad_inputs(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    archived_id = ledger.add_customer("Old Buyer")
    assert client.patch(f"/api/customers/{archived_id}", json={"is_active": False}).status_code == 200

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "add_credit",
            "customer_name": "Ramesh",
            "amount": 100,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": None,
        },
    )

    created = client.post("/api/text", json={"text": "Ramesh ki 100 appu"}).json()
    pending_id = created["pending_id"]

    # Empty patch payload -> 422
    assert client.patch(f"/api/pending/{pending_id}", json={}).status_code == 422
    # Non-positive amount -> 422
    assert client.patch(f"/api/pending/{pending_id}", json={"amount": "0"}).status_code == 422
    assert client.patch(f"/api/pending/{pending_id}", json={"amount": "-50"}).status_code == 422
    # Unknown customer -> 404
    assert client.patch(f"/api/pending/{pending_id}", json={"customer_id": 99999}).status_code == 404
    # Archived customer -> 409 customer_archived
    arch_res = client.patch(f"/api/pending/{pending_id}", json={"customer_id": archived_id})
    assert arch_res.status_code == 409
    assert arch_res.json()["detail"]["status"] == "customer_archived"
    # Unknown pending ID -> 404
    assert client.patch("/api/pending/99999", json={"amount": "200"}).status_code == 404

    # Cancel -> 409 cancelled on further correction
    assert client.post(f"/api/cancel/{pending_id}").status_code == 200
    cancelled_patch = client.patch(f"/api/pending/{pending_id}", json={"amount": "200"})
    assert cancelled_patch.status_code == 409
    assert cancelled_patch.json()["detail"]["status"] == "cancelled"

    # Confirmed pending -> 409 already_confirmed
    second = client.post("/api/text", json={"text": "Ramesh ki 100 appu"}).json()
    second_id = second["pending_id"]
    assert client.post(f"/api/confirm/{second_id}").status_code == 200
    confirmed_patch = client.patch(f"/api/pending/{second_id}", json={"amount": "200"})
    assert confirmed_patch.status_code == 409
    assert confirmed_patch.json()["detail"]["status"] == "already_confirmed"

    # Undo pending -> 409 correction_not_supported
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "undo_last",
            "customer_name": "Ramesh",
            "amount": None,
            "items": [],
            "confidence": "high",
            "amount_ambiguous": False,
            "description": None,
        },
    )
    undo_pending = client.post("/api/text", json={"text": "Ramesh last transaction undo chey"}).json()
    undo_patch = client.patch(f"/api/pending/{undo_pending['pending_id']}", json={"amount": "50"})
    assert undo_patch.status_code == 409
    assert undo_patch.json()["detail"]["status"] == "correction_not_supported"

    # Expired pending -> 410 expired
    third = client.post("/api/text", json={"text": "Ramesh undo"}).json()
    third_id = third["pending_id"]
    with database.get_connection() as conn, conn:
        conn.execute(
            "UPDATE pending_entries SET expires_at = '2000-01-01T00:00:00Z' WHERE id = ?",
            (third_id,),
        )
    expired_patch = client.patch(f"/api/pending/{third_id}", json={"customer_id": ramesh_id})
    assert expired_patch.status_code == 410
    assert expired_patch.json()["detail"]["status"] == "expired"
