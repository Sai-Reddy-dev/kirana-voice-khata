# Kirana Voice Khata — Phase 1 Architecture & Technical Design

**Status:** Finalized & Implemented (`v1` single-shop, login-free architecture)  
**Target Environment:** Single FastAPI + SQLite (`sqlite3`) application serving prebuilt Vite static frontend (`frontend/dist`) on Render with persistent disk (`/var/data/kirana.db`).

---

## 1. Product & Architectural Scope

* **Single-shop model:** All records belong to one kirana shop (`data/kirana.db` or `DATABASE_PATH`). Multi-tenant `shops` / `shop_id` tables are intentionally omitted.
* **Login-free demo access:** No user accounts table (`users`), login screens, HTTP Basic Auth, or session/JWT middleware exist. All routes are directly accessible.
* **UI/REST scope for new entities:** Customers (create/edit/archive), Orders (items + audited billing), and Purchase Reminders are exposed over REST (`backend/routes.py`) and persisted in SQLite; Telugu voice/text AI extraction (`backend/extractor.py`, `backend/pipeline.py`) remains scoped to credit, payment, balance, summary, and undo intents.

---

## 2. System Architecture

```mermaid
flowchart LR
    UI["Frontend (Vanilla JS + Vite, frontend/dist)"] -->|"Same-origin HTTP /api/*"| API["FastAPI Router (backend/routes.py)"]
    UI -->|"GET / (SPA)"| Static["FastAPI Static / Health (backend/main.py)"]

    API -->|"POST /api/voice"| STT["Gnani Prisma STT (backend/stt.py)"]
    API -->|"POST /api/voice, /api/text"| Pipe["Transaction Pipeline (backend/pipeline.py)"]
    Pipe -->|"Extraction"| Gemini["Gemini Extraction (backend/extractor.py)"]
    Pipe -->|"Name Matching"| Resolver["Fuzzy Resolver (backend/resolver.py)"]
    Pipe -->|"Ledger Writes/Reads"| Ledger["Ledger Service (backend/ledger.py)"]
    API -->|"Voice Reply"| TTS["Gnani Timbre TTS (backend/tts.py)"]

    API -->|"/api/customers*"| Ledger
    API -->|"/api/orders*"| Orders["Order & Billing Service (backend/orders.py)"]
    API -->|"/api/reminders*"| Reminders["Reminders Service (backend/reminders.py)"]

    Orders --> Ledger
    Ledger --> Money["Exact Money & IST Helpers (backend/money.py)"]
    Orders --> Money
    Reminders --> Money
    Pipe --> Money

    Ledger --> DB["SQLite v1 + WAL (backend/database.py)"]
    Orders --> DB
    Reminders --> DB
    Pipe --> DB
```

### Layer Responsibilities

| Module | Responsibility |
| --- | --- |
| `backend/main.py` | FastAPI lifespan (`init_db()`), `/health`, `/health/db`, SPA static file serving from `frontend/dist` |
| `backend/config.py` | Centralized project paths, runtime timeouts, size limits, model defaults, and environment path resolution |
| `backend/errors.py` | Shared domain exception hierarchy (`KiranaError`, `DatabaseConnectionError`, `ArchivedCustomerError`, `SimilarCustomerConflict`, `OrderConflictError`), SQLite lock helpers, and global FastAPI error handlers |
| `backend/routes.py` | REST endpoints, request validation, HTTP status mapping (`404`, `409`, `410`, `422`, `502`, `503`), JSONL voice request latency logging |
| `backend/models.py` | Pydantic input/output models (`TransactionExtraction`, `CustomerCreate`/`Update`, `TransactionCreate`, `OrderCreate`/`Update`, `OrderRebillRequest`, `PurchaseReminderCreate`/`Update`) |
| `backend/money.py` | Float-free rupee ↔ paise `Decimal` conversions, canonical quantity formatting, line/order paise totals, UTC timestamps, IST calendar-day bounds |
| `backend/database.py` | SQLite connections (`WAL`, `foreign_keys = ON`, `busy_timeout = 10000`, `synchronous = NORMAL`), `db_session()`, `get_db()`, `DatabaseConnectionError`, `check_database_health()`, schema DDL, online backup & v0→v1 migration |
| `backend/resolver.py` | `normalize_storage_name` (NFKC + lowercase + space collapse), honorific stripping, active-customer RapidFuzz matching, honorific-equivalent review lookup |
| `backend/ledger.py` | Customer CRUD/archiving/honorific checks, active credit/payment writes, balance calculation, `void_last` (syncing linked order billing), IST `daily_summary` |
| `backend/pipeline.py` | Pending voice/text transaction lifecycle (`confirm_pending`, `cancel_pending`, `clarify_pending`, `select_pending_customer`, `handle_text`) |
| `backend/orders.py` | Multi-item orders, status workflow, cancellation guards, initial billing, explicit voiding, and audited rebilling |
| `backend/reminders.py` | Standalone purchase reminder CRUD & status transitions |
| `backend/stt.py`, `backend/extractor.py`, `backend/tts.py` | External speech-to-text, Gemini structured intent extraction, and text-to-speech synthesis |
| `frontend/api.js`, `frontend/app.js`, `frontend/voice.js`, `frontend/i18n.js` | Same-origin browser UI, microphone capture, pending confirmation/clarification/disambiguation state, Indian rupee formatting (including fractional paise) |

---

## 3. Entity Relationship Diagram

```mermaid
erDiagram
    customers ||--o{ transactions : "has ledger entries (ON DELETE RESTRICT)"
    customers ||--o{ orders : "places orders (ON DELETE RESTRICT)"
    customers ||--o{ pending_entries : "optional target customer (ON DELETE RESTRICT)"

    orders ||--|{ order_items : "contains >= 1 item (ON DELETE RESTRICT)"
    orders ||--o{ transactions : "linked credits via order_id (ON DELETE RESTRICT)"
    orders ||--o{ order_billing_events : "audit trail (ON DELETE RESTRICT)"
    orders o|--o| transactions : "billed_transaction_id (first original)"
    orders o|--o| transactions : "latest_transaction_id (most recent)"

    transactions ||--o{ order_billing_events : "event references tx"
    pending_entries o|--o| transactions : "resolved_transaction_id (ON DELETE SET NULL)"
    pending_entries o|--o| pending_entries : "resumed_pending_id (ON DELETE SET NULL)"

    purchase_reminders {
        INTEGER id PK
        TEXT item_name
        TEXT quantity
        TEXT unit
        TEXT reminder_date
        TEXT status
    }
```

### Key Cardinality & Referential Integrity Rules
1. **Customers → Ledger (`1:N`, `ON DELETE RESTRICT`):** Customers are archived (`is_active = 0`, `archived_at`), never hard-deleted while transactions/orders exist.
2. **Orders → Order Items (`1:N`, `ON DELETE RESTRICT`):** An order cannot be created or advanced with `0` items; cancelled orders retain their items permanently.
3. **Orders → Transactions (`1:0..N` historical, `1:0..1` active, `1:0..1` `'original'`):** Partial unique indexes guarantee an order never creates two `'original'` credits and never has two unvoided credits at the same time.
4. **Orders vs. Purchase Reminders (Independent):** `purchase_reminders` has no FK to `customers` or `orders`; it strictly tracks shop stock restocking items.

---

## 4. Technical Decisions Summary

| Area | Final Decision | Rationale |
| --- | --- | --- |
| Persistence Engine | Built-in Python `sqlite3` + raw SQL (`WAL` mode) | Zero extra ORM overhead, deterministic locking (`BEGIN IMMEDIATE`), direct transactional migration control |
| Versioning | `schema_migrations` + `PRAGMA user_version = 1` | Idempotent startup checks with explicit schema audit trail |
| Monetary Representation | Integer `*_paise` columns in DB; exact `Decimal` conversion; rupee fields in API | Eliminates floating-point rounding drift while preserving existing API field names (`amount`, `balance`, `total_credits`, `total_payments`) and returning fractional rupees when needed |
| Fractional Quantities | Canonical decimal `TEXT` (e.g., `"0.5"`, `"25.5"`) | Supports loose kirana weights/volumes (`0.5 kg`, `0.25 L`) validated with Python `Decimal` and SQLite `CHECK` constraints |
| Timestamps & Daily Reporting | Store UTC ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`); query IST (`Asia/Kolkata`) day UTC range | Fixes host-timezone drift on Render/Windows vs IST shopkeeper day boundaries; includes fixed `+05:30` fallback if `tzdata` is absent |
| Duplicate Customer Names | Shared `normalize_storage_name()` (`NFKC`, lowercase, collapsed spaces); honorific-similar names flagged (`409 similar_customers_found`) | Prevents accidental duplicates (`Ramesh` vs `Ramesh anna`) while never silently merging distinct people |
| Order Rebilling | Separate `billed_transaction_id` + `latest_transaction_id` + `order_billing_events` + required `reason` | Preserves immutable audit history across void and rebill cycles |

---

## 5. Design Validation Matrix

| Validation Check | Status | Verification Evidence |
| --- | --- | --- |
| Every approved feature has DB representation | Passed | `customers`, `transactions`, `pending_entries`, `orders`, `order_items`, `order_billing_events`, `purchase_reminders`, `schema_migrations` in [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py) |
| Customer relationships & archiving enforced | Passed | `resolve_customer_on_connection` filters `is_active = 1`; `_require_customer(..., require_active=True)` blocks new credits/payments/orders on archived customers |
| Order ↔ Order Item invariants enforced | Passed | `ON DELETE RESTRICT`, `>= 1` item enforcement, `Decimal` line/order totals in [backend/orders.py](file:///c:/Users/saiga/kirana-voice-khata/backend/orders.py) |
| Purchase reminders separated from orders | Passed | Dedicated `purchase_reminders` table & `/api/reminders*` endpoints |
| Duplicate/unnecessary multi-tenant or auth fields removed | Passed | No `shops` or `users` tables; login-free single-shop design enforced |
| Frontend alignment checked | Partial (UI pending for new entities) | `frontend/api.js` reads `balance`/`phone` & `customer_name`; `frontend/i18n.js` renders fractional paise; dedicated frontend UI screens for customer CRUD, orders, and reminders remain future frontend work |
