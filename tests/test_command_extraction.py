from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from backend import database, extractor, main, money
from backend.intents import VoiceIntent
from backend.models import CommandExtraction


def test_command_extraction_validates_credit_and_order_examples() -> None:
    credit = CommandExtraction.model_validate(
        {
            "intent": "ADD_CREDIT",
            "customer_name": "  Ramesh ",
            "amount": 500,
            "confidence": "high",
        }
    )
    assert credit.intent is VoiceIntent.ADD_CREDIT
    assert credit.customer_name == "Ramesh"
    assert credit.amount == 500
    assert credit.to_transaction_extraction().intent == "add_credit"

    ref_ist = datetime(2026, 11, 29, 10, 0, tzinfo=money.IST_TIMEZONE)
    order = CommandExtraction.model_validate(
        {
            "intent": "CREATE_ORDER",
            "customer_name": "Lakshmi",
            "required_date": "Repu",
            "items": [{"name": "Chocolate cake", "quantity": 2, "unit": "kg"}],
            "confidence": "high",
        }
    )
    assert order.intent is VoiceIntent.CREATE_ORDER
    assert order.customer_name == "Lakshmi"
    assert order.required_date == "tomorrow"
    assert order.resolve_required_date(reference=ref_ist) == "2026-11-30"
    assert order.items[0].name == "Chocolate cake"
    assert order.items[0].quantity == 2
    assert order.items[0].unit == "kg"


def test_command_extraction_schema_and_extract_command_with_mocked_gemini(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = CommandExtraction.model_json_schema()
    assert "exclusiveMinimum" not in schema["properties"]["amount"]

    order_payload = {
        "intent": "CREATE_ORDER",
        "customer_name": "Lakshmi",
        "amount": None,
        "items": [{"name": "chocolate cake", "quantity": 2, "unit": "kg"}],
        "required_date": "tomorrow",
        "transaction_date": None,
        "report_date": None,
        "order_id": None,
        "order_status": "pending",
        "purchase_status": None,
        "confidence": "high",
        "amount_ambiguous": False,
        "description": None,
        "notes": None,
    }
    captured: dict[str, object] = {}

    class FakeModels:
        def generate_content(self, **kwargs: object) -> SimpleNamespace:
            captured.update(kwargs)
            return SimpleNamespace(parsed=order_payload, text=None)

    class FakeClient:
        def __init__(self, *, api_key: str) -> None:
            self.models = FakeModels()

    monkeypatch.setattr(extractor, "load_dotenv", lambda **kwargs: None)
    monkeypatch.setattr(extractor.genai, "Client", FakeClient)
    monkeypatch.setenv("GEMINI_API_KEY", "test-api-key")

    extracted = extractor.extract_command(
        "Repu Lakshmi ki 2 kg chocolate cake order note chey."
    )
    assert isinstance(extracted, CommandExtraction)
    assert extracted.intent is VoiceIntent.CREATE_ORDER
    assert extracted.customer_name == "Lakshmi"
    assert extracted.required_date == "tomorrow"
    assert extracted.items[0].name == "chocolate cake"
    assert captured["config"].response_schema is CommandExtraction
    assert (
        "Repu Lakshmi ki 2 kg chocolate cake order note chey."
        in captured["config"].system_instruction
    )

    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "extract_api.db")
    with TestClient(main.app) as client:
        api_resp = client.post(
            "/api/extract",
            json={"text": "Repu Lakshmi ki 2 kg chocolate cake order note chey."},
        )
        assert api_resp.status_code == 200
        body = api_resp.json()
        assert body["extraction"]["intent"] == "CREATE_ORDER"
        assert body["extraction"]["customer_name"] == "Lakshmi"
        assert body["extraction"]["required_date"] == "tomorrow"
        assert body["resolved_required_date"] is not None
        assert body["extraction"]["items"][0]["name"] == "chocolate cake"
        assert body["extraction"]["items"][0]["quantity"] == 2
        assert body["extraction"]["items"][0]["unit"] == "kg"


def test_extract_command_missing_key_and_malformed_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "extract_nokey.db")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(extractor, "load_dotenv", lambda **kwargs: None)

    with TestClient(main.app) as client:
        resp = client.post("/api/extract", json={"text": "Ramesh ki 500 rupayalu appu rayi."})
        assert resp.status_code == 503
        assert resp.json()["detail"]["error"] == "gemini_not_configured"

    # Two malformed Gemini outputs degrade safely to VoiceIntent.UNKNOWN.
    class BadModels:
        def generate_content(self, **_kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(parsed=None, text="{invalid-json")

    class BadClient:
        def __init__(self, *, api_key: str) -> None:
            self.models = BadModels()

    monkeypatch.setattr(extractor.genai, "Client", BadClient)
    monkeypatch.setenv("GEMINI_API_KEY", "test-api-key")
    fallback = extractor.extract_command("random gibberish")
    assert fallback.intent is VoiceIntent.UNKNOWN
    assert fallback.amount_ambiguous is True
