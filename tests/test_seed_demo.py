import pytest
from fastapi.testclient import TestClient

from backend import ledger
from backend.main import app
from scripts.seed_demo import DEMO_CUSTOMERS, seed_demo


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_file = tmp_path / "seed_test.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_file))
    with TestClient(app) as test_client:
        yield test_client


def test_seed_demo_is_idempotent_and_preserves_existing_records(
    client: TestClient,
) -> None:
    # Pre-existing customer & transaction must not be deleted or overwritten
    venkat_id = ledger.add_customer("Venkat", phone="9000000001")
    ledger.add_credit(venkat_id, "500", description="Existing credit")

    first = seed_demo()
    assert first["customers_inserted"] == len(DEMO_CUSTOMERS)
    assert first["customers_skipped"] == 0
    assert first["transactions_inserted"] == sum(
        len(c.transactions) for c in DEMO_CUSTOMERS
    )
    assert first["transactions_skipped"] == 0

    by_name = {item["name"]: item for item in first["balances"]}
    assert by_name["Ramesh"]["balance"] == 850
    assert by_name["Suresh"]["balance"] == 850
    assert by_name["Lakshmi"]["balance"] == 500
    assert by_name["Kumar"]["balance"] == 400
    assert by_name["Anitha"]["balance"] == 425.5
    assert by_name["Ravi"]["balance"] == 0
    assert by_name["Priya"]["balance"] == 360
    assert by_name["Mahesh"]["balance"] == 750

    for item in first["balances"]:
        assert item["balance"] == item["expected"]

    # Second run must skip all demo customers and transactions
    second = seed_demo()
    assert second["customers_inserted"] == 0
    assert second["customers_skipped"] == len(DEMO_CUSTOMERS)
    assert second["transactions_inserted"] == 0
    assert second["transactions_skipped"] == sum(
        len(c.transactions) for c in DEMO_CUSTOMERS
    )

    # Pre-existing customer remains intact
    assert ledger.get_balance(venkat_id) == 500

    # New credit increases balance; payment decreases balance
    ramesh_id = by_name["Ramesh"]["customer_id"]
    suresh_id = by_name["Suresh"]["customer_id"]
    ledger.add_credit(ramesh_id, "500", description="Extra rice")
    ledger.add_payment(suresh_id, "300", description="Cash received")
    assert ledger.get_balance(ramesh_id) == 1350
    assert ledger.get_balance(suresh_id) == 550

    # Dashboard reflects live seeded + updated totals
    dash = client.get("/api/dashboard").json()
    assert dash["outstanding"]["total_outstanding"] == 4835.5
