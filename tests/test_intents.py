from fastapi.testclient import TestClient
import pytest

from backend import intents, main
from backend.intents import VoiceIntent
from backend.models import TransactionExtraction


EXPECTED_PHASE_4_INTENTS = {
    "ADD_CREDIT",
    "RECORD_PAYMENT",
    "CHECK_BALANCE",
    "CHECK_LEDGER",
    "ADD_PURCHASE_ITEM",
    "UPDATE_PURCHASE_ITEM",
    "CREATE_ORDER",
    "UPDATE_ORDER",
    "CHECK_ORDERS",
    "DAILY_SUMMARY",
    "DATE_REPORT",
    "UNDO_LAST",
    "UNKNOWN",
}


def test_all_phase4_intents_defined_and_registered() -> None:
    assert {intent.value for intent in VoiceIntent} == EXPECTED_PHASE_4_INTENTS
    assert set(intents.INTENT_REGISTRY.keys()) == set(VoiceIntent)

    for intent in VoiceIntent:
        defn = intents.get_intent_definition(intent)
        assert defn.intent is intent
        assert intents.normalize_intent(defn.legacy_key) is intent
        assert intents.normalize_intent(intent.value.lower()) is intent
        assert intents.to_legacy_intent(intent) == defn.legacy_key

    assert intents.normalize_intent("add_payment") is VoiceIntent.RECORD_PAYMENT
    assert intents.normalize_intent("RECORD_PAYMENT") is VoiceIntent.RECORD_PAYMENT
    assert intents.to_legacy_intent(VoiceIntent.RECORD_PAYMENT) == "add_payment"

    with pytest.raises(ValueError):
        intents.normalize_intent("not_a_real_intent")


def test_transaction_extraction_accepts_canonical_and_legacy_intent_names() -> None:
    upper = TransactionExtraction.model_validate(
        {
            "intent": "RECORD_PAYMENT",
            "customer_name": "Ramesh",
            "amount": 200,
            "confidence": "high",
        }
    )
    assert upper.intent == "add_payment"
    assert upper.canonical_intent is VoiceIntent.RECORD_PAYMENT

    legacy = TransactionExtraction.model_validate(
        {
            "intent": "add_credit",
            "customer_name": "Suresh",
            "amount": 500,
            "confidence": "high",
        }
    )
    assert legacy.intent == "add_credit"
    assert legacy.canonical_intent is VoiceIntent.ADD_CREDIT


def test_supported_intents_endpoint_lists_full_and_executable_catalog(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("backend.database.DATABASE_PATH", tmp_path / "intents.db")
    with TestClient(main.app) as client:
        all_resp = client.get("/api/intents")
        assert all_resp.status_code == 200
        catalog = all_resp.json()["intents"]
        assert {item["intent"] for item in catalog} == EXPECTED_PHASE_4_INTENTS

        exec_resp = client.get("/api/intents?executable_only=true")
        assert exec_resp.status_code == 200
        exec_catalog = exec_resp.json()["intents"]
        assert {item["intent"] for item in exec_catalog} == {
            "ADD_CREDIT",
            "RECORD_PAYMENT",
            "CHECK_BALANCE",
            "ADD_PURCHASE_ITEM",
            "UPDATE_PURCHASE_ITEM",
            "CREATE_ORDER",
            "UPDATE_ORDER",
            "CHECK_ORDERS",
            "DAILY_SUMMARY",
            "UNDO_LAST",
        }
