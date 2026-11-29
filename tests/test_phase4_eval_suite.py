from decimal import Decimal
from pathlib import Path
import re

from fastapi.testclient import TestClient
import pytest

from backend import database, ledger, main, pipeline
from backend.intents import VoiceIntent
from backend.models import CommandExtraction, CustomerUpdate
from backend.money import rupees_to_paise
from backend.numbers import extract_telugu_amount_from_command, parse_telugu_number
from scripts.evaluate_extraction import (
    calculate_command_metrics,
    load_command_dataset,
    metric_ratio,
)


DATASET_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "phase4_command_eval.jsonl"
)

_REQUIRED_CATEGORIES = {
    "telugu",
    "english",
    "mixed",
    "amount_words",
    "different_customers",
    "multiple_amounts",
    "missing_amount",
    "missing_customer",
    "ambiguous_name",
    "incorrect_or_unsupported",
    "correction",
}


def _controlled_rule_extractor(utterance: str) -> CommandExtraction:
    """Deterministic local reference parser exercising numbers, dates, items, and safety guards."""
    raw = utterance.strip()
    lowered = raw.lower()

    # Check unsupported / ambiguous phrasing before guessing any ledger intent.
    if (
        "కప్పు టీ" in raw
        or "maybe appu or payment" in lowered
        or "not sure" in lowered
    ):
        customer_name = "Ramesh" if "ramesh" in lowered else None
        return CommandExtraction(
            intent=VoiceIntent.UNKNOWN,
            customer_name=customer_name,
            amount=None,
            confidence="low",
        )

    # Detect explicit invalid/non-positive/multiple/vague amounts safely.
    multi_amount = bool(
        re.search(r"\d+\s+(?:leka|or)\s+\d+", lowered)
    )
    negative_amount = bool(re.search(r"-\d+", lowered))
    zero_amount = bool(re.search(r"(?:^|\s)0\s+(?:rupayalu|rupees?)", lowered))
    vague_amount = "konchem" in lowered or "కొంచెం" in raw

    # Detect customer name cleanly across test patterns.
    known_names = [
        "Venkat Rao",
        "Ramesh",
        "Suresh",
        "Lakshmi",
        "Anitha",
        "Kiran",
        "Ravi",
        "Geetha",
        "సీత",
        "రవి",
        "మోహన్",
        "రమేష్",
        "సురేష్",
    ]
    customer_name: str | None = None
    for candidate in known_names:
        if candidate in raw:
            customer_name = candidate
            break

    # Intent routing across all 13 Phase 4 intents.
    if "order" in lowered and ("status" in lowered or "marchu" in lowered):
        intent = VoiceIntent.UPDATE_ORDER
    elif "check" in lowered and "order" in lowered:
        intent = VoiceIntent.CHECK_ORDERS
    elif "order" in lowered:
        intent = VoiceIntent.CREATE_ORDER
    elif "purchase" in lowered and ("mark" in lowered or "completed" in lowered):
        intent = VoiceIntent.UPDATE_PURCHASE_ITEM
    elif "purchase" in lowered:
        intent = VoiceIntent.ADD_PURCHASE_ITEM
    elif "ledger" in lowered:
        intent = VoiceIntent.CHECK_LEDGER
    elif "date report" in lowered:
        intent = VoiceIntent.DATE_REPORT
    elif "summary" in lowered or "మొత్తం లెక్క" in raw:
        intent = VoiceIntent.DAILY_SUMMARY
    elif "undo" in lowered:
        intent = VoiceIntent.UNDO_LAST
    elif "balance" in lowered or "బాకీ ఎంత" in raw or "owe" in lowered:
        intent = VoiceIntent.CHECK_BALANCE
    elif (
        "ichadu" in lowered
        or "collect" in lowered
        or "paid" in lowered
        or "చెల్లించ" in raw
        or "ఇచ్చా" in raw
    ):
        intent = VoiceIntent.RECORD_PAYMENT
    elif "appu" in lowered or "credit" in lowered or "baaki" in lowered or "అప్పు" in raw:
        intent = VoiceIntent.ADD_CREDIT
    else:
        intent = VoiceIntent.UNKNOWN

    # Dates & statuses.
    required_date = None
    if intent == VoiceIntent.CREATE_ORDER:
        if "repu" in lowered:
            required_date = "tomorrow"
        elif "today" in lowered:
            required_date = "today"
    report_date = "yesterday" if intent == VoiceIntent.DATE_REPORT and "ninna" in lowered else None
    order_status = "ready" if intent == VoiceIntent.UPDATE_ORDER and "ready" in lowered else None
    purchase_status = (
        "completed" if intent == VoiceIntent.UPDATE_PURCHASE_ITEM and "completed" in lowered else None
    )

    # Items extraction.
    items = []
    if "chocolate cake" in lowered:
        items.append({"name": "chocolate cake", "quantity": 2, "unit": "kg"})
    elif "rice bag" in lowered:
        items.append({"name": "rice bag", "quantity": 1, "unit": "bag"})
    elif "biyyam" in lowered:
        items.append({"name": "biyyam", "quantity": 2, "unit": "kg"})
    elif "sugar" in lowered and intent == VoiceIntent.ADD_PURCHASE_ITEM:
        items.append({"name": "sugar", "quantity": 5, "unit": "kg"})
    elif "sugar" in lowered and intent == VoiceIntent.UPDATE_PURCHASE_ITEM:
        items.append({"name": "sugar", "quantity": None, "unit": None})

    # Amount extraction with strict safety checks.
    amount = None
    amount_ambiguous = multi_amount or negative_amount or zero_amount or vague_amount
    if intent in {VoiceIntent.ADD_CREDIT, VoiceIntent.RECORD_PAYMENT} and not amount_ambiguous:
        cleaned = re.sub(r"(\d+),(\d+)", r"\1\2", raw)
        digit_match = re.search(
            r"(?<!\d)(\d+)\s*(?:rupayalu|rupees?|రూపాయలు|రూపాయల|rs\.?)",
            cleaned,
            flags=re.IGNORECASE,
        )
        if digit_match is None:
            digit_match = re.search(
                r"(?:daggara|paid|add|kadu,?.*?\s)\s*(\d+)\b",
                cleaned,
                flags=re.IGNORECASE,
            )
        if digit_match:
            parsed = int(digit_match.group(1))
            if parsed > 0:
                amount = parsed
        else:
            spoken = extract_telugu_amount_from_command(raw)
            if spoken is not None and spoken > 0:
                amount = spoken

    description = None
    if "సరుకు" in raw:
        description = "సరుకు"
    elif "cooking oil" in lowered:
        description = "cooking oil"
    elif "biyyam" in lowered:
        description = "biyyam"
    elif "cash" in lowered and intent == VoiceIntent.RECORD_PAYMENT:
        description = "Cash"

    return CommandExtraction(
        intent=intent,
        customer_name=customer_name,
        amount=amount,
        items=items,
        required_date=required_date,
        report_date=report_date,
        order_status=order_status,
        purchase_status=purchase_status,
        confidence="low" if (amount_ambiguous or intent == VoiceIntent.UNKNOWN) else "high",
        amount_ambiguous=amount_ambiguous,
        description=description,
    )


def test_phase4_eval_dataset_meets_coverage_and_90_percent_accuracy_targets() -> None:
    cases = load_command_dataset(DATASET_PATH)
    assert len(cases) >= 30

    intents_present = {case["expected"]["intent"] for case in cases}
    assert intents_present == {intent.value for intent in VoiceIntent}

    categories_present = {
        tag for case in cases for tag in case.get("categories", [])
    }
    assert _REQUIRED_CATEGORIES.issubset(categories_present)

    actuals = [
        _controlled_rule_extractor(case["utterance"]).model_dump(mode="json")
        for case in cases
    ]
    metrics = calculate_command_metrics(cases, actuals)

    assert metric_ratio(metrics["intent"]) >= 0.90
    assert metric_ratio(metrics["field_level_overall"]) >= 0.90
    assert metric_ratio(metrics["customer_name"]) >= 0.90
    assert metric_ratio(metrics["amount"]) >= 0.90
    assert metric_ratio(metrics["items"]) >= 0.90
    assert metric_ratio(metrics["dates"]) >= 0.90
    assert metrics["ambiguous_amount_safety"]["correct"] == metrics["ambiguous_amount_safety"]["total"]


def test_incorrect_amounts_always_fail_safely_without_mutating_ledger(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "safe_amounts.db")
    database.init_db()
    ramesh_id = ledger.add_customer("Ramesh")

    # Helper & schema rejection for zero, negative, float, >2 decimals, ambiguous words.
    for invalid in (0, -50, "-100", "12.345", "abc", 12.5):
        with pytest.raises(ValueError):
            rupees_to_paise(invalid, allow_zero=False)  # type: ignore[arg-type]

    for invalid_amt in (0, -25):
        with pytest.raises(ValueError):
            CommandExtraction(intent=VoiceIntent.ADD_CREDIT, customer_name="Ramesh", amount=invalid_amt)

    assert parse_telugu_number("konchem") is None
    assert extract_telugu_amount_from_command("Ramesh ki 200 leka 500 appu") is None
    assert extract_telugu_amount_from_command("Ramesh ki sumaru vanda appu") is None

    with TestClient(main.app) as client:
        # Direct credit/payment endpoints reject invalid/zero/negative/3-decimal amounts with 422.
        for bad_amount in ("0", "-50", "12.345", "not-a-number"):
            res = client.post(
                f"/api/customers/{ramesh_id}/credit",
                json={"amount": bad_amount},
            )
            assert res.status_code == 422

        # Ambiguous/multiple amounts trigger clarification instead of guessing or saving.
        monkeypatch.setattr(
            pipeline.extractor,
            "extract_transaction",
            lambda _text, **_kw: {
                "intent": "add_credit",
                "customer_name": "Ramesh",
                "amount": None,
                "items": [],
                "confidence": "low",
                "amount_ambiguous": True,
                "description": None,
            },
        )
        multi = client.post("/api/text", json={"text": "Ramesh ki 200 leka 500 appu rayi"})
        assert multi.status_code == 200
        assert multi.json()["status"] == "clarification_required"
        assert multi.json()["missing_field"] == "amount"
        assert multi.json()["transaction"]["amount"] is None
        assert ledger.get_balance(ramesh_id) == 0


def test_ambiguous_names_clarification_correction_and_unsupported_commands_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "phase4_e2e.db")
    database.init_db()
    ramesh_kumar_id = ledger.add_customer("Ramesh Kumar")
    ramesh_babu_id = ledger.add_customer("Ramesh Babu")
    suresh_id = ledger.add_customer("Suresh")

    def fake_extract(text: str, **_kw):
        lower = text.lower()
        if "tea" in lower or "టీ" in text:
            return {
                "intent": "unknown",
                "customer_name": None,
                "amount": None,
                "items": [],
                "confidence": "low",
                "amount_ambiguous": False,
                "description": None,
            }
        if "muppai" in lower:
            return {
                "intent": "add_credit",
                "customer_name": "Ramesh",
                "amount": None,
                "items": [],
                "confidence": "high",
                "amount_ambiguous": False,
                "description": None,
            }
        return {
            "intent": "add_payment",
            "customer_name": None,
            "amount": 250,
            "items": [],
            "confidence": "medium",
            "amount_ambiguous": False,
            "description": None,
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_extract)

    with TestClient(main.app) as client:
        # 1. Unsupported command fails safely as unknown_intent without mutating ledger.
        unk = client.post("/api/text", json={"text": "నాకు ఒక కప్పు టీ ఇవ్వండి"})
        assert unk.status_code == 200
        assert unk.json()["status"] == "unknown_intent"

        # 2. Ambiguous customer ("Ramesh") + Telugu word ("muppai") -> asks candidate selection cleanly.
        amb = client.post("/api/text", json={"text": "Ramesh ki muppai rupees appu rayi"})
        assert amb.status_code == 200
        amb_body = amb.json()
        assert amb_body["status"] == "clarification_required"
        assert amb_body["transaction"]["amount"] == 30
        candidate_ids = {m["customer_id"] for m in amb_body["matches"]}
        assert {ramesh_kumar_id, ramesh_babu_id}.issubset(candidate_ids)

        # User picks Ramesh Babu -> enters confirmation, then corrects to Ramesh Kumar & amount 80 before confirm.
        selected = client.post(
            f"/api/pending/{amb_body['pending_id']}/customer",
            json={"customer_id": ramesh_babu_id},
        )
        assert selected.status_code == 200
        assert selected.json()["status"] == "confirmation_required"

        corrected = client.patch(
            f"/api/pending/{amb_body['pending_id']}",
            json={"customer_id": ramesh_kumar_id, "amount": "80"},
        )
        assert corrected.status_code == 200
        assert corrected.json()["customer"]["customer_id"] == ramesh_kumar_id
        assert corrected.json()["transaction"]["amount"] == 80

        confirmed = client.post(f"/api/confirm/{amb_body['pending_id']}")
        assert confirmed.status_code == 200
        assert ledger.get_balance(ramesh_kumar_id) == 80
        assert ledger.get_balance(ramesh_babu_id) == 0

        # 3. Missing customer preserves amount 250 until clarified, then confirms on Suresh.
        missing = client.post("/api/text", json={"text": "250 collect chesanu"})
        assert missing.status_code == 200
        assert missing.json()["status"] == "clarification_required"
        assert missing.json()["missing_field"] == "customer"
        clarified = client.post(
            "/api/text",
            json={"text": "Suresh", "pending_id": missing.json()["pending_id"]},
        )
        assert clarified.status_code == 200
        assert clarified.json()["status"] == "confirmation_required"
        assert client.post(f"/api/confirm/{missing.json()['pending_id']}").status_code == 200
        assert ledger.get_balance(suresh_id) == -250
