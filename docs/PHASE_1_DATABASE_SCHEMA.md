# Kirana Voice Khata — Final SQLite v1 Schema & Migration Strategy

**Schema Version:** `1` (`PRAGMA user_version = 1`)  
**Database Engine:** SQLite (`sqlite3`, `WAL` journal mode)

---

## 1. Connection & Runtime Pragmas

Applied on every connection opened by `get_connection()` in [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L24-L31):

```sql
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 10000;
PRAGMA synchronous = NORMAL;
```

And enabled during `init_db()`:

```sql
PRAGMA journal_mode = WAL;
```

---

## 2. Complete Table Definitions (`v1`)

### 2.1 `schema_migrations`
Tracks applied schema versions.

| Column | Type | Constraints |
| --- | --- | --- |
| `version` | `INTEGER` | `PRIMARY KEY` |
| `name` | `TEXT` | `NOT NULL` |
| `applied_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |

### 2.2 `customers`
Stores active and archived customers with canonical uniqueness normalization (`normalize_storage_name`: NFKC + lowercase + collapsed spaces). Phone numbers are optional and non-unique.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `name` | `TEXT` | `NOT NULL CHECK (length(trim(name)) > 0)` |
| `normalized_name` | `TEXT` | `NOT NULL UNIQUE CHECK (length(trim(normalized_name)) > 0)` |
| `phone` | `TEXT` | `CHECK (phone IS NULL OR length(trim(phone)) >= 10)` |
| `notes` | `TEXT` | Nullable |
| `is_active` | `INTEGER` | `NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))` |
| `archived_at` | `TEXT` | Paired with `is_active`: NULL iff `is_active = 1`, non-NULL iff `is_active = 0` |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |

### 2.3 `orders`
Tracks customer orders and their linked ledger billing lifecycle.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `order_number` | `TEXT` | `NOT NULL UNIQUE CHECK (length(trim(order_number)) > 0)` (e.g., `ORD-0001`) |
| `customer_id` | `INTEGER` | `NOT NULL REFERENCES customers(id) ON DELETE RESTRICT` |
| `status` | `TEXT` | `NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'pending', 'packed', 'ready', 'delivered', 'cancelled'))` |
| `billing_status` | `TEXT` | `NOT NULL DEFAULT 'unbilled' CHECK (billing_status IN ('unbilled', 'billed', 'billing_voided', 'rebilled'))` |
| `billed_transaction_id` | `INTEGER` | `REFERENCES transactions(id) ON DELETE RESTRICT` |
| `latest_transaction_id` | `INTEGER` | `REFERENCES transactions(id) ON DELETE RESTRICT` |
| `total_amount_paise` | `INTEGER` | `CHECK (total_amount_paise IS NULL OR total_amount_paise >= 0)` |
| `notes` | `TEXT` | Nullable |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |

**Table Invariants (`CHECK`):**
* When `billing_status = 'unbilled'`, both `billed_transaction_id` and `latest_transaction_id` must be `NULL`; otherwise both must be non-`NULL`.
* `status != 'cancelled' OR billing_status IN ('unbilled', 'billing_voided')` (billed orders cannot be cancelled without first voiding the linked transaction).

### 2.4 `order_items`
Stores line items for an order (`>= 1` item enforced at creation, update, status progression, and billing).

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `order_id` | `INTEGER` | `NOT NULL REFERENCES orders(id) ON DELETE RESTRICT` |
| `item_name` | `TEXT` | `NOT NULL CHECK (length(trim(item_name)) > 0)` |
| `quantity` | `TEXT` | `NOT NULL`, positive canonical decimal string |
| `unit` | `TEXT` | Nullable |
| `unit_price_paise` | `INTEGER` | `CHECK (unit_price_paise IS NULL OR unit_price_paise >= 0)` |
| `line_total_paise` | `INTEGER` | `CHECK (line_total_paise IS NULL OR line_total_paise >= 0)` |

### 2.5 `transactions`
Append-only ledger entries stored in integer paise (`amount_paise`). Mistakes are soft-voided (`is_voided = 1`).

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `customer_id` | `INTEGER` | `NOT NULL REFERENCES customers(id) ON DELETE RESTRICT` |
| `transaction_type` | `TEXT` | `NOT NULL CHECK (transaction_type IN ('credit', 'payment'))` |
| `amount_paise` | `INTEGER` | `NOT NULL CHECK (amount_paise > 0)` |
| `description` | `TEXT` | Nullable |
| `items_json` | `TEXT` | `CHECK (items_json IS NULL OR json_valid(items_json))` |
| `order_id` | `INTEGER` | `REFERENCES orders(id) ON DELETE RESTRICT` |
| `billing_kind` | `TEXT` | NULL when `order_id IS NULL`; `'original'` or `'rebill'` when linked to an order |
| `is_voided` | `INTEGER` | `NOT NULL DEFAULT 0 CHECK (is_voided IN (0, 1))` |
| `voided_at` | `TEXT` | NULL iff `is_voided = 0`, non-NULL iff `is_voided = 1` |
| `void_reason` | `TEXT` | Nullable |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |

### 2.6 `order_billing_events`
Immutable audit log for order billing, voiding, and rebilling actions.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `order_id` | `INTEGER` | `NOT NULL REFERENCES orders(id) ON DELETE RESTRICT` |
| `transaction_id` | `INTEGER` | `NOT NULL REFERENCES transactions(id) ON DELETE RESTRICT` |
| `event_type` | `TEXT` | `NOT NULL CHECK (event_type IN ('billed', 'billing_voided', 'rebilled'))` |
| `reason` | `TEXT` | Required non-blank when `event_type = 'rebilled'` |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |

### 2.7 `pending_entries`
Stores uncommitted voice/text intents awaiting confirmation, customer disambiguation, or clarification.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `intent` | `TEXT` | `NOT NULL CHECK (intent IN ('add_credit', 'add_payment', 'undo_last'))` |
| `customer_id` | `INTEGER` | `REFERENCES customers(id) ON DELETE RESTRICT` |
| `transaction_type` | `TEXT` | `CHECK (transaction_type IS NULL OR transaction_type IN ('credit', 'payment'))` |
| `amount_paise` | `INTEGER` | `CHECK (amount_paise IS NULL OR amount_paise > 0)` |
| `description` | `TEXT` | Nullable |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'confirmed', 'cancelled', 'expired'))` |
| `interaction_state` | `TEXT` | `NOT NULL DEFAULT 'transaction_confirmation' CHECK (interaction_state IN ('transaction_confirmation', 'customer_creation_confirmation', 'customer_created'))` |
| `extraction_json` | `TEXT` | `CHECK (extraction_json IS NULL OR json_valid(extraction_json))` |
| `candidate_customer_ids_json` | `TEXT` | `NOT NULL DEFAULT '[]' CHECK (json_valid(candidate_customer_ids_json))` |
| `resumed_pending_id` | `INTEGER` | `REFERENCES pending_entries(id) ON DELETE SET NULL` |
| `resolved_transaction_id` | `INTEGER` | `REFERENCES transactions(id) ON DELETE SET NULL` |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |
| `expires_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '+5 minutes'))` |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |
| `cancelled_at` | `TEXT` | Paired with `status = 'cancelled'` |

### 2.8 `purchase_reminders`
Standalone shop restocking reminders.

| Column | Type | Constraints |
| --- | --- | --- |
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `item_name` | `TEXT` | `NOT NULL CHECK (length(trim(item_name)) > 0)` |
| `quantity` | `TEXT` | Positive canonical decimal string or NULL |
| `unit` | `TEXT` | Nullable |
| `reminder_date` | `TEXT` | `NULL` or `YYYY-MM-DD` |
| `status` | `TEXT` | `NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'cancelled'))` |
| `notes` | `TEXT` | Nullable |
| `created_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |
| `updated_at` | `TEXT` | `NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))` |

---

## 3. Indexes

* `idx_customers_active_id` on `customers(is_active, id)`
* `idx_transactions_customer_created` on `transactions(customer_id, created_at, id)`
* `idx_transactions_active_customer` on `transactions(customer_id, id DESC) WHERE is_voided = 0`
* `idx_transactions_active_created_at` on `transactions(created_at) WHERE is_voided = 0`
* `idx_transactions_unique_original_order` (**UNIQUE**) on `transactions(order_id) WHERE order_id IS NOT NULL AND billing_kind = 'original'`
* `idx_transactions_unique_active_order` (**UNIQUE**) on `transactions(order_id) WHERE order_id IS NOT NULL AND is_voided = 0`
* `idx_order_billing_events_order_id` on `order_billing_events(order_id, id)`
* `idx_pending_entries_status_expires` on `pending_entries(status, expires_at) WHERE status = 'pending'`
* `idx_pending_entries_customer_id` on `pending_entries(customer_id) WHERE customer_id IS NOT NULL`
* `idx_orders_customer_created` on `orders(customer_id, created_at DESC)`
* `idx_orders_status_created` on `orders(status, created_at DESC)`
* `idx_order_items_order_id` on `order_items(order_id)`
* `idx_purchase_reminders_status_date` on `purchase_reminders(status, reminder_date)`

---

## 4. Database Migration Strategy (`v0` → `v1`)

Implemented in `init_db()`, `backup_database()`, and `_migrate_v0_to_v1()` inside [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L250-L563):

1. **Idempotent Version Gate:** `init_db()` sets `PRAGMA journal_mode = WAL` and checks `PRAGMA user_version`. If `>= 1`, startup returns immediately without touching existing tables or creating backups.
2. **Online Backup First:** Before altering any `v0` table (`customers`, `transactions`, `pending_entries`), `backup_database()` uses SQLite's online backup API (`src.backup(dst)`) to write `<db_name>.v0.bak.<UTC_STAMP>`.
3. **Read-Only Pre-Migration Validation:**
   * Verifies `PRAGMA foreign_key_check` is clean when `customers` exists.
   * Re-normalizes customer names via `normalize_storage_name()` and aborts on blank or colliding normalized names.
   * Validates every legacy `transactions.amount` is a positive integer and transforms to `amount_paise = amount * 100`.
   * Deterministically backfills `pending_entries.intent` (`extraction_json.intent` or `interaction_state` + `transaction_type`); aborts with `RuntimeError` if any row cannot be resolved.
   * Normalizes legacy `YYYY-MM-DD HH:MM:SS` timestamps into `YYYY-MM-DDTHH:MM:SSZ` and converts legacy `cancelled_at` rows cleanly to `status = 'cancelled'`.
4. **Atomic Table Rebuild (`PRAGMA foreign_keys = OFF` before `BEGIN IMMEDIATE`):**
   * SQLite requires disabling `foreign_keys` outside the transaction before renaming/rebuilding referenced tables.
   * Inside `BEGIN IMMEDIATE`, renames `*_v0`, creates all v1 tables + indexes, inserts transformed rows, and drops `*_v0`.
5. **Verification & Commit:**
   * Runs `PRAGMA integrity_check` (`== "ok"`) and `PRAGMA foreign_key_check` (`== []`) inside the transaction, records version `1` in `schema_migrations`, sets `PRAGMA user_version = 1`, commits, then re-enables `PRAGMA foreign_keys = ON` in `finally` and verifies FK enforcement + integrity again.
   * Any exception triggers `rollback()` before `user_version` changes, leaving the `v0` database intact.
