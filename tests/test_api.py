from contextlib import closing
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend import database, ledger, pipeline
from backend.main import app
from backend.models import TransactionExtraction


@pytest.fixture
def client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "api_test.db")
    with TestClient(app) as test_client:
        yield test_client


def _extraction(**overrides: Any) -> TransactionExtraction:
    data: dict[str, Any] = {
        "intent": "add_credit",
        "customer_name": "Asha",
        "amount": 250,
        "items": [{"name": "rice", "quantity": 2, "unit": "kg"}],
        "confidence": "high",
        "amount_ambiguous": False,
        "description": "rice",
    }
    data.update(overrides)
    return TransactionExtraction.model_validate(data)


def _mock_extraction(
    monkeypatch: pytest.MonkeyPatch,
    extraction: TransactionExtraction,
) -> None:
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _: extraction,
    )


def test_credit_is_saved_only_after_confirmation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    _mock_extraction(monkeypatch, _extraction())

    extracted = client.post("/api/text", json={"text": "Asha bought rice"})

    assert extracted.status_code == 200
    assert extracted.json()["status"] == "confirmation_required"
    assert ledger.get_customer_ledger(customer_id) == []

    confirmed = client.post(
        f"/api/confirm/{extracted.json()['pending_id']}"
    )

    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["balance"] == 250
    assert confirmed.json()["transaction"]["description"] == "rice"
    assert confirmed.json()["transaction"]["customer_id"] == customer_id
    assert len(ledger.get_customer_ledger(customer_id)) == 1


def test_payment_confirmation_updates_balance(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    ledger.add_credit(customer_id, 500)
    _mock_extraction(
        monkeypatch,
        _extraction(intent="add_payment", amount=150, description="cash"),
    )

    pending = client.post("/api/text", json={"text": "Asha paid 150"})
    assert pending.status_code == 200
    assert ledger.get_balance(customer_id) == 500

    confirmed = client.post(f"/api/confirm/{pending.json()['pending_id']}")

    assert confirmed.status_code == 200
    assert confirmed.json()["balance"] == 350
    assert confirmed.json()["transaction"]["transaction_type"] == "payment"


def test_balance_query_is_read_only(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    ledger.add_credit(customer_id, 400)
    _mock_extraction(
        monkeypatch,
        _extraction(intent="check_balance", amount=None, items=[]),
    )

    response = client.post("/api/text", json={"text": "What does Asha owe?"})

    assert response.status_code == 200
    assert response.json()["balance"] == 400
    assert len(ledger.get_customer_ledger(customer_id)) == 1


def test_multiple_matches_remain_unresolved_until_customer_selected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_id = ledger.add_customer("Suresh Kumar")
    second_id = ledger.add_customer("Suresh Reddy")
    extraction_calls = 0

    def extract(_: str) -> TransactionExtraction:
        nonlocal extraction_calls
        extraction_calls += 1
        return _extraction(customer_name="Suresh")

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", extract)
    pending = client.post("/api/text", json={"text": "Suresh bought rice"})

    assert pending.status_code == 200
    assert pending.json()["status"] == "clarification_required"
    assert {match["customer_id"] for match in pending.json()["matches"]} == {
        first_id,
        second_id,
    }
    assert ledger.get_customer_ledger(first_id) == []
    assert ledger.get_customer_ledger(second_id) == []

    pending_id = pending.json()["pending_id"]
    selected = client.post(
        f"/api/pending/{pending_id}/customer",
        json={"customer_id": second_id},
    )
    assert selected.status_code == 200
    assert selected.json()["status"] == "confirmation_required"

    confirmed = client.post(f"/api/confirm/{pending_id}")
    assert confirmed.status_code == 200
    assert confirmed.json()["transaction"]["customer_id"] == second_id
    assert extraction_calls == 1


def test_customer_selection_rejects_id_outside_original_candidates(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger.add_customer("Suresh Kumar")
    ledger.add_customer("Suresh Reddy")
    _mock_extraction(monkeypatch, _extraction(customer_name="Suresh"))
    pending = client.post("/api/text", json={"text": "Suresh bought rice"})
    pending_id = pending.json()["pending_id"]

    response = client.post(
        f"/api/pending/{pending_id}/customer",
        json={"customer_id": 999},
    )

    assert response.status_code == 422
    assert response.json()["detail"]["status"] == "invalid_customer_selection"
    assert ledger.get_customer_ledger(1) == []
    assert ledger.get_customer_ledger(2) == []


def test_daily_summary_endpoint_is_read_only(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_extraction(
        monkeypatch,
        _extraction(
            intent="daily_summary",
            customer_name=None,
            amount=None,
            items=[],
        ),
    )

    response = client.get("/api/summary/today")
    text_response = client.post(
        "/api/text",
        json={"text": "How was today?"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "total_credits": 0,
        "total_payments": 0,
        "transaction_count": 0,
    }
    assert text_response.status_code == 200
    assert text_response.json()["status"] == "daily_summary"
    assert ledger.list_customers() == []


def test_read_only_api_requests_do_not_mutate_database(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    transaction_id = ledger.add_credit(customer_id, 200, "rice")

    def counts() -> tuple[int, int, int]:
        with closing(database.get_connection()) as connection:
            row = connection.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM customers),
                    (SELECT COUNT(*) FROM transactions),
                    (SELECT COUNT(*) FROM pending_entries)
                """
            ).fetchone()
        return (int(row[0]), int(row[1]), int(row[2]))

    before = counts()
    _mock_extraction(
        monkeypatch,
        _extraction(intent="check_balance", amount=None, items=[]),
    )
    assert client.post("/api/text", json={"text": "Asha balance"}).status_code == 200
    _mock_extraction(
        monkeypatch,
        _extraction(
            intent="daily_summary",
            customer_name=None,
            amount=None,
            items=[],
        ),
    )
    assert client.post("/api/text", json={"text": "Today's summary"}).status_code == 200
    assert client.get("/api/customers").status_code == 200
    assert client.get(f"/api/customers/{customer_id}/ledger").status_code == 200
    assert client.get("/api/summary/today").status_code == 200

    assert counts() == before
    assert ledger.get_customer_ledger(customer_id)[0]["id"] == transaction_id


def test_cancel_pending_prevents_confirmation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    _mock_extraction(monkeypatch, _extraction())
    pending = client.post("/api/text", json={"text": "Asha bought rice"})
    pending_id = pending.json()["pending_id"]

    cancelled = client.post(f"/api/cancel/{pending_id}")
    confirmation = client.post(f"/api/confirm/{pending_id}")

    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert confirmation.status_code == 409
    assert confirmation.json()["detail"]["status"] == "cancelled"
    assert ledger.get_customer_ledger(customer_id) == []


def test_repeated_confirmation_returns_conflict_without_duplicate(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    _mock_extraction(monkeypatch, _extraction())
    pending = client.post("/api/text", json={"text": "Asha bought rice"})
    pending_id = pending.json()["pending_id"]

    first = client.post(f"/api/confirm/{pending_id}")
    second = client.post(f"/api/confirm/{pending_id}")

    assert first.status_code == 200
    assert second.status_code == 409
    assert second.json()["detail"]["status"] == "already_confirmed"
    assert len(ledger.get_customer_ledger(customer_id)) == 1


def test_cancellation_after_confirmation_is_rejected(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    _mock_extraction(monkeypatch, _extraction())
    pending = client.post("/api/text", json={"text": "Asha bought rice"})
    pending_id = pending.json()["pending_id"]

    confirmation = client.post(f"/api/confirm/{pending_id}")
    cancellation = client.post(f"/api/cancel/{pending_id}")

    assert confirmation.status_code == 200
    assert cancellation.status_code == 409
    assert cancellation.json()["detail"]["status"] == "already_confirmed"
    assert len(ledger.get_customer_ledger(customer_id)) == 1


def test_undo_voids_without_deleting_ledger_history(
    client: TestClient,
) -> None:
    customer_id = ledger.add_customer("Asha")
    transaction_id = ledger.add_credit(customer_id, 300, "groceries")

    response = client.post("/api/undo", json={"customer_id": customer_id})

    assert response.status_code == 200
    assert response.json()["status"] == "voided"
    assert response.json()["transaction_id"] == transaction_id
    assert response.json()["balance"] == 0
    history = ledger.get_customer_ledger(customer_id)
    assert len(history) == 1
    assert history[0]["id"] == transaction_id
    assert history[0]["is_voided"] == 1


def test_undo_voids_latest_active_transaction_and_retains_all_history(
    client: TestClient,
) -> None:
    customer_id = ledger.add_customer("Asha")
    first_id = ledger.add_credit(customer_id, 100, "first")
    second_id = ledger.add_payment(customer_id, 30, "second")
    third_id = ledger.add_credit(customer_id, 50, "third")
    ledger.void_last(customer_id)

    response = client.post("/api/undo", json={"customer_id": customer_id})

    assert response.status_code == 200
    assert response.json()["transaction_id"] == second_id
    history = ledger.get_customer_ledger(customer_id)
    assert [entry["id"] for entry in history] == [
        first_id,
        second_id,
        third_id,
    ]
    assert [entry["is_voided"] for entry in history] == [0, 1, 1]


def test_customer_list_and_ledger_routes(
    client: TestClient,
) -> None:
    customer_id = ledger.add_customer("Asha")
    ledger.add_credit(customer_id, 125, "rice")

    customers = client.get("/api/customers")
    customer_ledger = client.get(f"/api/customers/{customer_id}/ledger")

    assert customers.status_code == 200
    assert [customer["name"] for customer in customers.json()["customers"]] == [
        "Asha"
    ]
    assert customer_ledger.status_code == 200
    assert customer_ledger.json()["balance"] == 125
    assert customer_ledger.json()["transactions"][0]["description"] == "rice"


def test_unknown_customer_is_not_created_from_text(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_extraction(
        monkeypatch,
        _extraction(customer_name="New Customer"),
    )

    response = client.post(
        "/api/text",
        json={"text": "New Customer bought rice"},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "customer_creation_confirmation"
    assert response.json()["interaction_state"] == "customer_creation_confirmation"
    assert response.json()["question"] == (
        "New Customer అనే కస్టమర్ లేరు. కొత్త కస్టమర్‌గా సృష్టించాలా?"
    )
    assert ledger.list_customers() == []


def test_text_confirmation_creates_customer_then_requires_transaction_confirmation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_extraction(monkeypatch, _extraction(customer_name="Ramu"))
    initial = client.post("/api/text", json={"text": "Ramu owes 500"})
    creation_pending_id = initial.json()["pending_id"]

    created = client.post(
        "/api/text",
        json={"text": "అవును", "pending_id": creation_pending_id},
    )

    assert created.status_code == 200
    assert created.json()["status"] == "confirmation_required"
    assert created.json()["pending_id"] != creation_pending_id
    assert created.json()["customer_creation_pending_id"] == creation_pending_id
    customer_id = created.json()["customer"]["customer_id"]
    assert ledger.get_customer_ledger(customer_id) == []

    confirmed = client.post(
        "/api/text",
        json={"text": "avunu", "pending_id": created.json()["pending_id"]},
    )
    duplicate = client.post(
        "/api/text",
        json={"text": "avunu", "pending_id": created.json()["pending_id"]},
    )

    assert confirmed.json()["status"] == "confirmed"
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["status"] == "already_confirmed"
    assert len(ledger.get_customer_ledger(customer_id)) == 1


def test_text_vaddu_cancels_missing_customer_request(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _mock_extraction(monkeypatch, _extraction(customer_name="Ramu"))
    pending = client.post("/api/text", json={"text": "Ramu owes 500"})

    cancelled = client.post(
        "/api/text",
        json={
            "text": "వద్దు",
            "pending_id": pending.json()["pending_id"],
        },
    )

    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert ledger.list_customers() == []
    with closing(database.get_connection()) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM transactions"
        ).fetchone()[0] == 0


def test_text_confirmation_requires_a_pending_id(client: TestClient) -> None:
    response = client.post("/api/text", json={"text": "avunu"})

    assert response.status_code == 409
    assert response.json()["detail"]["status"] == "pending_id_required"


def test_invalid_text_request_returns_validation_error(client: TestClient) -> None:
    assert client.post("/api/text", json={"text": "  "}).status_code == 422


def test_missing_api_resources_return_not_found(client: TestClient) -> None:
    assert client.post("/api/confirm/999").status_code == 404
    assert client.get("/api/customers/999/ledger").status_code == 404
    assert client.post("/api/undo", json={"customer_id": 999}).status_code == 404


def test_internal_database_errors_are_not_returned_to_clients(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_confirmation(_: int) -> dict[str, Any]:
        raise sqlite3.OperationalError(
            "private database path and internal query"
        )

    monkeypatch.setattr(pipeline, "confirm_pending", fail_confirmation)
    with TestClient(app, raise_server_exceptions=False) as quiet_client:
        response = quiet_client.post("/api/confirm/1")

    assert response.status_code == 500
    assert "private database path" not in response.text
    assert "internal query" not in response.text
    assert "Traceback" not in response.text


def test_text_clarification_flow_for_missing_amount_and_confirmation(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Sita")
    _mock_extraction(
        monkeypatch,
        _extraction(customer_name="Sita", amount=None, amount_ambiguous=False),
    )

    initial = client.post("/api/text", json={"text": "Sita bought rice on credit"})
    assert initial.status_code == 200
    assert initial.json()["status"] == "clarification_required"
    pending_id = initial.json()["pending_id"]

    clarified = client.post(
        "/api/text",
        json={"text": "250", "pending_id": pending_id},
    )
    assert clarified.status_code == 200
    assert clarified.json()["status"] == "confirmation_required"
    assert clarified.json()["pending_id"] == pending_id
    assert clarified.json()["transaction"]["amount"] == 250
    assert ledger.get_customer_ledger(customer_id) == []

    confirmed = client.post(
        "/api/text",
        json={"text": "అవును", "pending_id": pending_id},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["balance"] == 250
    assert len(ledger.get_customer_ledger(customer_id)) == 1


def test_text_clarification_cancellation_and_expired_entry(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Sita")
    _mock_extraction(
        monkeypatch,
        _extraction(customer_name=None, amount=300),
    )

    initial = client.post("/api/text", json={"text": "300 credit"})
    pending_id = initial.json()["pending_id"]

    cancelled = client.post(
        "/api/text",
        json={"text": "వద్దు", "pending_id": pending_id},
    )
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert ledger.get_customer_ledger(customer_id) == []

    second = client.post("/api/text", json={"text": "300 credit"})
    expired_id = second.json()["pending_id"]
    with closing(database.get_connection()) as connection, connection:
        connection.execute(
            "UPDATE pending_entries SET created_at = datetime('now', '-6 minutes') WHERE id = ?",
            (expired_id,),
        )
    expired_followup = client.post(
        "/api/text",
        json={"text": "Sita", "pending_id": expired_id},
    )
    assert expired_followup.status_code == 410
    assert expired_followup.json()["detail"]["status"] == "expired"


def test_text_undo_last_voids_intended_customer_and_handles_no_transactions(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mohan_id = ledger.add_customer("మోహన్")
    sita_id = ledger.add_customer("సీత")
    ledger.add_credit(mohan_id, 600, "groceries")
    ledger.add_payment(mohan_id, 100, "cash")
    ledger.add_credit(sita_id, 250, "rice")

    _mock_extraction(
        monkeypatch,
        _extraction(
            intent="undo_last",
            customer_name="మోహన్",
            amount=None,
            items=[],
            description=None,
        ),
    )

    pending = client.post(
        "/api/text",
        json={"text": "మోహన్ చివరి లావాదేవీ రద్దు చేయి"},
    )
    assert pending.status_code == 200
    assert pending.json()["status"] == "confirmation_required"
    assert pending.json()["intent"] == "undo_last"
    assert pending.json()["transaction"]["amount"] == 100
    assert ledger.get_balance(mohan_id) == 500

    confirmed = client.post(
        "/api/text",
        json={"text": "అవును", "pending_id": pending.json()["pending_id"]},
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["status"] == "voided"
    assert confirmed.json()["balance"] == 600
    assert ledger.get_balance(sita_id) == 250

    repeat_confirm = client.post(
        f"/api/confirm/{pending.json()['pending_id']}",
    )
    assert repeat_confirm.status_code == 409
    assert ledger.get_balance(mohan_id) == 600

    empty_id = ledger.add_customer("కవిత")
    _mock_extraction(
        monkeypatch,
        _extraction(
            intent="undo_last",
            customer_name="కవిత",
            amount=None,
            items=[],
            description=None,
        ),
    )
    nothing = client.post("/api/text", json={"text": "undo last"})
    assert nothing.status_code == 200
    assert nothing.json()["status"] == "nothing_to_undo"
    assert ledger.get_customer_ledger(empty_id) == []


def test_multiple_matches_payment_and_undo_preserve_pending_id(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_id = ledger.add_customer("Suresh Kumar")
    second_id = ledger.add_customer("Suresh Reddy")
    ledger.add_credit(first_id, 500, "initial")
    ledger.add_credit(second_id, 700, "initial")

    # Payment disambiguation
    _mock_extraction(
        monkeypatch,
        _extraction(
            intent="add_payment",
            customer_name="Suresh",
            amount=200,
            items=[],
            description="cash",
        ),
    )
    payment_pending = client.post("/api/text", json={"text": "Suresh paid 200"})
    assert payment_pending.status_code == 200
    assert payment_pending.json()["status"] == "clarification_required"
    payment_pending_id = payment_pending.json()["pending_id"]

    selected_payment = client.post(
        f"/api/pending/{payment_pending_id}/customer",
        json={"customer_id": second_id},
    )
    assert selected_payment.status_code == 200
    assert selected_payment.json()["status"] == "confirmation_required"
    assert selected_payment.json()["pending_id"] == payment_pending_id

    confirmed_payment = client.post(f"/api/confirm/{payment_pending_id}")
    assert confirmed_payment.status_code == 200
    assert confirmed_payment.json()["balance"] == 500
    assert ledger.get_balance(first_id) == 500

    # Undo disambiguation
    _mock_extraction(
        monkeypatch,
        _extraction(
            intent="undo_last",
            customer_name="Suresh",
            amount=None,
            items=[],
            description=None,
        ),
    )
    undo_pending = client.post("/api/text", json={"text": "Suresh undo last"})
    assert undo_pending.status_code == 200
    assert undo_pending.json()["status"] == "clarification_required"
    assert undo_pending.json()["intent"] == "undo_last"
    undo_pending_id = undo_pending.json()["pending_id"]

    selected_undo = client.post(
        f"/api/pending/{undo_pending_id}/customer",
        json={"customer_id": second_id},
    )
    assert selected_undo.status_code == 200
    assert selected_undo.json()["status"] == "confirmation_required"
    assert selected_undo.json()["intent"] == "undo_last"
    assert selected_undo.json()["pending_id"] == undo_pending_id
    assert selected_undo.json()["transaction"]["amount"] == 200

    confirmed_undo = client.post(f"/api/confirm/{undo_pending_id}")
    assert confirmed_undo.status_code == 200
    assert confirmed_undo.json()["status"] == "voided"
    assert ledger.get_balance(second_id) == 700
    assert ledger.get_balance(first_id) == 500


def test_expired_pending_entry_rejected_during_customer_selection(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger.add_customer("Suresh Kumar")
    second_id = ledger.add_customer("Suresh Reddy")
    _mock_extraction(monkeypatch, _extraction(customer_name="Suresh"))

    pending = client.post("/api/text", json={"text": "Suresh bought rice"})
    pending_id = pending.json()["pending_id"]
    with closing(database.get_connection()) as connection, connection:
        connection.execute(
            "UPDATE pending_entries SET created_at = datetime('now', '-6 minutes') WHERE id = ?",
            (pending_id,),
        )

    expired = client.post(
        f"/api/pending/{pending_id}/customer",
        json={"customer_id": second_id},
    )
    assert expired.status_code == 410
    assert expired.json()["detail"]["status"] == "expired"


def test_clarification_followed_by_disambiguation_retains_pending_id(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_id = ledger.add_customer("Suresh Kumar")
    second_id = ledger.add_customer("Suresh Reddy")
    _mock_extraction(
        monkeypatch,
        _extraction(customer_name="Suresh", amount=None, amount_ambiguous=False),
    )

    initial = client.post("/api/text", json={"text": "Suresh bought rice"})
    pending_id = initial.json()["pending_id"]
    assert initial.json()["status"] == "clarification_required"

    with_amount = client.post(
        "/api/text",
        json={"text": "250", "pending_id": pending_id},
    )
    assert with_amount.status_code == 200
    assert with_amount.json()["status"] == "clarification_required"
    assert with_amount.json()["pending_id"] == pending_id
    assert {m["customer_id"] for m in with_amount.json()["matches"]} == {
        first_id,
        second_id,
    }

    selected = client.post(
        f"/api/pending/{pending_id}/customer",
        json={"customer_id": first_id},
    )
    assert selected.status_code == 200
    assert selected.json()["status"] == "confirmation_required"
    assert selected.json()["pending_id"] == pending_id
    assert client.post(f"/api/confirm/{pending_id}").json()["balance"] == 250


def test_repeated_cancellation_and_cancel_edge_cases(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    customer_id = ledger.add_customer("Asha")
    _mock_extraction(monkeypatch, _extraction())

    # First cancel returns 200 cancelled; repeated cancels return 409 already_cancelled
    pending_id = client.post("/api/text", json={"text": "Asha bought rice"}).json()["pending_id"]
    first_cancel = client.post(f"/api/cancel/{pending_id}")
    second_cancel = client.post(f"/api/cancel/{pending_id}")
    text_repeat_cancel = client.post(
        "/api/text",
        json={"text": "వద్దు", "pending_id": pending_id},
    )
    assert first_cancel.status_code == 200
    assert first_cancel.json()["status"] == "cancelled"
    assert second_cancel.status_code == 409
    assert second_cancel.json()["detail"]["status"] == "already_cancelled"
    assert text_repeat_cancel.status_code == 409
    assert text_repeat_cancel.json()["detail"]["status"] == "already_cancelled"

    # Unknown pending ID returns 404
    missing = client.post("/api/cancel/99999")
    assert missing.status_code == 404
    assert missing.json()["detail"]["status"] == "not_found"

    # Expired pending entry returns 410
    expired_id = client.post("/api/text", json={"text": "Asha bought rice"}).json()["pending_id"]
    with closing(database.get_connection()) as connection, connection:
        connection.execute(
            "UPDATE pending_entries SET created_at = datetime('now', '-6 minutes') WHERE id = ?",
            (expired_id,),
        )
    expired_cancel = client.post(f"/api/cancel/{expired_id}")
    assert expired_cancel.status_code == 410
    assert expired_cancel.json()["detail"]["status"] == "expired"

    # Cancellation during amount clarification & customer disambiguation
    _mock_extraction(
        monkeypatch,
        _extraction(customer_name="Asha", amount=None, amount_ambiguous=False),
    )
    clarify_id = client.post("/api/text", json={"text": "Asha bought rice"}).json()["pending_id"]
    assert client.post(f"/api/cancel/{clarify_id}").status_code == 200
    assert client.post(f"/api/cancel/{clarify_id}").status_code == 409

    ledger.add_customer("Suresh Kumar")
    ledger.add_customer("Suresh Reddy")
    _mock_extraction(monkeypatch, _extraction(customer_name="Suresh"))
    disambig_id = client.post("/api/text", json={"text": "Suresh bought rice"}).json()["pending_id"]
    assert client.post(f"/api/cancel/{disambig_id}").status_code == 200
    assert client.post(f"/api/cancel/{disambig_id}").status_code == 409
    assert ledger.get_customer_ledger(customer_id) == []
