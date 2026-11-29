from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import database, ledger, main


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "cust_mgmt.db")
    database.init_db()
    return TestClient(main.app)


def test_add_view_edit_and_search_customers(client: TestClient) -> None:
    c1 = client.post(
        "/api/customers",
        json={"name": "Ramesh Kumar", "phone": "9876543210", "notes": "Dairy lane"},
    )
    assert c1.status_code == 201
    cid = c1.json()["customer"]["id"]

    c2 = client.post(
        "/api/customers",
        json={"name": "Lakshmi Devi", "phone": "9123456789", "notes": "Monthly account"},
    )
    assert c2.status_code == 201
    cid2 = c2.json()["customer"]["id"]

    # Add credit so customer details show exact rupee balance.
    ledger.add_credit(cid, "125.50", "milk")

    detail = client.get(f"/api/customers/{cid}")
    assert detail.status_code == 200
    assert detail.json()["customer"]["name"] == "Ramesh Kumar"
    assert detail.json()["customer"]["phone"] == "9876543210"
    assert detail.json()["customer"]["notes"] == "Dairy lane"
    assert detail.json()["customer"]["balance"] == 125.5

    assert client.get("/api/customers/999").status_code == 404

    # Edit customer info.
    edited = client.patch(
        f"/api/customers/{cid}",
        json={"phone": "9998887776", "notes": "Main road corner"},
    )
    assert edited.status_code == 200
    assert edited.json()["customer"]["phone"] == "9998887776"
    assert edited.json()["customer"]["notes"] == "Main road corner"

    # Search by partial name, phone, notes, and fuzzy typo.
    by_name = client.get("/api/customers?q=lakshmi").json()["customers"]
    assert [c["id"] for c in by_name] == [cid2]

    by_phone = client.get("/api/customers?q=999888").json()["customers"]
    assert [c["id"] for c in by_phone] == [cid]

    by_notes = client.get("/api/customers?q=corner").json()["customers"]
    assert [c["id"] for c in by_notes] == [cid]

    by_fuzzy = client.get("/api/customers?q=Ramesha%20Kumar").json()["customers"]
    assert [c["id"] for c in by_fuzzy] == [cid]


def test_duplicate_detection_and_similar_name_handling(client: TestClient) -> None:
    created = client.post(
        "/api/customers",
        json={"name": "Ramesh", "phone": "9876543210"},
    )
    assert created.status_code == 201
    cid = created.json()["customer"]["id"]

    # Pre-check detects exact duplicate and close names.
    exact_check = client.get("/api/customers/check-duplicate", params={"name": "  ramesh "})
    assert exact_check.status_code == 200
    assert exact_check.json()["exact_match"]["id"] == cid

    # Close spelling variant ("Ramesha") triggers 409 similar_customers_found with score & reason.
    fuzzy_dup = client.post("/api/customers", json={"name": "Ramesha"})
    assert fuzzy_dup.status_code == 409
    detail = fuzzy_dup.json()["detail"]
    assert detail["status"] == "similar_customers_found"
    assert detail["similar_customers"][0]["customer_id"] == cid
    assert detail["similar_customers"][0]["match_reason"] == "similar_name"
    assert detail["similar_customers"][0]["score"] >= 85

    # Honorific variant also triggers 409 similar_customers_found and can be confirmed explicitly.
    honorific_dup = client.post("/api/customers", json={"name": "Ramesh anna"})
    assert honorific_dup.status_code == 409
    assert (
        honorific_dup.json()["detail"]["similar_customers"][0]["match_reason"]
        == "honorific_variant"
    )

    confirmed = client.post(
        "/api/customers",
        json={"name": "Ramesh anna", "confirm_similar": True},
    )
    assert confirmed.status_code == 201
    cid2 = confirmed.json()["customer"]["id"]
    assert cid2 != cid

    # Renaming an unrelated customer to a similar name also requires confirm_similar.
    other = client.post("/api/customers", json={"name": "Venkat"}).json()["customer"]
    rename_warn = client.patch(
        f"/api/customers/{other['id']}",
        json={"name": "Ramesha"},
    )
    assert rename_warn.status_code == 409
    assert rename_warn.json()["detail"]["status"] == "similar_customers_found"

    rename_ok = client.patch(
        f"/api/customers/{other['id']}",
        json={"name": "Ramesha", "confirm_similar": True},
    )
    assert rename_ok.status_code == 200
    assert rename_ok.json()["customer"]["name"] == "Ramesha"
