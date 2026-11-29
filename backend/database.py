from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sqlite3
from typing import Any

from . import config
from .errors import DatabaseConnectionError
from .money import parse_utc_timestamp, utc_now_iso
from .resolver import normalize_storage_name


_LOGGER = logging.getLogger(__name__)
DEFAULT_DATABASE_PATH = config.DEFAULT_DATABASE_PATH
DATABASE_PATH = config.get_database_path(DEFAULT_DATABASE_PATH)
SCHEMA_VERSION = config.SCHEMA_VERSION


def _resolved_database_path() -> Path:
    return config.get_database_path(DATABASE_PATH)


def get_connection() -> sqlite3.Connection:
    database_path = _resolved_database_path()
    try:
        database_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        _LOGGER.exception("Unable to prepare SQLite database directory")
        raise DatabaseConnectionError("Database storage directory is unavailable") from error

    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            database_path, timeout=config.SQLITE_CONNECT_TIMEOUT_SECONDS
        )
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {config.SQLITE_BUSY_TIMEOUT_MS}")
        connection.execute("PRAGMA synchronous = NORMAL")
    except (sqlite3.Error, OSError) as error:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass
        _LOGGER.exception("Unable to open or configure SQLite connection")
        raise DatabaseConnectionError("Database connection failed") from error
    return connection


@contextmanager
def db_session(*, immediate: bool = False, write: bool = True) -> Iterator[sqlite3.Connection]:
    """Context-managed SQLite session with deterministic commit, rollback, and close."""
    connection = get_connection()
    try:
        if immediate:
            connection.execute("BEGIN IMMEDIATE")
        yield connection
        if write and connection.in_transaction:
            connection.commit()
    except Exception:
        if connection.in_transaction:
            try:
                connection.rollback()
            except sqlite3.Error:
                _LOGGER.exception("Failed to roll back SQLite transaction cleanly")
        raise
    finally:
        try:
            connection.close()
        except sqlite3.Error:
            _LOGGER.exception("Failed to close SQLite connection cleanly")


def get_db() -> Iterator[sqlite3.Connection]:
    """FastAPI dependency yielding a clean per-request SQLite session."""
    with db_session(write=True) as connection:
        yield connection


def check_database_health() -> dict[str, Any]:
    """Verify live SQLite connectivity and schema readiness without crashing."""
    try:
        with db_session(write=False) as connection:
            connection.execute("SELECT 1").fetchone()
            user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            foreign_keys = int(connection.execute("PRAGMA foreign_keys").fetchone()[0])
        return {
            "connected": True,
            "engine": "sqlite",
            "schema_version": user_version,
            "foreign_keys": bool(foreign_keys),
        }
    except (DatabaseConnectionError, sqlite3.Error, OSError):
        return {
            "connected": False,
            "engine": "sqlite",
            "error": "database_unavailable",
        }


def backup_database(database_path: Path, label: str = "v0") -> Path | None:
    if not database_path.exists() or database_path.stat().st_size == 0:
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = database_path.with_name(f"{database_path.name}.{label}.bak.{stamp}")
    with closing(sqlite3.connect(database_path, timeout=15.0)) as src, closing(
        sqlite3.connect(backup_path)
    ) as dst:
        src.backup(dst)
    return backup_path


_V1_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    normalized_name TEXT NOT NULL UNIQUE CHECK (length(trim(normalized_name)) > 0),
    phone TEXT CHECK (phone IS NULL OR length(trim(phone)) >= 10),
    notes TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    archived_at TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (
        (is_active = 1 AND archived_at IS NULL)
        OR (is_active = 0 AND archived_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_number TEXT NOT NULL UNIQUE CHECK (length(trim(order_number)) > 0),
    customer_id INTEGER REFERENCES customers(id) ON DELETE RESTRICT,
    guest_customer_name TEXT
        CHECK (guest_customer_name IS NULL OR length(trim(guest_customer_name)) > 0),
    guest_customer_phone TEXT
        CHECK (guest_customer_phone IS NULL OR length(trim(guest_customer_phone)) >= 10),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'pending', 'packed', 'ready', 'delivered', 'cancelled')),
    billing_status TEXT NOT NULL DEFAULT 'unbilled'
        CHECK (billing_status IN ('unbilled', 'billed', 'billing_voided', 'rebilled')),
    billed_transaction_id INTEGER REFERENCES transactions(id) ON DELETE RESTRICT,
    latest_transaction_id INTEGER REFERENCES transactions(id) ON DELETE RESTRICT,
    total_amount_paise INTEGER
        CHECK (total_amount_paise IS NULL OR total_amount_paise >= 0),
    notes TEXT,
    special_instructions TEXT,
    order_date TEXT
        CHECK (order_date IS NULL OR order_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    required_date TEXT
        CHECK (required_date IS NULL OR required_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (
        customer_id IS NOT NULL
        OR (guest_customer_name IS NOT NULL AND length(trim(guest_customer_name)) > 0)
    ),
    CHECK (
        (billing_status = 'unbilled' AND billed_transaction_id IS NULL AND latest_transaction_id IS NULL)
        OR (billing_status != 'unbilled' AND billed_transaction_id IS NOT NULL AND latest_transaction_id IS NOT NULL)
    ),
    CHECK (status != 'cancelled' OR billing_status IN ('unbilled', 'billing_voided'))
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
    item_name TEXT NOT NULL CHECK (length(trim(item_name)) > 0),
    quantity TEXT NOT NULL
        CHECK (
            length(trim(quantity)) > 0
            AND quantity NOT GLOB '*[^0-9.]*'
            AND quantity NOT LIKE '%.%.%'
            AND quantity != '.'
        ),
    unit TEXT,
    unit_price_paise INTEGER
        CHECK (unit_price_paise IS NULL OR unit_price_paise >= 0),
    line_total_paise INTEGER
        CHECK (line_total_paise IS NULL OR line_total_paise >= 0)
);

CREATE TABLE IF NOT EXISTS transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
    transaction_type TEXT NOT NULL
        CHECK (transaction_type IN ('credit', 'payment')),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    description TEXT,
    items_json TEXT CHECK (items_json IS NULL OR json_valid(items_json)),
    order_id INTEGER REFERENCES orders(id) ON DELETE RESTRICT,
    billing_kind TEXT,
    is_voided INTEGER NOT NULL DEFAULT 0 CHECK (is_voided IN (0, 1)),
    voided_at TEXT,
    void_reason TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (
        (order_id IS NULL AND billing_kind IS NULL)
        OR (order_id IS NOT NULL AND billing_kind IN ('original', 'rebill'))
    ),
    CHECK (
        (is_voided = 0 AND voided_at IS NULL)
        OR (is_voided = 1 AND voided_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS order_billing_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
    transaction_id INTEGER NOT NULL REFERENCES transactions(id) ON DELETE RESTRICT,
    event_type TEXT NOT NULL CHECK (event_type IN ('billed', 'billing_voided', 'rebilled')),
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    CHECK (event_type != 'rebilled' OR (reason IS NOT NULL AND length(trim(reason)) > 0))
);

CREATE TABLE IF NOT EXISTS pending_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    intent TEXT NOT NULL CHECK (intent IN ('add_credit', 'add_payment', 'undo_last')),
    customer_id INTEGER REFERENCES customers(id) ON DELETE RESTRICT,
    transaction_type TEXT
        CHECK (transaction_type IS NULL OR transaction_type IN ('credit', 'payment')),
    amount_paise INTEGER CHECK (amount_paise IS NULL OR amount_paise > 0),
    description TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'confirmed', 'cancelled', 'expired')),
    interaction_state TEXT NOT NULL DEFAULT 'transaction_confirmation'
        CHECK (interaction_state IN (
            'transaction_confirmation',
            'customer_creation_confirmation',
            'customer_created'
        )),
    extraction_json TEXT CHECK (extraction_json IS NULL OR json_valid(extraction_json)),
    candidate_customer_ids_json TEXT NOT NULL DEFAULT '[]'
        CHECK (json_valid(candidate_customer_ids_json)),
    resumed_pending_id INTEGER REFERENCES pending_entries(id) ON DELETE SET NULL,
    resolved_transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    expires_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '+5 minutes')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    cancelled_at TEXT,
    CHECK (
        (status = 'cancelled' AND cancelled_at IS NOT NULL)
        OR (status != 'cancelled' AND cancelled_at IS NULL)
    )
);

CREATE TABLE IF NOT EXISTS purchase_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_name TEXT NOT NULL CHECK (length(trim(item_name)) > 0),
    quantity TEXT
        CHECK (
            quantity IS NULL
            OR (
                length(trim(quantity)) > 0
                AND quantity NOT GLOB '*[^0-9.]*'
                AND quantity NOT LIKE '%.%.%'
                AND quantity != '.'
            )
        ),
    unit TEXT,
    reminder_date TEXT
        CHECK (reminder_date IS NULL OR reminder_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'completed', 'cancelled')),
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""

_V1_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_customers_active_id
    ON customers(is_active, id);

CREATE INDEX IF NOT EXISTS idx_transactions_customer_created
    ON transactions(customer_id, created_at, id);

CREATE INDEX IF NOT EXISTS idx_transactions_active_customer
    ON transactions(customer_id, id DESC)
    WHERE is_voided = 0;

CREATE INDEX IF NOT EXISTS idx_transactions_active_created_at
    ON transactions(created_at)
    WHERE is_voided = 0;

CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_unique_original_order
    ON transactions(order_id)
    WHERE order_id IS NOT NULL AND billing_kind = 'original';

CREATE UNIQUE INDEX IF NOT EXISTS idx_transactions_unique_active_order
    ON transactions(order_id)
    WHERE order_id IS NOT NULL AND is_voided = 0;

CREATE INDEX IF NOT EXISTS idx_order_billing_events_order_id
    ON order_billing_events(order_id, id);

CREATE INDEX IF NOT EXISTS idx_pending_entries_status_expires
    ON pending_entries(status, expires_at)
    WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS idx_pending_entries_customer_id
    ON pending_entries(customer_id)
    WHERE customer_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_orders_customer_created
    ON orders(customer_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_orders_status_created
    ON orders(status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_order_items_order_id
    ON order_items(order_id);

CREATE INDEX IF NOT EXISTS idx_purchase_reminders_status_date
    ON purchase_reminders(status, reminder_date);
"""


def _normalize_iso_timestamp(value: str) -> str:
    return parse_utc_timestamp(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def _derive_legacy_pending_row(row: tuple) -> tuple:
    """Validate and transform a v0 pending_entries row into v1 column values."""
    (
        entry_id,
        customer_id,
        transaction_type,
        amount,
        description,
        created_at,
        status,
        extraction_json,
        candidate_json,
        cancelled_at,
        interaction_state,
        resumed_pending_id,
    ) = row

    # Handle legacy JSON wrapper in description if extraction_json was not backfilled yet.
    if extraction_json is None and description is not None:
        try:
            wrapper = json.loads(description)
        except (TypeError, json.JSONDecodeError):
            wrapper = None
        if isinstance(wrapper, dict) and isinstance(wrapper.get("extraction"), dict):
            description = wrapper.get("description")
            extraction_json = json.dumps(wrapper["extraction"], ensure_ascii=False)

    intent: str | None = None
    if extraction_json is not None:
        try:
            parsed_extraction = json.loads(extraction_json)
        except (TypeError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Legacy pending_entries row {entry_id} has invalid extraction_json"
            ) from error
        if not isinstance(parsed_extraction, dict):
            raise RuntimeError(
                f"Legacy pending_entries row {entry_id} extraction_json must be an object"
            )
        candidate_intent = parsed_extraction.get("intent")
        if candidate_intent in {"add_credit", "add_payment", "undo_last"}:
            intent = candidate_intent

    if intent is None:
        if interaction_state in {
            "transaction_confirmation",
            "customer_creation_confirmation",
            "customer_created",
        }:
            if transaction_type == "credit":
                intent = "add_credit"
            elif transaction_type == "payment":
                intent = "add_payment"

    if intent is None:
        raise RuntimeError(
            f"Cannot deterministically backfill intent for pending_entries row {entry_id}"
        )

    if candidate_json is None or candidate_json == "[]":
        if customer_id is not None:
            candidate_json = json.dumps([customer_id])
        else:
            candidate_json = "[]"
    else:
        json.loads(candidate_json)

    created_dt = parse_utc_timestamp(created_at)
    created_iso = created_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    from datetime import timedelta

    expires_iso = (created_dt + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cancelled_iso = _normalize_iso_timestamp(cancelled_at) if cancelled_at else None
    updated_iso = cancelled_iso or created_iso
    final_status = "cancelled" if cancelled_iso is not None else (status or "pending")
    amount_paise = int(amount) * 100 if amount is not None else None

    return (
        entry_id,
        intent,
        customer_id,
        transaction_type,
        amount_paise,
        description,
        final_status,
        interaction_state or "transaction_confirmation",
        extraction_json,
        candidate_json,
        resumed_pending_id,
        None,
        created_iso,
        expires_iso,
        updated_iso,
        cancelled_iso,
    )


def _migrate_v0_to_v1(
    connection: sqlite3.Connection,
    existing_tables: set[str],
) -> None:
    customers_existed = "customers" in existing_tables
    transactions_existed = "transactions" in existing_tables
    pending_existed = "pending_entries" in existing_tables

    # Pre-migration validation (read-only checks).
    if customers_existed:
        fk_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        if fk_errors:
            raise RuntimeError(f"Pre-migration foreign key errors detected: {fk_errors}")

        raw_customers = connection.execute(
            "SELECT id, name, normalized_name, created_at FROM customers ORDER BY id ASC"
        ).fetchall()
        seen_normalized: set[str] = set()
        migrated_customers = []
        for cid, name, _stored_norm, created_at in raw_customers:
            norm = normalize_storage_name(name)
            if not norm or norm in seen_normalized:
                raise RuntimeError(
                    f"Duplicate or blank normalized customer name for customer ID {cid}"
                )
            seen_normalized.add(norm)
            created_iso = _normalize_iso_timestamp(created_at)
            migrated_customers.append((cid, name.strip(), norm, created_iso, created_iso))
    else:
        migrated_customers = []

    if transactions_existed:
        raw_transactions = connection.execute(
            """
            SELECT id, customer_id, transaction_type, amount, description, created_at, is_voided
            FROM transactions
            ORDER BY id ASC
            """
        ).fetchall()
        migrated_transactions = []
        for tid, cid, ttype, amount, desc, created_at, is_voided in raw_transactions:
            if type(amount) is not int or amount <= 0:
                raise RuntimeError(f"Invalid legacy transaction amount on ID {tid}")
            created_iso = _normalize_iso_timestamp(created_at)
            voided_at = created_iso if is_voided else None
            void_reason = "legacy_void" if is_voided else None
            migrated_transactions.append(
                (
                    tid,
                    cid,
                    ttype,
                    amount * 100,
                    desc,
                    None,
                    None,
                    None,
                    is_voided,
                    voided_at,
                    void_reason,
                    created_iso,
                )
            )
    else:
        migrated_transactions = []

    if pending_existed:
        cols = {
            row[1] for row in connection.execute("PRAGMA table_info(pending_entries)")
        }
        select_exprs = [
            "id",
            "customer_id",
            "transaction_type",
            "amount",
            "description",
            "created_at",
            "status" if "status" in cols else "'pending'",
            "extraction_json" if "extraction_json" in cols else "NULL",
            "candidate_customer_ids_json" if "candidate_customer_ids_json" in cols else "'[]'",
            "cancelled_at" if "cancelled_at" in cols else "NULL",
            "interaction_state" if "interaction_state" in cols else "'transaction_confirmation'",
            "resumed_pending_id" if "resumed_pending_id" in cols else "NULL",
        ]
        raw_pending = connection.execute(
            f"SELECT {', '.join(select_exprs)} FROM pending_entries ORDER BY id ASC"
        ).fetchall()
        migrated_pending = [_derive_legacy_pending_row(row) for row in raw_pending]
    else:
        migrated_pending = []

    # Step 1: Disable foreign keys BEFORE BEGIN IMMEDIATE (SQLite requirement).
    if connection.in_transaction:
        connection.commit()
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute("BEGIN IMMEDIATE")
    try:
        if customers_existed:
            connection.execute("ALTER TABLE customers RENAME TO customers_v0")
        if transactions_existed:
            connection.execute("ALTER TABLE transactions RENAME TO transactions_v0")
        if pending_existed:
            connection.execute("ALTER TABLE pending_entries RENAME TO pending_entries_v0")

        connection.executescript(_V1_TABLES_SQL)

        if customers_existed:
            connection.executemany(
                """
                INSERT INTO customers (
                    id, name, normalized_name, phone, notes, is_active,
                    archived_at, created_at, updated_at
                )
                VALUES (?, ?, ?, NULL, NULL, 1, NULL, ?, ?)
                """,
                migrated_customers,
            )
            connection.execute("DROP TABLE customers_v0")

        if transactions_existed:
            connection.executemany(
                """
                INSERT INTO transactions (
                    id, customer_id, transaction_type, amount_paise, description,
                    items_json, order_id, billing_kind, is_voided, voided_at,
                    void_reason, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                migrated_transactions,
            )
            connection.execute("DROP TABLE transactions_v0")

        if pending_existed:
            connection.executemany(
                """
                INSERT INTO pending_entries (
                    id, intent, customer_id, transaction_type, amount_paise,
                    description, status, interaction_state, extraction_json,
                    candidate_customer_ids_json, resumed_pending_id,
                    resolved_transaction_id, created_at, expires_at,
                    updated_at, cancelled_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                migrated_pending,
            )
            connection.execute("DROP TABLE pending_entries_v0")

        connection.executescript(_V1_INDEXES_SQL)

        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if integrity != ("ok",):
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")

        if customers_existed:
            fk_after = connection.execute("PRAGMA foreign_key_check").fetchall()
            if fk_after:
                raise RuntimeError(f"Post-migration foreign key errors: {fk_after}")

        connection.execute(
            """
            INSERT INTO schema_migrations (version, name, applied_at)
            VALUES (?, ?, ?)
            """,
            (1, "v1_paise_orders_reminders_audit", utc_now_iso()),
        )
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
    except Exception:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")

    if connection.execute("PRAGMA foreign_keys").fetchone() != (1,):
        raise RuntimeError("Failed to re-enable PRAGMA foreign_keys after migration")
    if customers_existed:
        fk_verify = connection.execute("PRAGMA foreign_key_check").fetchall()
        if fk_verify:
            raise RuntimeError(f"Post-commit foreign key check failed: {fk_verify}")


def _ensure_orders_columns(connection: sqlite3.Connection) -> None:
    table_info = connection.execute("PRAGMA table_info(orders)").fetchall()
    if not table_info:
        return
    cols = {row[1]: row for row in table_info}

    # If customer_id was NOT NULL on an older v1 DB, rebuild orders cleanly with nullable customer_id.
    cust_info = cols.get("customer_id")
    if cust_info is not None and int(cust_info[3]) == 1:
        if connection.in_transaction:
            connection.commit()
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute("BEGIN IMMEDIATE")
        try:
            existing_rows = connection.execute(
                f"""
                SELECT id, order_number, customer_id,
                       {"guest_customer_name" if "guest_customer_name" in cols else "NULL"},
                       {"guest_customer_phone" if "guest_customer_phone" in cols else "NULL"},
                       status, billing_status, billed_transaction_id, latest_transaction_id,
                       total_amount_paise, notes,
                       {"special_instructions" if "special_instructions" in cols else "NULL"},
                       {"order_date" if "order_date" in cols else "NULL"},
                       {"required_date" if "required_date" in cols else "NULL"},
                       created_at, updated_at
                FROM orders
                ORDER BY id ASC
                """
            ).fetchall()
            connection.execute("DROP TABLE orders")
            connection.execute(
                """
                CREATE TABLE orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    order_number TEXT NOT NULL UNIQUE CHECK (length(trim(order_number)) > 0),
                    customer_id INTEGER REFERENCES customers(id) ON DELETE RESTRICT,
                    guest_customer_name TEXT
                        CHECK (guest_customer_name IS NULL OR length(trim(guest_customer_name)) > 0),
                    guest_customer_phone TEXT
                        CHECK (guest_customer_phone IS NULL OR length(trim(guest_customer_phone)) >= 10),
                    status TEXT NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'pending', 'packed', 'ready', 'delivered', 'cancelled')),
                    billing_status TEXT NOT NULL DEFAULT 'unbilled'
                        CHECK (billing_status IN ('unbilled', 'billed', 'billing_voided', 'rebilled')),
                    billed_transaction_id INTEGER REFERENCES transactions(id) ON DELETE RESTRICT,
                    latest_transaction_id INTEGER REFERENCES transactions(id) ON DELETE RESTRICT,
                    total_amount_paise INTEGER
                        CHECK (total_amount_paise IS NULL OR total_amount_paise >= 0),
                    notes TEXT,
                    special_instructions TEXT,
                    order_date TEXT
                        CHECK (order_date IS NULL OR order_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
                    required_date TEXT
                        CHECK (required_date IS NULL OR required_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
                    CHECK (
                        customer_id IS NOT NULL
                        OR (guest_customer_name IS NOT NULL AND length(trim(guest_customer_name)) > 0)
                    ),
                    CHECK (
                        (billing_status = 'unbilled' AND billed_transaction_id IS NULL AND latest_transaction_id IS NULL)
                        OR (billing_status != 'unbilled' AND billed_transaction_id IS NOT NULL AND latest_transaction_id IS NOT NULL)
                    ),
                    CHECK (status != 'cancelled' OR billing_status IN ('unbilled', 'billing_voided'))
                )
                """
            )
            if existing_rows:
                connection.executemany(
                    """
                    INSERT INTO orders (
                        id, order_number, customer_id, guest_customer_name,
                        guest_customer_phone, status, billing_status,
                        billed_transaction_id, latest_transaction_id,
                        total_amount_paise, notes, special_instructions,
                        order_date, required_date, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    existing_rows,
                )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_orders_customer_status ON orders(customer_id, status)"
            )
            connection.commit()
        except Exception:
            if connection.in_transaction:
                connection.rollback()
            raise
        finally:
            connection.execute("PRAGMA foreign_keys = ON")
        return

    additions = (
        (
            "required_date",
            "TEXT CHECK (required_date IS NULL OR required_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')",
        ),
        (
            "order_date",
            "TEXT CHECK (order_date IS NULL OR order_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')",
        ),
        ("special_instructions", "TEXT"),
        ("guest_customer_name", "TEXT"),
        ("guest_customer_phone", "TEXT"),
    )
    added = False
    for col_name, col_def in additions:
        if col_name not in cols:
            connection.execute(f"ALTER TABLE orders ADD COLUMN {col_name} {col_def}")
            added = True
    if added:
        connection.commit()


def init_db() -> None:
    database_path = _resolved_database_path()
    with closing(get_connection()) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        user_version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if user_version >= SCHEMA_VERSION:
            _ensure_orders_columns(connection)
            return

        existing_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        if existing_tables & {"customers", "transactions", "pending_entries"}:
            backup_database(database_path, label="v0")
            _migrate_v0_to_v1(connection, existing_tables)
        else:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.executescript(_V1_TABLES_SQL + "\n" + _V1_INDEXES_SQL)
                connection.execute(
                    """
                    INSERT OR IGNORE INTO schema_migrations (version, name, applied_at)
                    VALUES (?, ?, ?)
                    """,
                    (1, "v1_paise_orders_reminders_audit", utc_now_iso()),
                )
                connection.execute("PRAGMA user_version = 1")
                connection.commit()
            except Exception:
                if connection.in_transaction:
                    connection.rollback()
                raise
