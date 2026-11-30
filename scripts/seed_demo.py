"""Idempotent demo data seeder for Kirana Voice Khata (local and Render)."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from backend import config, database, ledger, money


@dataclass(frozen=True)
class DemoTransaction:
    transaction_type: str  # "credit" | "payment"
    amount: str
    description: str
    day_offset: int


@dataclass(frozen=True)
class DemoCustomer:
    name: str
    phone: str
    notes: str
    transactions: tuple[DemoTransaction, ...]


DEMO_CUSTOMERS: tuple[DemoCustomer, ...] = (
    DemoCustomer(
        name="Ramesh",
        phone="9848011101",
        notes="Regular kirana customer — Main Road",
        transactions=(
            DemoTransaction("credit", "650", "Rice 10kg & Dal", -5),
            DemoTransaction("credit", "420", "Cooking oil & spices", -2),
            DemoTransaction("payment", "500", "Cash partial payment", -1),
            DemoTransaction("credit", "280", "Milk, bread & eggs", 0),
        ),
    ),
    DemoCustomer(
        name="Suresh",
        phone="9848011102",
        notes="Tea stall owner — Temple Street",
        transactions=(
            DemoTransaction("credit", "900", "Monthly groceries", -4),
            DemoTransaction("credit", "350", "Tea powder & sugar", -1),
            DemoTransaction("payment", "400", "UPI payment", 0),
        ),
    ),
    DemoCustomer(
        name="Lakshmi",
        phone="9848011103",
        notes="Home kitchen account — Gandhi Nagar",
        transactions=(
            DemoTransaction("credit", "540", "Atta, rava & ghee", -3),
            DemoTransaction("payment", "300", "Cash payment", -1),
            DemoTransaction("credit", "260", "Vegetables & curd", 0),
        ),
    ),
    DemoCustomer(
        name="Kumar",
        phone="9848011104",
        notes="Bulk rice & provisions",
        transactions=(
            DemoTransaction("credit", "1200", "Rice bag 25kg", -6),
            DemoTransaction("payment", "700", "Partial cash", -3),
            DemoTransaction("credit", "180", "Detergent & soap", -2),
            DemoTransaction("payment", "280", "Cash payment", 0),
        ),
    ),
    DemoCustomer(
        name="Anitha",
        phone="9848011105",
        notes="Tailor shop next door",
        transactions=(
            DemoTransaction("credit", "450", "Pulses & spices", -4),
            DemoTransaction("credit", "175.50", "Snacks & biscuits", -1),
            DemoTransaction("payment", "200", "UPI partial payment", -1),
        ),
    ),
    DemoCustomer(
        name="Ravi",
        phone="9848011106",
        notes="Settled weekly account",
        transactions=(
            DemoTransaction("credit", "760", "Sunflower oil 5L", -5),
            DemoTransaction("payment", "760", "Full settlement cash", -2),
        ),
    ),
    DemoCustomer(
        name="Priya",
        phone="9848011107",
        notes="Evening provisions — Station Road",
        transactions=(
            DemoTransaction("credit", "320", "Sugar, salt & coffee", -2),
            DemoTransaction("credit", "190", "Biscuits & juice", 0),
            DemoTransaction("payment", "150", "Cash payment", 0),
        ),
    ),
    DemoCustomer(
        name="Mahesh",
        phone="9848011108",
        notes="Festival & dry fruits order",
        transactions=(
            DemoTransaction("credit", "1100", "Dry fruits & ghee", -3),
            DemoTransaction("payment", "350", "Advance cash", -2),
        ),
    ),
)


def expected_demo_balance(customer: DemoCustomer) -> int | float:
    """Calculate expected rupee balance from a DemoCustomer's transactions."""
    total_paise = 0
    for tx in customer.transactions:
        paise = money.rupees_to_paise(Decimal(tx.amount))
        if tx.transaction_type == "credit":
            total_paise += paise
        else:
            total_paise -= paise
    return money.paise_to_rupees(total_paise)


def seed_demo(*, reference_date: date | None = None) -> dict[str, Any]:
    """Safely seed demo customers and transactions into the active SQLite database."""
    db_path = config.get_database_path()
    database.init_db()

    base_date = (
        reference_date
        if reference_date is not None
        else datetime.now(money.IST_TIMEZONE).date()
    )

    customers_inserted = 0
    customers_skipped = 0
    transactions_inserted = 0
    transactions_skipped = 0
    seeded_customer_ids: list[tuple[DemoCustomer, int]] = []

    with database.db_session(immediate=True) as connection:
        existing_rows = connection.execute(
            "SELECT id, name FROM customers"
        ).fetchall()
        existing_by_name = {
            str(row[1]).strip().casefold(): int(row[0]) for row in existing_rows
        }

        for demo in DEMO_CUSTOMERS:
            key = demo.name.strip().casefold()
            if key in existing_by_name:
                customer_id = existing_by_name[key]
                customers_skipped += 1
            else:
                customer_id = ledger._add_customer_on_connection(
                    connection,
                    demo.name,
                    phone=demo.phone,
                    notes=demo.notes,
                )
                existing_by_name[key] = customer_id
                customers_inserted += 1

            seeded_customer_ids.append((demo, customer_id))

            existing_tx_rows = connection.execute(
                """
                SELECT transaction_type, amount_paise, COALESCE(description, '')
                FROM transactions
                WHERE customer_id = ? AND is_voided = 0
                """,
                (customer_id,),
            ).fetchall()
            existing_tx_keys = {
                (str(r[0]), int(r[1]), str(r[2])) for r in existing_tx_rows
            }

            for tx in demo.transactions:
                amount_paise = money.rupees_to_paise(Decimal(tx.amount))
                tx_key = (tx.transaction_type, amount_paise, tx.description)
                if tx_key in existing_tx_keys:
                    transactions_skipped += 1
                    continue

                tx_date = (base_date + timedelta(days=tx.day_offset)).isoformat()
                ledger._add_transaction_on_connection(
                    connection,
                    customer_id,
                    tx.amount,
                    tx.transaction_type,
                    tx.description,
                    transaction_date=tx_date,
                )
                existing_tx_keys.add(tx_key)
                transactions_inserted += 1

    balances: list[dict[str, Any]] = []
    for demo, customer_id in seeded_customer_ids:
        actual = ledger.get_balance(customer_id)
        expected = expected_demo_balance(demo)
        balances.append(
            {
                "customer_id": customer_id,
                "name": demo.name,
                "balance": actual,
                "expected": expected,
            }
        )

    return {
        "database_path": str(db_path),
        "customers_inserted": customers_inserted,
        "customers_skipped": customers_skipped,
        "transactions_inserted": transactions_inserted,
        "transactions_skipped": transactions_skipped,
        "balances": balances,
    }


def main() -> int:
    report = seed_demo()
    print(f"Database: {report['database_path']}")
    print(
        f"Customers: inserted={report['customers_inserted']}, "
        f"skipped={report['customers_skipped']}"
    )
    print(
        f"Transactions: inserted={report['transactions_inserted']}, "
        f"skipped={report['transactions_skipped']}"
    )
    print("Verified customer balances:")
    for item in report["balances"]:
        print(
            f"  - {item['name']} (ID {item['customer_id']}): "
            f"Rs {item['balance']} (expected Rs {item['expected']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
