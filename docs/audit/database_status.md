# Kirana Voice Khata — Database Investigation

## 1. Does the Project Use a Database?
**Yes.** The application uses **SQLite** via Python's built-in `sqlite3` module (no ORM, no migration framework like Alembic).

## 2. Database Connection & Configuration
Defined in [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L8-L20):
- **Default local path:** `DEFAULT_DATABASE_PATH = Path(__file__).resolve().parent.parent / "data" / "kirana.db"` ([data/kirana.db](file:///c:/Users/saiga/kirana-voice-khata/data/kirana.db)).
- **Environment override:** `DATABASE_PATH` env var (evaluated dynamically inside `get_connection()`, falling back to `DATABASE_PATH` module constant).
- **Render configuration:** [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml#L12-L13) sets `DATABASE_PATH=/var/data/kirana.db` backed by a 1 GB Render persistent disk.
- **Connection settings:**
  - `sqlite3.connect(database_path)` (creates parent directories automatically).
  - Executes `PRAGMA foreign_keys = ON` on every connection.
  - Uses default SQLite journal mode (not WAL) and default 5-second timeout; write contention in `pipeline.py` uses `BEGIN IMMEDIATE` and catches `"locked"`/`"busy"` operational errors as `retryable_error` (`503`).

## 3. Tables, Schema, and Relationships
Initialized on FastAPI startup (`lifespan` → `init_db()` in [backend/main.py](file:///c:/Users/saiga/kirana-voice-khata/backend/main.py#L20-L22)) via [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L23-L151):

### `customers`
| Column | Type / Constraints | Purpose |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Unique customer ID |
| `name` | `TEXT NOT NULL` | Display name as created |
| `normalized_name` | `TEXT NOT NULL UNIQUE` | Lowercased, single-spaced name for uniqueness |
| `created_at` | `TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP` | UTC creation timestamp |

### `transactions`
| Column | Type / Constraints | Purpose |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Unique ledger entry ID |
| `customer_id` | `INTEGER NOT NULL REFERENCES customers(id)` | Foreign key to `customers.id` |
| `transaction_type` | `TEXT NOT NULL CHECK (transaction_type IN ('credit', 'payment'))` | Credit sale vs repayment |
| `amount` | `INTEGER NOT NULL CHECK (amount > 0)` | Whole-rupee positive integer |
| `description` | `TEXT` | Optional item/note text |
| `created_at` | `TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP` | UTC timestamp |
| `is_voided` | `INTEGER NOT NULL DEFAULT 0 CHECK (is_voided IN (0, 1))` | Soft-void flag for `POST /api/undo` |
- **Index:** `idx_transactions_customer_id ON transactions(customer_id)`.

### `pending_entries`
| Column | Type / Constraints | Purpose |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Pending action ID |
| `customer_id` | `INTEGER REFERENCES customers(id)` | Nullable FK to `customers.id` |
| `transaction_type` | `TEXT CHECK (transaction_type IN ('credit', 'payment'))` | Proposed type |
| `amount` | `INTEGER CHECK (amount > 0)` | Proposed amount (`NULL` if missing/ambiguous) |
| `description` | `TEXT` | Proposed description |
| `created_at` | `TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP` | UTC creation timestamp (used for 5-min TTL) |
| `status` | `TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processing', 'confirmed', 'expired'))` | Lifecycle status |
| `extraction_json` | `TEXT` | Serialized `TransactionExtraction` JSON |
| `candidate_customer_ids_json` | `TEXT NOT NULL DEFAULT '[]'` | JSON array of candidate IDs for disambiguation |
| `cancelled_at` | `TEXT` | Timestamp when cancelled (used instead of a `'cancelled'` status value) |
| `interaction_state` | `TEXT NOT NULL DEFAULT 'transaction_confirmation' CHECK (...)` | `'transaction_confirmation'`, `'customer_creation_confirmation'`, or `'customer_created'` |
| `resumed_pending_id` | `INTEGER` | Logical link from customer-creation row to newly created transaction pending row |
- **Index:** `idx_pending_entries_customer_id ON pending_entries(customer_id)`.

### Inline Migrations
`init_db()` inspects `PRAGMA table_info(pending_entries)` and applies `ALTER TABLE` statements for newer columns (`status`, `extraction_json`, `candidate_customer_ids_json`, `cancelled_at`, `interaction_state`, `resumed_pending_id`), plus backfills legacy `extraction_json` and `candidate_customer_ids_json`.

## 4. Storage & Retrieval Patterns
- **Customers:** Inserted via `ledger.add_customer()` / `ledger._add_customer_on_connection()`; retrieved via `ledger.list_customers()` and `resolver.resolve_customer_on_connection()`.
- **Transactions:** Inserted only after confirmation via `ledger._add_transaction_on_connection()`; soft-voided via `ledger.void_last()`.
- **Balances & Summaries:** Computed dynamically on read via SQL `SUM(...)` queries in `ledger._get_balance_on_connection()` and `ledger.daily_summary()` ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L143-L250)).
- **Auxiliary Non-DB Storage:** [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L22) appends voice timing/outcome records to `data/voice_requests.jsonl` (132,893 bytes currently on disk).

## 5. Current Local DB State & Restart Persistence
Inspecting [data/kirana.db](file:///c:/Users/saiga/kirana-voice-khata/data/kirana.db) in read-only mode shows:
- `customers`: `5` rows (`రాము`, `సీత`, `వెంకటలక్ష్మి`, `రమేష్`, `అజయ్`)
- `transactions`: `6` rows (all `is_voided = 0`)
- `pending_entries`: `13` rows (`6` confirmed, `6` expired, `1` pending `customer_created`)

**Does data survive server restarts?**
- **Locally:** Yes, `data/kirana.db` persists on disk across Uvicorn restarts.
- **In Docker/Render (`render.yaml`):** Yes for **single-instance** restarts, *provided* the Render persistent disk (`/var/data`) is mounted and `DATABASE_PATH=/var/data/kirana.db` is set. However, `data/voice_requests.jsonl` writes to `/app/data/voice_requests.jsonl` on the ephemeral container filesystem and **does not** survive Render redeploys/restarts. SQLite also cannot scale horizontally across multiple instances.
