from datetime import datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import database, ledger, main, money


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "dashboard_phase8.db")
    database.init_db()
    return TestClient(main.app)


def test_dashboard_aggregates_today_activity_outstanding_purchases_and_orders(
    client: TestClient,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    suresh_id = ledger.add_customer("Suresh")
    archived_id = ledger.add_customer("Archived Buyer")
    ledger.add_credit(ramesh_id, "500", description="Rice")
    ledger.add_payment(ramesh_id, "200", description="Cash")
    ledger.add_credit(suresh_id, "150.50", description="Oil")
    ledger.add_credit(archived_id, "900")
    assert client.patch(f"/api/customers/{archived_id}", json={"is_active": False}).status_code == 200

    # Pending & completed purchase items (only pending should count).
    p1 = client.post("/api/reminders", json={"item_name": "Sugar", "quantity": "10", "unit": "kg"}).json()["reminder"]
    p2 = client.post("/api/reminders", json={"item_name": "Oil"}).json()["reminder"]
    assert client.patch(f"/api/reminders/{p2['id']}", json={"status": "completed"}).status_code == 200

    today_iso = datetime.now(money.IST_TIMEZONE).date().isoformat()
    tomorrow_iso = (datetime.now(money.IST_TIMEZONE).date() + timedelta(days=1)).isoformat()

    # Orders due today (1 active, 1 delivered excluded) & 1 upcoming order.
    o_today = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Cake", "quantity": "1", "unit": "kg"}],
            "required_date": today_iso,
        },
    ).json()["order"]
    o_done = client.post(
        "/api/orders",
        json={
            "customer_id": suresh_id,
            "items": [{"item_name": "Bread", "quantity": "2"}],
            "required_date": today_iso,
        },
    ).json()["order"]
    assert client.patch(f"/api/orders/{o_done['id']}", json={"status": "delivered"}).status_code == 200

    o_upcoming = client.post(
        "/api/orders",
        json={
            "customer_id": suresh_id,
            "items": [{"item_name": "Biryani", "quantity": "3", "unit": "orders"}],
            "required_date": tomorrow_iso,
        },
    ).json()["order"]

    resp = client.get("/api/dashboard")
    assert resp.status_code == 200
    body = resp.json()

    assert body["today"]["date"] == today_iso
    assert body["today"]["total_credits"] == 1550.5  # 500 + 150.50 + 900 (all valid today txs)
    assert body["today"]["total_payments"] == 200
    assert body["today"]["transaction_count"] == 4
    assert len(body["today"]["recent_transactions"]) == 4

    # Active outstanding only: Ramesh (300) + Suresh (150.5) = 450.5 (Archived Buyer excluded)
    assert body["outstanding"]["total_outstanding"] == 450.5
    assert body["outstanding"]["customer_count"] == 2
    assert body["outstanding"]["top_customers"][0] == {
        "customer_id": ramesh_id,
        "customer_name": "Ramesh",
        "balance": 300,
    }

    assert body["purchase_items"]["pending_count"] == 1
    assert body["purchase_items"]["items"][0]["id"] == p1["id"]

    assert body["orders"]["due_today_count"] == 1
    assert [o["id"] for o in body["orders"]["due_today"]] == [o_today["id"]]
    assert body["orders"]["upcoming_count"] == 1
    assert [o["id"] for o in body["orders"]["upcoming"]] == [o_upcoming["id"]]


def test_dashboard_date_filters_presets_and_custom_range(client: TestClient) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    now_ist = datetime.now(money.IST_TIMEZONE)
    today_d = now_ist.date()
    yesterday_d = today_d - timedelta(days=1)
    five_days_ago_d = today_d - timedelta(days=5)
    ten_days_ago_d = today_d - timedelta(days=10)
    month_start_d = today_d.replace(day=1)

    # Transactions across today, yesterday, 5 days ago, and 10 days ago
    assert client.post(
        f"/api/customers/{ramesh_id}/credit",
        json={"amount": 100, "transaction_date": today_d.isoformat()},
    ).status_code == 201
    assert client.post(
        f"/api/customers/{ramesh_id}/payment",
        json={"amount": 40, "transaction_date": yesterday_d.isoformat()},
    ).status_code == 201
    assert client.post(
        f"/api/customers/{ramesh_id}/credit",
        json={"amount": 250, "transaction_date": five_days_ago_d.isoformat()},
    ).status_code == 201
    assert client.post(
        f"/api/customers/{ramesh_id}/credit",
        json={"amount": 500, "transaction_date": ten_days_ago_d.isoformat()},
    ).status_code == 201

    # Today
    r_today = client.get("/api/dashboard?preset=today")
    assert r_today.status_code == 200
    p_today = r_today.json()["period"]
    assert p_today["preset"] == "today"
    assert p_today["start_date"] == today_d.isoformat()
    assert p_today["end_date"] == today_d.isoformat()
    assert p_today["total_credits"] == 100
    assert p_today["total_payments"] == 0
    assert p_today["transaction_count"] == 1

    # Yesterday
    r_yday = client.get("/api/dashboard?preset=yesterday")
    assert r_yday.status_code == 200
    p_yday = r_yday.json()["period"]
    assert p_yday["preset"] == "yesterday"
    assert p_yday["start_date"] == yesterday_d.isoformat()
    assert p_yday["end_date"] == yesterday_d.isoformat()
    assert p_yday["total_credits"] == 0
    assert p_yday["total_payments"] == 40
    assert p_yday["transaction_count"] == 1

    # Last 7 days (today + yesterday + 5 days ago; excludes 10 days ago)
    r_7d = client.get("/api/dashboard?preset=last_7_days")
    assert r_7d.status_code == 200
    p_7d = r_7d.json()["period"]
    assert p_7d["preset"] == "last_7_days"
    assert p_7d["start_date"] == (today_d - timedelta(days=6)).isoformat()
    assert p_7d["end_date"] == today_d.isoformat()
    assert p_7d["total_credits"] == 350
    assert p_7d["total_payments"] == 40
    assert p_7d["net_credit"] == 310
    assert p_7d["transaction_count"] == 3

    # This month (depends on day-of-month relative to 5/10 days ago, verify bounds & exact sum)
    r_month = client.get("/api/dashboard?preset=this_month")
    assert r_month.status_code == 200
    p_month = r_month.json()["period"]
    assert p_month["preset"] == "this_month"
    assert p_month["start_date"] == month_start_d.isoformat()
    assert p_month["end_date"] == today_d.isoformat()
    expected_month_credits = 100
    if five_days_ago_d >= month_start_d:
        expected_month_credits += 250
    if ten_days_ago_d >= month_start_d:
        expected_month_credits += 500
    assert p_month["total_credits"] == expected_month_credits

    # Custom date range: [ten_days_ago, five_days_ago]
    r_custom = client.get(
        f"/api/dashboard?preset=custom&start_date={ten_days_ago_d.isoformat()}&end_date={five_days_ago_d.isoformat()}"
    )
    assert r_custom.status_code == 200
    p_custom = r_custom.json()["period"]
    assert p_custom["preset"] == "custom"
    assert p_custom["total_credits"] == 750
    assert p_custom["total_payments"] == 0
    assert p_custom["transaction_count"] == 2

    # Invalid custom range & unknown preset -> 422
    assert (
        client.get(
            f"/api/dashboard?preset=custom&start_date={today_d.isoformat()}&end_date={yesterday_d.isoformat()}"
        ).status_code
        == 422
    )
    assert client.get("/api/dashboard?preset=invalid_preset").status_code == 422


def test_financial_report_credits_payments_balances_and_ledger_activity(
    client: TestClient,
) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    suresh_id = ledger.add_customer("Suresh")
    archived_id = ledger.add_customer("Archived")
    now_ist = datetime.now(money.IST_TIMEZONE)
    today_d = now_ist.date()
    yesterday_d = today_d - timedelta(days=1)

    assert client.post(
        f"/api/customers/{ramesh_id}/credit",
        json={"amount": 600, "description": "Rice", "transaction_date": today_d.isoformat()},
    ).status_code == 201
    assert client.post(
        f"/api/customers/{ramesh_id}/payment",
        json={"amount": 150, "description": "Cash", "transaction_date": today_d.isoformat()},
    ).status_code == 201
    assert client.post(
        f"/api/customers/{suresh_id}/credit",
        json={"amount": 300, "description": "Dal", "transaction_date": yesterday_d.isoformat()},
    ).status_code == 201
    assert client.post(
        f"/api/customers/{archived_id}/credit",
        json={"amount": 900, "transaction_date": today_d.isoformat()},
    ).status_code == 201
    assert client.patch(f"/api/customers/{archived_id}", json={"is_active": False}).status_code == 200

    # Last 7 days financial report (all transaction types)
    resp = client.get("/api/reports/financial?preset=last_7_days")
    assert resp.status_code == 200
    body = resp.json()

    assert body["period"]["preset"] == "last_7_days"
    assert body["summary"]["total_credits"] == 1800
    assert body["summary"]["credit_count"] == 3
    assert body["summary"]["total_payments"] == 150
    assert body["summary"]["payment_count"] == 1
    assert body["summary"]["net_credit"] == 1650
    assert body["summary"]["transaction_count"] == 4
    # Active customers only: Ramesh (450) + Suresh (300) = 750
    assert body["summary"]["total_outstanding"] == 750
    assert body["summary"]["outstanding_customer_count"] == 2

    assert len(body["credit_transactions"]) == 3
    assert len(body["payment_transactions"]) == 1
    assert len(body["ledger_activity"]) == 4
    assert body["customer_balances"][0] == {
        "customer_id": ramesh_id,
        "customer_name": "Ramesh",
        "outstanding_balance": 450,
        "period_credits": 600,
        "period_payments": 150,
    }

    # Filter ledger_activity by transaction_type=payment and date=today
    pay_resp = client.get("/api/reports/financial?preset=today&transaction_type=payment")
    assert pay_resp.status_code == 200
    pay_body = pay_resp.json()
    assert len(pay_body["ledger_activity"]) == 1
    assert pay_body["ledger_activity"][0]["transaction_type"] == "payment"
    assert pay_body["ledger_activity"][0]["amount"] == 150

    # Invalid transaction_type -> 422
    assert client.get("/api/reports/financial?transaction_type=refund").status_code == 422


def test_operations_report_and_sales_decision(client: TestClient) -> None:
    ramesh_id = ledger.add_customer("Ramesh")
    now_ist = datetime.now(money.IST_TIMEZONE)
    today_d = now_ist.date()
    yesterday_d = today_d - timedelta(days=1)
    tomorrow_d = today_d + timedelta(days=1)

    # Financial report explicitly excludes sales totals in first release
    fin_body = client.get("/api/reports/financial?preset=today").json()
    assert fin_body["sales_reporting"]["included"] is False
    assert fin_body["sales_reporting"]["decision"] == "excluded_in_first_release"

    # Purchases: 1 pending, 1 completed
    p_pending = client.post("/api/reminders", json={"item_name": "Milk"}).json()["reminder"]
    p_done = client.post("/api/reminders", json={"item_name": "Sugar"}).json()["reminder"]
    assert client.patch(f"/api/reminders/{p_done['id']}", json={"status": "completed"}).status_code == 200

    # Orders: due today, due tomorrow, overdue (required_date=yesterday, active), completed (delivered today)
    o_today = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Rice", "quantity": "5", "unit": "kg"}],
            "required_date": today_d.isoformat(),
        },
    ).json()["order"]
    o_tomorrow = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Oil", "quantity": "2", "unit": "L"}],
            "required_date": tomorrow_d.isoformat(),
        },
    ).json()["order"]
    o_overdue = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Flour", "quantity": "1", "unit": "kg"}],
            "required_date": yesterday_d.isoformat(),
        },
    ).json()["order"]
    o_completed = client.post(
        "/api/orders",
        json={
            "customer_id": ramesh_id,
            "items": [{"item_name": "Tea", "quantity": "1", "unit": "pack"}],
            "required_date": today_d.isoformat(),
        },
    ).json()["order"]
    assert client.patch(f"/api/orders/{o_completed['id']}", json={"status": "delivered"}).status_code == 200

    resp = client.get("/api/reports/operations?preset=today")
    assert resp.status_code == 200
    ops = resp.json()

    assert ops["purchases"]["pending_count"] == 1
    assert [p["id"] for p in ops["purchases"]["pending"]] == [p_pending["id"]]
    assert ops["purchases"]["completed_count"] == 1
    assert [p["id"] for p in ops["purchases"]["completed"]] == [p_done["id"]]

    assert ops["orders"]["due_today_count"] == 1
    assert [o["id"] for o in ops["orders"]["due_today"]] == [o_today["id"]]
    assert ops["orders"]["due_tomorrow_count"] == 1
    assert [o["id"] for o in ops["orders"]["due_tomorrow"]] == [o_tomorrow["id"]]
    assert ops["orders"]["overdue_count"] == 1
    assert [o["id"] for o in ops["orders"]["overdue"]] == [o_overdue["id"]]
    assert ops["orders"]["completed_count"] == 1
    assert [o["id"] for o in ops["orders"]["completed"]] == [o_completed["id"]]

    # Completed orders in yesterday-only range should be 0 (o_completed was delivered today)
    yday_ops = client.get("/api/reports/operations?preset=yesterday").json()
    assert yday_ops["orders"]["completed_count"] == 0


def test_empty_dashboard_and_reports(client: TestClient) -> None:
    dash = client.get("/api/dashboard").json()
    assert dash["today"]["total_credits"] == 0
    assert dash["today"]["total_payments"] == 0
    assert dash["today"]["transaction_count"] == 0
    assert dash["today"]["recent_transactions"] == []
    assert dash["outstanding"]["total_outstanding"] == 0
    assert dash["outstanding"]["customer_count"] == 0
    assert dash["purchase_items"]["pending_count"] == 0
    assert dash["orders"]["due_today_count"] == 0
    assert dash["orders"]["upcoming_count"] == 0

    fin = client.get("/api/reports/financial").json()
    assert fin["summary"]["total_credits"] == 0
    assert fin["summary"]["total_payments"] == 0
    assert fin["summary"]["total_outstanding"] == 0
    assert fin["credit_transactions"] == []
    assert fin["payment_transactions"] == []
    assert fin["customer_balances"] == []
    assert fin["ledger_activity"] == []

    ops = client.get("/api/reports/operations").json()
    assert ops["purchases"]["pending_count"] == 0
    assert ops["purchases"]["completed_count"] == 0
    assert ops["orders"]["due_today_count"] == 0
    assert ops["orders"]["due_tomorrow_count"] == 0
    assert ops["orders"]["overdue_count"] == 0
    assert ops["orders"]["completed_count"] == 0


def test_voided_transactions_excluded_and_totals_match_db(client: TestClient) -> None:
    from backend import database

    c1 = ledger.add_customer("Asha")
    c2 = ledger.add_customer("Babu")

    # Active + voided transactions (void_last voids the latest transaction per customer)
    tx_c1_valid = ledger.add_credit(c1, "400.25", description="Groceries")
    tx_c1_pay = ledger.add_payment(c1, "100.25", description="Part cash")
    tx_c1_void = ledger.add_credit(c1, "999.99", description="Mistake")
    tx_c2_valid = ledger.add_credit(c2, "250.50", description="Oil")
    tx_c2_pay_void = ledger.add_payment(c2, "200.00", description="Bounced")

    ledger.void_last(c1)
    ledger.void_last(c2)

    dash = client.get("/api/dashboard").json()
    fin = client.get("/api/reports/financial").json()

    # Trace directly to underlying SQLite records
    with database.db_session(write=False) as conn:
        row = conn.execute(
            """
            SELECT
                COALESCE(SUM(CASE WHEN is_voided = 0 AND transaction_type = 'credit' THEN amount_paise ELSE 0 END), 0),
                COALESCE(SUM(CASE WHEN is_voided = 0 AND transaction_type = 'payment' THEN amount_paise ELSE 0 END), 0),
                COUNT(CASE WHEN is_voided = 0 THEN 1 END)
            FROM transactions
            """
        ).fetchone()
    expected_credits = money.paise_to_rupees(int(row[0]))
    expected_payments = money.paise_to_rupees(int(row[1]))
    expected_count = int(row[2])

    assert expected_credits == 650.75
    assert expected_payments == 100.25
    assert expected_count == 3

    assert dash["today"]["total_credits"] == expected_credits
    assert dash["today"]["total_payments"] == expected_payments
    assert dash["today"]["transaction_count"] == expected_count
    assert dash["outstanding"]["total_outstanding"] == 550.5  # 300.00 + 250.50

    assert fin["summary"]["total_credits"] == expected_credits
    assert fin["summary"]["total_payments"] == expected_payments
    assert fin["summary"]["transaction_count"] == expected_count
    assert fin["summary"]["total_outstanding"] == 550.5
    returned_ids = {t["id"] for t in fin["ledger_activity"]}
    assert returned_ids == {tx_c1_valid, tx_c1_pay, tx_c2_valid}
    assert tx_c1_void not in returned_ids
    assert tx_c2_pay_void not in returned_ids


def test_ist_midnight_and_month_boundary_conditions(client: TestClient) -> None:
    from backend import database, reports

    c1 = ledger.add_customer("Boundary Customer")
    # Insert exact UTC timestamps straddling 2026-12-01 00:00:00 IST (= 2026-11-30T18:30:00Z)
    with database.db_session(write=True) as conn:
        # 2026-11-30 23:59:59 IST -> 2026-11-30T18:29:59Z
        conn.execute(
            """
            INSERT INTO transactions (customer_id, transaction_type, amount_paise, description, created_at)
            VALUES (?, 'credit', 10000, 'Just before IST midnight', '2026-11-30T18:29:59Z')
            """,
            (c1,),
        )
        # 2026-12-01 00:00:00 IST -> 2026-11-30T18:30:00Z
        conn.execute(
            """
            INSERT INTO transactions (customer_id, transaction_type, amount_paise, description, created_at)
            VALUES (?, 'credit', 25000, 'Exact IST midnight', '2026-11-30T18:30:00Z')
            """,
            (c1,),
        )

    ref_dec1 = datetime(2026, 12, 1, 9, 0, 0, tzinfo=money.IST_TIMEZONE)

    # Today (2026-12-01) and this_month (2026-12-01..2026-12-01) include only 250.00
    rep_today = reports.get_financial_report(preset="today", reference_dt=ref_dec1)
    assert rep_today["summary"]["total_credits"] == 250
    assert rep_today["summary"]["transaction_count"] == 1

    rep_month = reports.get_financial_report(preset="this_month", reference_dt=ref_dec1)
    assert rep_month["period"]["start_date"] == "2026-12-01"
    assert rep_month["summary"]["total_credits"] == 250

    # Yesterday (2026-11-30) includes only 100.00
    rep_yday = reports.get_financial_report(preset="yesterday", reference_dt=ref_dec1)
    assert rep_yday["period"]["start_date"] == "2026-11-30"
    assert rep_yday["summary"]["total_credits"] == 100
    assert rep_yday["summary"]["transaction_count"] == 1

    # Last 7 days (2026-11-25..2026-12-01) includes both (350.00)
    rep_7d = reports.get_financial_report(preset="last_7_days", reference_dt=ref_dec1)
    assert rep_7d["period"]["start_date"] == "2026-11-25"
    assert rep_7d["summary"]["total_credits"] == 350
    assert rep_7d["summary"]["transaction_count"] == 2
