from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3

import pytest

from backend import database, ledger, money, pipeline


def _create_v0_database(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                normalized_name TEXT NOT NULL UNIQUE,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                transaction_type TEXT NOT NULL CHECK (transaction_type IN ('credit', 'payment')),
                amount INTEGER NOT NULL CHECK (amount > 0),
                description TEXT,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                is_voided INTEGER NOT NULL DEFAULT 0 CHECK (is_voided IN (0, 1)),
                FOREIGN KEY (customer_id) REFERENCES customers(id)
            );

            CREATE TABLE pending_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER,
                transaction_type TEXT CHECK (transaction_type IN ('credit', 'payment')),
                amount INTEGER CHECK (amount > 0),
                description TEXT,
                created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL DEFAULT 'pending' CHECK (
                    status IN ('pending', 'processing', 'confirmed', 'expired')
                ),
                extraction_json TEXT,
                candidate_customer_ids_json TEXT NOT NULL DEFAULT '[]',
                cancelled_at TIMESTAMP,
                interaction_state TEXT NOT NULL DEFAULT 'transaction_confirmation',
                resumed_pending_id INTEGER,
                FOREIGN KEY (customer_id) REFERENCES customers(id)
            );
            """
        )
        conn.execute(
            "INSERT INTO customers (id, name, normalized_name, created_at) VALUES (?, ?, ?, ?)",
            (1, "రాము", "రాము", "2026-11-28 08:00:00"),
        )
        conn.execute(
            """
            INSERT INTO transactions (id, customer_id, transaction_type, amount, description, created_at, is_voided)
            VALUES (1, 1, 'credit', 250, 'rice', '2026-11-28 08:05:00', 0),
                   (2, 1, 'payment', 100, NULL, '2026-11-28 08:10:00', 1)
            """
        )
        conn.execute(
            """
            INSERT INTO pending_entries (
                id, customer_id, transaction_type, amount, description,
                created_at, status, extraction_json, candidate_customer_ids_json,
                cancelled_at, interaction_state, resumed_pending_id
            )
            VALUES (1, 1, 'credit', 500, 'sugar', '2026-11-28 09:00:00', 'pending', ?, '[1]', NULL, 'transaction_confirmation', NULL),
                   (2, 1, 'credit', 300, 'oil', '2026-11-28 09:05:00', 'pending', ?, '[1]', '2026-11-28 09:06:00', 'transaction_confirmation', NULL),
                   (3, 1, NULL, NULL, NULL, '2026-11-28 09:10:00', 'confirmed', ?, '[1]', NULL, 'transaction_confirmation', NULL)
            """,
            (
                json.dumps(
                    {
                        "intent": "add_credit",
                        "customer_name": "రాము",
                        "amount": 500,
                        "items": [],
                        "confidence": "high",
                        "amount_ambiguous": False,
                        "description": "sugar",
                    }
                ),
                json.dumps(
                    {
                        "intent": "add_credit",
                        "customer_name": "రాము",
                        "amount": 300,
                        "items": [],
                        "confidence": "high",
                        "amount_ambiguous": False,
                        "description": "oil",
                    }
                ),
                json.dumps(
                    {
                        "intent": "undo_last",
                        "customer_name": "రాము",
                        "amount": None,
                        "items": [],
                        "confidence": "high",
                        "amount_ambiguous": False,
                        "description": None,
                    }
                ),
            ),
        )


def test_fresh_init_db_sets_v1_schema_and_pragmas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fresh.db"
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    database.init_db()
    database.init_db()  # idempotent second call

    assert list(tmp_path.glob("fresh.db*.bak.*")) == []
    with closing(database.get_connection()) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 10000
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert {
            "schema_migrations",
            "customers",
            "transactions",
            "pending_entries",
            "orders",
            "order_items",
            "order_billing_events",
            "purchase_reminders",
        }.issubset(tables)
        migrations = conn.execute(
            "SELECT version, name FROM schema_migrations"
        ).fetchall()
        assert len(migrations) == 1
        assert migrations[0][0] == 1


def test_v0_to_v1_migration_creates_backup_and_preserves_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "legacy.db"
    _create_v0_database(db_path)
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    database.init_db()

    backups = list(tmp_path.glob("legacy.db.v0.bak.*"))
    assert len(backups) == 1

    # Verify backup preserves intact v0 schema and amounts.
    with closing(sqlite3.connect(backups[0])) as bak_conn:
        assert bak_conn.execute("PRAGMA user_version").fetchone()[0] == 0
        tx_rows = bak_conn.execute(
            "SELECT id, amount, created_at, is_voided FROM transactions ORDER BY id"
        ).fetchall()
        assert tx_rows == [
            (1, 250, "2026-11-28 08:05:00", 0),
            (2, 100, "2026-11-28 08:10:00", 1),
        ]

    # Verify migrated database values and foreign keys.
    with closing(database.get_connection()) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

        tx_rows = conn.execute(
            "SELECT id, amount_paise, created_at, is_voided FROM transactions ORDER BY id"
        ).fetchall()
        assert tx_rows == [
            (1, 25000, "2026-11-28T08:05:00Z", 0),
            (2, 10000, "2026-11-28T08:10:00Z", 1),
        ]

        pending_rows = conn.execute(
            """
            SELECT id, intent, amount_paise, status, created_at, expires_at
            FROM pending_entries
            ORDER BY id
            """
        ).fetchall()
        assert pending_rows == [
            (1, "add_credit", 50000, "pending", "2026-11-28T09:00:00Z", "2026-11-28T09:05:00Z"),
            (2, "add_credit", 30000, "cancelled", "2026-11-28T09:05:00Z", "2026-11-28T09:10:00Z"),
            (3, "undo_last", None, "confirmed", "2026-11-28T09:10:00Z", "2026-11-28T09:15:00Z"),
        ]

    assert ledger.get_balance(1) == 250


def test_v0_migration_aborts_cleanly_on_invalid_pending_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "bad_legacy.db"
    _create_v0_database(db_path)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            """
            UPDATE pending_entries
            SET extraction_json = NULL,
                transaction_type = NULL
            WHERE id = 1
            """
        )
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    with pytest.raises(RuntimeError, match="Cannot deterministically backfill intent"):
        database.init_db()

    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        cols = [
            row[1]
            for row in conn.execute("PRAGMA table_info(transactions)").fetchall()
        ]
        assert "amount" in cols
        assert "amount_paise" not in cols


def test_v0_migration_rolls_back_atomically_on_mid_migration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fail_mid.db"
    _create_v0_database(db_path)
    monkeypatch.setattr(database, "DATABASE_PATH", db_path)

    def _fail_backfill(*_args, **_kwargs):
        raise RuntimeError("Simulated mid-migration failure")

    monkeypatch.setattr(database, "_derive_legacy_pending_row", _fail_backfill)

    with pytest.raises(RuntimeError, match="Simulated mid-migration failure"):
        database.init_db()

    with closing(sqlite3.connect(db_path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 0
        assert (
            conn.execute("SELECT amount FROM transactions WHERE id = 1").fetchone()[0]
            == 250
        )


def test_decimal_paise_precision_and_quantity_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "money.db")
    database.init_db()

    with pytest.raises(ValueError):
        money.rupees_to_paise(12.5)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        money.rupees_to_paise("12.345")
    with pytest.raises(ValueError):
        money.normalize_quantity_text(0)
    assert money.normalize_quantity_text("2.500") == "2.5"
    assert money.calculate_line_total_paise("0.5", 4500) == 2250

    cid = ledger.add_customer("Lakshmi")
    ledger.add_credit(cid, Decimal("22.50"), "half kg")
    ledger.add_payment(cid, "2.50")
    assert ledger.get_balance(cid) == 20

    ledger.add_credit(cid, "1.25")
    assert ledger.get_balance(cid) == 21.25


def test_ist_daily_summary_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(database, "DATABASE_PATH", tmp_path / "ist.db")
    database.init_db()
    cid = ledger.add_customer("Ravi")

    # IST day 2026-11-29 is [2026-11-28T18:30:00Z, 2026-11-29T18:30:00Z)
    with closing(database.get_connection()) as conn, conn:
        conn.execute(
            """
            INSERT INTO transactions (customer_id, transaction_type, amount_paise, created_at)
            VALUES (?, 'credit', 10000, '2026-11-28T18:29:59Z'),
                   (?, 'credit', 25050, '2026-11-28T18:30:00Z'),
                   (?, 'payment', 5025, '2026-11-29T18:29:59Z'),
                   (?, 'credit', 99900, '2026-11-29T18:30:00Z')
            """,
            (cid, cid, cid, cid),
        )

    fixed_ref = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(
        ledger,
        "ist_day_utc_bounds",
        lambda: money.ist_day_utc_bounds(fixed_ref),
    )

    summary = ledger.daily_summary()
    assert summary == {
        "total_credits": 250.5,
        "total_payments": 50.25,
        "transaction_count": 2,
    }
