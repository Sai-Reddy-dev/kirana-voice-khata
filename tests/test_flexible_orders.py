from datetime import datetime, timedelta
from pathlib import Path
import sqlite3

from fastapi.testclient import TestClient
import pytest

from backend import config, database, ledger, main, money, pipeline


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "orders_phase6.db")
    database.init_db()
    return TestClient(main.app)


def test_command_prompt_includes_bakery_food_and_kirana_order_examples() -> None:
    prompt_text = config.EXTRACT_COMMAND_PROMPT_PATH.read_text(encoding="utf-8")
    assert "Tomorrow evening Lakshmi ki 2 kg chocolate cake order note chey. Happy Birthday ani rayali." in prompt_text
    assert "Tomorrow afternoon Ravi ki 3 chicken biryani parcel orders." in prompt_text
    assert "Tomorrow Suresh ki 5 kg rice and 2 oil packets ready chey." in prompt_text


def test_create_orders_via_voice_text_for_bakery_food_and_kirana(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lakshmi_id = ledger.add_customer("Lakshmi", phone="9876543210")
    ravi_id = ledger.add_customer("Ravi")
    suresh_id = ledger.add_customer("Suresh")
    expected_tomorrow = (
        datetime.now(money.IST_TIMEZONE).date() + timedelta(days=1)
    ).isoformat()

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
        if "Lakshmi" in text:
            return {
                "intent": "CREATE_ORDER",
                "customer_name": "Lakshmi",
                "items": [{"name": "chocolate cake", "quantity": 2, "unit": "kg"}],
                "required_date": "tomorrow",
                "notes": "evening",
                "special_instructions": "Happy Birthday",
                "confidence": "high",
            }
        if "Ravi" in text:
            return {
                "intent": "CREATE_ORDER",
                "customer_name": "Ravi",
                "items": [{"name": "chicken biryani parcel", "quantity": 3, "unit": "orders"}],
                "required_date": "tomorrow",
                "notes": "afternoon",
                "confidence": "high",
            }
        return {
            "intent": "CREATE_ORDER",
            "customer_name": "Suresh",
            "items": [
                {"name": "rice", "quantity": 5, "unit": "kg"},
                {"name": "oil", "quantity": 2, "unit": "packets"},
            ],
            "required_date": "tomorrow",
            "confidence": "high",
        }

    monkeypatch.setattr(pipeline.extractor, "extract_transaction", fake_extract_transaction)
    monkeypatch.setattr(pipeline.extractor, "extract_command", fake_extract_command)

    # Bakery order
    bakery = client.post(
        "/api/text",
        json={"text": "Tomorrow evening Lakshmi ki 2 kg chocolate cake order note chey. Happy Birthday ani rayali."},
    )
    assert bakery.status_code == 200
    bakery_body = bakery.json()
    assert bakery_body["status"] == "order_created"
    assert bakery_body["order"]["customer_id"] == lakshmi_id
    assert bakery_body["order"]["customer_name"] == "Lakshmi"
    assert bakery_body["order"]["customer_phone"] == "9876543210"
    assert bakery_body["order"]["order_date"] is not None
    assert bakery_body["order"]["required_date"] == expected_tomorrow
    assert bakery_body["order"]["notes"] == "evening"
    assert bakery_body["order"]["special_instructions"] == "Happy Birthday"
    assert bakery_body["order"]["items"][0]["item_name"] == "chocolate cake"
    assert bakery_body["order"]["items"][0]["quantity"] == "2"
    assert bakery_body["order"]["items"][0]["unit"] == "kg"

    # Food business order
    food = client.post(
        "/api/text",
        json={"text": "Tomorrow afternoon Ravi ki 3 chicken biryani parcel orders."},
    )
    assert food.status_code == 200
    food_body = food.json()
    assert food_body["order"]["customer_id"] == ravi_id
    assert food_body["order"]["items"][0]["item_name"] == "chicken biryani parcel"
    assert food_body["order"]["items"][0]["quantity"] == "3"
    assert food_body["order"]["items"][0]["unit"] == "orders"
    assert food_body["order"]["notes"] == "afternoon"

    # Kirana multi-item order via /api/voice
    monkeypatch.setattr(
        "backend.routes.stt.transcribe",
        lambda *_a, **_kw: "Tomorrow Suresh ki 5 kg rice and 2 oil packets ready chey.",
    )
    monkeypatch.setattr(
        "backend.routes.tts.speak",
        lambda text, *_a, **_kw: b"WAV" + text.encode("utf-8"),
    )
    kirana = client.post(
        "/api/voice",
        files={"audio_file": ("voice.webm", b"audio", "audio/webm")},
        data={"language": "te-IN"},
    )
    assert kirana.status_code == 200
    kirana_data = kirana.json()
    assert kirana_data["spoken_reply"] == "కస్టమర్ ఆర్డర్ నమోదైంది."
    kirana_order = kirana_data["result"]["order"]
    assert kirana_order["customer_id"] == suresh_id
    assert kirana_order["required_date"] == expected_tomorrow
    assert [(i["item_name"], i["quantity"], i["unit"]) for i in kirana_order["items"]] == [
        ("rice", "5", "kg"),
        ("oil", "2", "packets"),
    ]

    # Filter orders by required_date
    tomorrow_orders = client.get(f"/api/orders?required_date={expected_tomorrow}").json()["orders"]
    assert len(tomorrow_orders) == 3


def test_order_creation_guards_missing_items_unknown_and_ambiguous_customers(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ledger.add_customer("Lakshmi K")
    ledger.add_customer("Lakshmi R")

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "CREATE_ORDER",
            "customer_name": "Lakshmi",
            "items": [{"name": "cake", "quantity": 1, "unit": "kg"}],
            "confidence": "high",
        },
    )
    ambiguous = client.post("/api/text", json={"text": "Lakshmi ki 1 kg cake order"})
    assert ambiguous.status_code == 200
    assert ambiguous.json()["status"] == "clarification_required"
    assert len(ambiguous.json()["matches"]) == 2

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "CREATE_ORDER",
            "customer_name": "Lakshmi K",
            "items": [{"name": "cake", "quantity": None, "unit": "kg"}],
            "confidence": "medium",
        },
    )
    missing_qty = client.post("/api/text", json={"text": "Lakshmi K ki cake order"})
    assert missing_qty.status_code == 200
    assert missing_qty.json()["status"] == "clarification_required"
    assert missing_qty.json()["missing_field"] == "items"

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "CREATE_ORDER",
            "customer_name": "Walkin Rani",
            "items": [{"name": "cake", "quantity": 1, "unit": "kg"}],
            "confidence": "high",
        },
    )
    unregistered = client.post("/api/text", json={"text": "Walkin Rani ki 1 kg cake order"})
    assert unregistered.status_code == 200
    unreg_body = unregistered.json()
    assert unreg_body["status"] == "order_created"
    assert unreg_body["order"]["customer_id"] is None
    assert unreg_body["order"]["is_registered_customer"] is False
    assert unreg_body["order"]["customer_name"] == "Walkin Rani"


def test_existing_v1_db_without_orders_required_date_upgrades_cleanly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "legacy_orders_v1.db"
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)
    database.init_db()
    with sqlite3.connect(db_path) as conn:
        cols_before = {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
        assert "required_date" in cols_before
        # Simulate pre-Phase-6 v1 DB missing required_date column at user_version=1
        conn.execute("ALTER TABLE orders DROP COLUMN required_date")
        conn.commit()
        assert "required_date" not in {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}

    database.init_db()
    with sqlite3.connect(db_path) as conn:
        cols_after = {r[1] for r in conn.execute("PRAGMA table_info(orders)").fetchall()}
        assert "required_date" in cols_after


def test_manage_orders_edit_items_status_search_scopes_and_business_flexibility(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lakshmi_id = ledger.add_customer("Lakshmi Tailor", phone="9123456789")
    hardware_cust_id = ledger.add_customer("Raju Builder")

    today = datetime.now(money.IST_TIMEZONE).date()
    today_iso = today.isoformat()
    tomorrow_iso = (today + timedelta(days=1)).isoformat()
    next_week_iso = (today + timedelta(days=5)).isoformat()

    # Non-kirana / tailoring + hardware + bakery orders with no fixed product catalogue.
    ord_today = client.post(
        "/api/orders",
        json={
            "customer_id": lakshmi_id,
            "items": [
                {"item_name": "Designer blouse stitching", "quantity": "2", "unit": "pieces"},
                {"item_name": "Fall pico saree", "quantity": "1"},
            ],
            "required_date": today_iso,
            "notes": "Evening trial",
            "special_instructions": "Boat neck pattern",
        },
    ).json()["order"]

    ord_tomorrow = client.post(
        "/api/orders",
        json={
            "customer_id": hardware_cust_id,
            "items": [{"item_name": "12W LED bulbs", "quantity": "6", "unit": "nos"}],
            "required_date": tomorrow_iso,
        },
    ).json()["order"]

    ord_future = client.post(
        "/api/orders",
        json={
            "customer_id": lakshmi_id,
            "items": [{"item_name": "Custom wedding lehenga fitting", "quantity": "1"}],
            "required_date": next_week_iso,
        },
    ).json()["order"]

    # View full order details
    detail = client.get(f"/api/orders/{ord_today['id']}")
    assert detail.status_code == 200
    assert detail.json()["order"]["customer_phone"] == "9123456789"
    assert detail.json()["order"]["special_instructions"] == "Boat neck pattern"
    assert len(detail.json()["order"]["items"]) == 2

    # Edit order: add/remove items + update required_date + notes + special_instructions
    edited = client.patch(
        f"/api/orders/{ord_today['id']}",
        json={
            "items": [
                {"item_name": "Designer blouse stitching", "quantity": "3", "unit": "pieces"},
                {"item_name": "Silk dupatta tassels", "quantity": "1", "unit": "set"},
                {"item_name": "Extra lining cloth", "quantity": "2", "unit": "meters"},
            ],
            "notes": "Urgent 7 PM",
            "special_instructions": "Deep boat neck",
        },
    )
    assert edited.status_code == 200
    assert [i["item_name"] for i in edited.json()["order"]["items"]] == [
        "Designer blouse stitching",
        "Silk dupatta tassels",
        "Extra lining cloth",
    ]
    assert edited.json()["order"]["notes"] == "Urgent 7 PM"
    assert edited.json()["order"]["special_instructions"] == "Deep boat neck"

    # Reject removing all items (422 validation or 409 order_empty)
    assert client.patch(f"/api/orders/{ord_today['id']}", json={"items": []}).status_code in {409, 422}

    # Change status and reject invalid backward transition
    assert client.patch(f"/api/orders/{ord_today['id']}", json={"status": "ready"}).status_code == 200
    assert client.patch(f"/api/orders/{ord_today['id']}", json={"status": "delivered"}).status_code == 200
    assert client.patch(f"/api/orders/{ord_today['id']}", json={"status": "pending"}).status_code == 409

    # Cancel tomorrow's order permanently while retaining item history
    cancelled = client.post(f"/api/orders/{ord_tomorrow['id']}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["order"]["status"] == "cancelled"
    assert len(cancelled.json()["order"]["items"]) == 1

    # Create one active tomorrow order so scope checks verify today/tomorrow/upcoming cleanly
    ord_tomorrow_active = client.post(
        "/api/orders",
        json={
            "customer_id": lakshmi_id,
            "items": [{"item_name": "Embroidery patch", "quantity": "4"}],
            "required_date": tomorrow_iso,
        },
    ).json()["order"]

    # Search by customer & order number
    assert len(client.get("/api/orders?q=Lakshmi").json()["orders"]) == 3
    assert [o["id"] for o in client.get(f"/api/orders?q={ord_future['order_number']}").json()["orders"]] == [ord_future["id"]]

    # View today's, tomorrow's, and upcoming orders
    today_orders = client.get("/api/orders?scope=today").json()["orders"]
    assert [o["id"] for o in today_orders] == [ord_today["id"]]

    tomorrow_orders = client.get("/api/orders?scope=tomorrow").json()["orders"]
    assert {o["id"] for o in tomorrow_orders} == {ord_tomorrow["id"], ord_tomorrow_active["id"]}

    upcoming = client.get("/api/orders?scope=upcoming").json()["orders"]
    # Excludes delivered (ord_today) and cancelled (ord_tomorrow); sorted ascending by required_date
    assert [o["id"] for o in upcoming] == [ord_tomorrow_active["id"], ord_future["id"]]

    assert client.get("/api/orders?scope=invalid").status_code == 422

    # Voice/text CHECK_ORDERS & UPDATE_ORDER
    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "CHECK_ORDERS",
            "customer_name": "Lakshmi Tailor",
            "order_status": "pending",
            "confidence": "high",
        },
    )
    chk = client.post("/api/text", json={"text": "Check pending orders for Lakshmi Tailor"})
    assert chk.status_code == 200
    assert chk.json()["status"] == "orders_list"
    assert {o["id"] for o in chk.json()["orders"]} == {ord_tomorrow_active["id"], ord_future["id"]}

    monkeypatch.setattr(
        pipeline.extractor,
        "extract_transaction",
        lambda _text, **_kw: {
            "intent": "UPDATE_ORDER",
            "order_id": ord_tomorrow_active["id"],
            "order_status": "ready",
            "confidence": "high",
        },
    )
    upd = client.post("/api/text", json={"text": f"Order {ord_tomorrow_active['id']} ready chey"})
    assert upd.status_code == 200
    assert upd.json()["status"] == "order_updated"
    assert upd.json()["order"]["status"] == "ready"


def test_unregistered_order_missing_date_missing_qty_and_item_isolation(
    client: TestClient,
) -> None:
    # 1. Create unregistered customer order with phone, missing required_date, and single item.
    guest_order = client.post(
        "/api/orders",
        json={
            "customer_name": "Walk-in Priya",
            "customer_phone": "9988776655",
            "items": [{"item_name": "Plum cake", "quantity": "1", "unit": "kg", "unit_price": "450"}],
            "special_instructions": "Eggless",
        },
    )
    assert guest_order.status_code == 201
    g_ord = guest_order.json()["order"]
    assert g_ord["customer_id"] is None
    assert g_ord["is_registered_customer"] is False
    assert g_ord["customer_name"] == "Walk-in Priya"
    assert g_ord["customer_phone"] == "9988776655"
    assert g_ord["required_date"] is None
    assert g_ord["special_instructions"] == "Eggless"

    # Billing an unlinked unregistered order fails safely with 409 customer_required.
    bill_guest = client.post(f"/api/orders/{g_ord['id']}/bill")
    assert bill_guest.status_code == 409
    assert bill_guest.json()["detail"]["code"] == "customer_required"

    # 2. Missing quantity rejected safely with 422.
    bad_qty = client.post(
        "/api/orders",
        json={"customer_name": "Walk-in Priya", "items": [{"item_name": "Bread", "quantity": ""}]},
    )
    assert bad_qty.status_code == 422

    # 3. Verify one order's items cannot be attached to another order accidentally.
    reg_id = ledger.add_customer("Kiran")
    order_a = client.post(
        "/api/orders",
        json={
            "customer_id": reg_id,
            "items": [{"item_name": "Sugar", "quantity": "2", "unit": "kg"}],
        },
    ).json()["order"]
    order_b = client.post(
        "/api/orders",
        json={
            "customer_id": reg_id,
            "items": [{"item_name": "Tea powder", "quantity": "1", "unit": "kg"}],
        },
    ).json()["order"]

    # Editing order_b must not alter order_a's items or attach order_a's items to order_b.
    client.patch(
        f"/api/orders/{order_b['id']}",
        json={"items": [{"item_name": "Coffee powder", "quantity": "3", "unit": "packs"}]},
    ).raise_for_status()

    fetched_a = client.get(f"/api/orders/{order_a['id']}").json()["order"]
    fetched_b = client.get(f"/api/orders/{order_b['id']}").json()["order"]
    assert [i["item_name"] for i in fetched_a["items"]] == ["Sugar"]
    assert all(i["order_id"] == order_a["id"] for i in fetched_a["items"])
    assert [i["item_name"] for i in fetched_b["items"]] == ["Coffee powder"]
    assert all(i["order_id"] == order_b["id"] for i in fetched_b["items"])


def test_delete_order_removes_unbilled_and_blocks_billed(client: TestClient) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    created = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Cake", "quantity": "1", "unit": "kg"}],
        },
    )
    assert created.status_code == 201
    order_id = created.json()["order"]["id"]

    # Delete unbilled order -> 200 and removed from DB
    deleted = client.delete(f"/api/orders/{order_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted_order_id": order_id}
    assert client.get(f"/api/orders/{order_id}").status_code == 404

    # Billed order cannot be deleted -> 409
    billed_order = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Rice", "quantity": "10", "unit": "kg", "unit_price": "50"}],
        },
    ).json()["order"]
    bill_resp = client.post(f"/api/orders/{billed_order['id']}/bill")
    assert bill_resp.status_code in (200, 201)
    blocked = client.delete(f"/api/orders/{billed_order['id']}")
    assert blocked.status_code == 409
