from datetime import datetime, timedelta
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from backend import config, database, main, money, pipeline, reminders


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "purchase_phase5.db")
    database.init_db()
    return TestClient(main.app)


def test_command_prompt_includes_phase5a_examples() -> None:
    prompt_text = config.EXTRACT_COMMAND_PROMPT_PATH.read_text(encoding="utf-8")
    assert "Oil purchase list lo add chey." in prompt_text
    assert "Repu 10 rice bags konali." in prompt_text
    assert "Sugar and tea powder purchase list lo add chey." in prompt_text


def test_voice_and_text_add_single_and_dated_purchase_items(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_extract_transaction(_text: str, **_kw):
        return {
            "intent": "unknown",
            "customer_name": None,
            "amount": None,
            "items": [],
            "confidence": "low",
            "amount_ambiguous": False,
            "description": None,
        }

    def fake_extract_command(text: str, **_kw):
        if "Oil" in text:
            return {
                "intent": "ADD_PURCHASE_ITEM",
                "items": [{"name": "Oil", "quantity": None, "unit": None}],
                "confidence": "high",
            }
        return {
            "intent": "ADD_PURCHASE_ITEM",
            "items": [{"name": "rice", "quantity": 10, "unit": "bags"}],
            "required_date": "tomorrow",
            "notes": "Morning mandi stock",
            "confidence": "high",
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_extract_transaction)
    monkeypatch.setattr(pipeline.extractor, "extract_command", fake_extract_command)

    oil_resp = client.post("/api/text", json={"text": "Oil purchase list lo add chey."})
    assert oil_resp.status_code == 200
    oil_body = oil_resp.json()
    assert oil_body["status"] == "purchase_items_added"
    assert oil_body["count"] == 1
    assert oil_body["reminders"][0]["item_name"] == "Oil"
    assert oil_body["reminders"][0]["quantity"] is None
    assert oil_body["reminders"][0]["unit"] is None
    assert oil_body["reminders"][0]["reminder_date"] is None

    rice_resp = client.post("/api/text", json={"text": "Repu 10 rice bags konali."})
    assert rice_resp.status_code == 200
    rice_body = rice_resp.json()
    assert rice_body["status"] == "purchase_items_added"
    assert rice_body["count"] == 1
    rice_item = rice_body["reminders"][0]
    expected_tomorrow = (
        datetime.now(money.IST_TIMEZONE).date() + timedelta(days=1)
    ).isoformat()
    assert rice_item["item_name"] == "rice"
    assert rice_item["quantity"] == "10"
    assert rice_item["unit"] == "bags"
    assert rice_item["reminder_date"] == expected_tomorrow
    assert rice_item["notes"] == "Morning mandi stock"

    listed = client.get("/api/reminders?status=pending")
    assert listed.status_code == 200
    assert len(listed.json()["reminders"]) == 2


def test_multi_item_and_compound_purchase_list_commands_create_each_item(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "ADD_PURCHASE_ITEM",
            "items": [
                {"name": "Sugar", "quantity": None, "unit": None},
                {"name": "tea powder", "quantity": None, "unit": None},
            ],
            "notes": "Urgent",
            "confidence": "high",
        },
    )

    resp = client.post(
        "/api/text",
        json={"text": "Sugar and tea powder purchase list lo add chey."},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "purchase_items_added"
    assert body["count"] == 2
    assert [r["item_name"] for r in body["reminders"]] == ["Sugar", "tea powder"]
    assert all(r["notes"] == "Urgent" for r in body["reminders"])

    # Also verifies compound fallback when an extractor returns unsplit "A and B".
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "ADD_PURCHASE_ITEM",
            "items": [{"name": "Dal and salt", "quantity": None, "unit": None}],
            "confidence": "high",
        },
    )
    compound = client.post("/api/text", json={"text": "Dal and salt purchase list lo add chey."})
    assert compound.status_code == 200
    assert [r["item_name"] for r in compound.json()["reminders"]] == ["Dal", "salt"]


def test_purchase_item_missing_name_clarifies_and_voice_replies_cleanly(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "ADD_PURCHASE_ITEM",
            "items": [],
            "confidence": "medium",
        },
    )
    missing = client.post("/api/text", json={"text": "purchase list lo add chey"})
    assert missing.status_code == 200
    assert missing.json()["status"] == "clarification_required"
    assert missing.json()["missing_field"] == "item_name"
    assert reminders.list_reminders() == []

    # Invalid negative quantity is safely rejected on /api/reminders.
    bad = client.post("/api/reminders", json={"item_name": "Oil", "quantity": "-2"})
    assert bad.status_code == 422

    # Voice endpoint speaks confirmation reply for added purchase item.
    monkeypatch.setattr("backend.routes.stt.transcribe", lambda *_a, **_kw: "Oil purchase list lo add chey.")
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "ADD_PURCHASE_ITEM",
            "items": [{"name": "Oil", "quantity": 5, "unit": "liters"}],
            "confidence": "high",
        },
    )
    monkeypatch.setattr("backend.routes.tts.speak", lambda text, *_a, **_kw: b"WAV" + text.encode("utf-8"))

    voice_res = client.post(
        "/api/voice",
        files={"audio_file": ("voice.webm", b"fake-audio", "audio/webm")},
        data={"language": "te-IN"},
    )
    assert voice_res.status_code == 200
    voice_body = voice_res.json()
    assert voice_body["result"]["status"] == "purchase_items_added"
    assert voice_body["spoken_reply"] == "కొనుగోలు జాబితాలో చేర్చబడింది."
    assert voice_body["result"]["reminders"][0]["item_name"] == "Oil"
    assert voice_body["result"]["reminders"][0]["quantity"] == "5"
    assert voice_body["result"]["reminders"][0]["unit"] == "liters"


def test_manage_purchase_items_filter_edit_complete_and_cancel(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r1 = client.post(
        "/api/reminders",
        json={
            "item_name": "Oil",
            "quantity": "2",
            "unit": "liters",
            "reminder_date": "2026-12-01",
            "notes": "Brand A",
        },
    ).json()["reminder"]
    r2 = client.post(
        "/api/reminders",
        json={
            "item_name": "Rice",
            "quantity": "10",
            "unit": "bags",
            "reminder_date": "2026-12-02",
        },
    ).json()["reminder"]
    r3 = client.post(
        "/api/reminders",
        json={
            "item_name": "Tea powder",
            "reminder_date": "2026-12-01",
        },
    ).json()["reminder"]

    # Filter by status and date simultaneously.
    pending_dec1 = client.get("/api/reminders?status=pending&reminder_date=2026-12-01")
    assert pending_dec1.status_code == 200
    assert {item["item_name"] for item in pending_dec1.json()["reminders"]} == {"Oil", "Tea powder"}

    # Invalid filter status or malformed date fails cleanly with 422.
    assert client.get("/api/reminders?status=bogus").status_code == 422
    assert client.get("/api/reminders?reminder_date=not-a-date").status_code == 422

    # Edit item details cleanly.
    edited = client.patch(
        f"/api/reminders/{r1['id']}",
        json={
            "item_name": "Groundnut Oil",
            "quantity": "5",
            "unit": "cans",
            "reminder_date": "2026-12-03",
            "notes": "Wholesale rate",
        },
    )
    assert edited.status_code == 200
    edited_rem = edited.json()["reminder"]
    assert edited_rem["item_name"] == "Groundnut Oil"
    assert edited_rem["quantity"] == "5"
    assert edited_rem["unit"] == "cans"
    assert edited_rem["reminder_date"] == "2026-12-03"
    assert edited_rem["notes"] == "Wholesale rate"

    # Unknown reminder ID -> 404.
    assert client.patch("/api/reminders/99999", json={"status": "completed"}).status_code == 404

    # Mark Rice purchased and view completed purchases.
    done = client.patch(f"/api/reminders/{r2['id']}", json={"status": "completed"})
    assert done.status_code == 200
    assert done.json()["reminder"]["status"] == "completed"
    completed_list = client.get("/api/reminders?status=completed").json()["reminders"]
    assert [item["id"] for item in completed_list] == [r2["id"]]

    # Cancel Tea powder via voice/text UPDATE_PURCHASE_ITEM and mark Groundnut Oil purchased.
    def fake_update_cmd(text: str, **_kw):
        if "cancel" in text.lower():
            return {
                "intent": "UPDATE_PURCHASE_ITEM",
                "items": [{"name": "Tea powder", "quantity": None, "unit": None}],
                "purchase_status": "cancelled",
                "confidence": "high",
            }
        return {
            "intent": "UPDATE_PURCHASE_ITEM",
            "items": [{"name": "Groundnut Oil", "quantity": None, "unit": None}],
            "purchase_status": "completed",
            "confidence": "high",
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_update_cmd)
    cancel_resp = client.post("/api/text", json={"text": "Tea powder purchase cancel chey"})
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "purchase_item_updated"
    assert cancel_resp.json()["reminder"]["status"] == "cancelled"

    complete_resp = client.post("/api/text", json={"text": "Groundnut Oil konnanu"})
    assert complete_resp.status_code == 200
    assert complete_resp.json()["reminder"]["status"] == "completed"

    assert client.get("/api/reminders?status=pending").json()["reminders"] == []
    assert [i["id"] for i in client.get("/api/reminders?status=cancelled").json()["reminders"]] == [r3["id"]]


def test_incomplete_command_never_invents_quantity_or_date_and_prevents_duplicates(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Phase 5 C: omitted quantity/unit/date remain None cleanly.
    r1 = client.post("/api/reminders", json={"item_name": "Oil"})
    assert r1.status_code == 201
    oil_item = r1.json()["reminder"]
    assert oil_item["quantity"] is None
    assert oil_item["unit"] is None
    assert oil_item["reminder_date"] is None

    # Adding same pending item directly via API returns 409 duplicate_purchase_item.
    dup_check = client.get("/api/reminders/check-duplicate?item_name=%20oil%20")
    assert dup_check.status_code == 200
    assert dup_check.json()["has_duplicate"] is True

    r_dup = client.post(
        "/api/reminders",
        json={"item_name": "oil", "quantity": "5", "unit": "liters"},
    )
    assert r_dup.status_code == 409
    assert r_dup.json()["detail"]["status"] == "duplicate_purchase_item"
    assert r_dup.json()["detail"]["duplicates"][0]["id"] == oil_item["id"]

    # Explicit confirm_duplicate=true allows adding a second entry.
    r2 = client.post(
        "/api/reminders",
        json={"item_name": "Oil", "quantity": "5", "unit": "liters", "confirm_duplicate": True},
    )
    assert r2.status_code == 201
    assert len(client.get("/api/reminders?status=pending").json()["reminders"]) == 2

    # Unrelated distinct name ("Tea powder" vs "Tea") does NOT falsely collide.
    assert client.post("/api/reminders", json={"item_name": "Tea"}).status_code == 201
    assert client.post("/api/reminders", json={"item_name": "Tea powder"}).status_code == 201

    # Completed items do not block re-adding later.
    tea_id = next(
        r["id"] for r in client.get("/api/reminders?status=pending").json()["reminders"] if r["item_name"] == "Tea"
    )
    assert client.patch(f"/api/reminders/{tea_id}", json={"status": "completed"}).status_code == 200
    assert client.post("/api/reminders", json={"item_name": "Tea"}).status_code == 201

    # Voice/text duplicate + mixed new item prompts cleanly and saves new item without duplicating Oil.
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "ADD_PURCHASE_ITEM",
            "items": [
                {"name": "oil", "quantity": 2, "unit": "liters"},
                {"name": "Jaggery", "quantity": None, "unit": None},
            ],
            "confidence": "high",
        },
    )
    voice_dup = client.post("/api/text", json={"text": "Oil and Jaggery purchase list lo add chey"})
    assert voice_dup.status_code == 200
    body = voice_dup.json()
    assert body["status"] == "purchase_duplicate_confirmation"
    assert [r["item_name"] for r in body["reminders"]] == ["Jaggery"]
    assert [d["item_name"] for d in body["duplicates"]] == ["Oil", "Oil"]
    assert body["proposed_items"][0]["item_name"] == "oil"
    assert body["proposed_items"][0]["quantity"] == "2"

    # Resolve duplicate by updating existing pending Oil item instead of adding another entry.
    existing_oil_id = body["duplicates"][0]["id"]
    updated_existing = client.patch(
        f"/api/reminders/{existing_oil_id}",
        json={"quantity": "2", "unit": "liters", "reminder_date": "2027-01-15"},
    )
    assert updated_existing.status_code == 200
    assert updated_existing.json()["reminder"]["reminder_date"] == "2027-01-15"
    future_items = client.get("/api/reminders?reminder_date=2027-01-15").json()["reminders"]
    assert [i["id"] for i in future_items] == [existing_oil_id]
    assert len(client.get("/api/reminders").json()["reminders"]) >= 5


def test_purchase_reminders_persist_across_restart_and_shop_db_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shop_a_db = tmp_path / "shop_a.db"
    shop_b_db = tmp_path / "shop_b.db"

    monkeypatch.setattr(database, "DATABASE_PATH", shop_a_db)
    database.init_db()
    with TestClient(main.app) as shop_a_client:
        a1 = shop_a_client.post(
            "/api/reminders",
            json={
                "item_name": "Wheat flour",
                "quantity": "15",
                "unit": "kg",
                "reminder_date": "2027-02-10",
                "notes": "Wholesale supplier",
            },
        ).json()["reminder"]
        a2 = shop_a_client.post("/api/reminders", json={"item_name": "Salt"}).json()["reminder"]
        assert shop_a_client.patch(
            f"/api/reminders/{a2['id']}",
            json={"status": "completed"},
        ).status_code == 200

    # Simulate app restart against same DB file.
    database.init_db()
    with TestClient(main.app) as restarted_client:
        pending = restarted_client.get("/api/reminders?status=pending").json()["reminders"]
        completed = restarted_client.get("/api/reminders?status=completed").json()["reminders"]
        assert len(pending) == 1
        assert pending[0]["id"] == a1["id"]
        assert pending[0]["quantity"] == "15"
        assert pending[0]["unit"] == "kg"
        assert pending[0]["reminder_date"] == "2027-02-10"
        assert pending[0]["notes"] == "Wholesale supplier"
        assert [c["id"] for c in completed] == [a2["id"]]

    # Verify separate single-shop DB instance stays isolated.
    monkeypatch.setattr(database, "DATABASE_PATH", shop_b_db)
    database.init_db()
    with TestClient(main.app) as shop_b_client:
        assert shop_b_client.get("/api/reminders").json()["reminders"] == []
        shop_b_client.post("/api/reminders", json={"item_name": "Soap"}).raise_for_status()
        assert [r["item_name"] for r in shop_b_client.get("/api/reminders").json()["reminders"]] == ["Soap"]

    monkeypatch.setattr(database, "DATABASE_PATH", shop_a_db)
    with TestClient(main.app) as shop_a_again:
        names = {r["item_name"] for r in shop_a_again.get("/api/reminders").json()["reminders"]}
        assert names == {"Wheat flour", "Salt"}
