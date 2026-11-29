# Kirana Voice Khata — Business Rules & API Endpoint Specification

**API Mode:** Login-free, single-shop JSON/Multipart REST API (`backend/routes.py`, `backend/main.py`)  
**Monetary Convention:** All API payloads accept and return **rupees** (`amount`, `balance`, `total_credits`, `total_payments`, `unit_price`, `line_total`, `total_amount`) backed by exact **integer paise** storage (`amount_paise`, `unit_price_paise`, `line_total_paise`, `total_amount_paise`). Whole-rupee values return as integers (e.g., `500`); non-zero paise return as 2-decimal numbers (e.g., `22.5`).

---

## 1. Business Rules Specification

### 1.1 Customers
1. **Unique canonical names:** Customer names are normalized using `normalize_storage_name()` (NFKC Unicode normalization, lowercase, collapsed whitespace). Duplicate normalized names return `409 Conflict`.
2. **Honorific variant review (never auto-merge):** Before creating or renaming a customer, `find_honorific_similar_customers()` compares base names after stripping trailing honorifics (`anna`, `akka`, `garu`, `bhai`, `ji`, `sir`). Matching existing customers cause `409 Conflict` (`status: "similar_customers_found"`) unless the request explicitly sets `"confirm_similar": true`.
3. **Optional non-unique phone numbers:** Phone numbers are optional (`NULL` when omitted/blank), must be at least 10 characters when provided, and may be shared across multiple customers.
4. **Soft archiving:** Customers cannot be hard-deleted when referenced (`ON DELETE RESTRICT`). Setting `is_active = false` records `archived_at`, hides them from default listings (`GET /api/customers`) and fuzzy resolution, and rejects new credits, payments, orders, and pending confirmations (`409`) until reactivated (`is_active = true`).

### 1.2 Ledger Transactions & Reporting
1. **Balance formula:** `balance = SUM(credits) - SUM(payments)` across rows where `is_voided = 0`.
2. **Immutable amounts via soft voiding:** Transactions are never mutated or deleted to fix mistakes. Undo soft-voids the latest active transaction (`is_voided = 1`, `voided_at`, `void_reason`), retaining it in customer ledger history while excluding it from balances and daily summaries.
3. **Positive amounts only:** Both `credit` and `payment` entries must convert cleanly to `> 0` integer paise (`<= 2` decimal places, no float math internally).
4. **IST daily boundaries:** `daily_summary()` sums non-voided transactions falling inside `[00:00:00, +1 day)` in `Asia/Kolkata` (`IST`), queried as UTC ISO-8601 bounds.

### 1.3 Orders & Audited Billing
1. **Minimum item invariant:** Every order must contain at least one item (`>= 1`) at creation, item replacement, status progression, and billing.
2. **Quantity & total precision:** Item quantities are validated and stored as canonical decimal strings (`"0.5"`, `"2.5"`). Line totals and order totals are calculated with `Decimal` arithmetic into integer paise.
3. **Allowed status transitions:**
   * `draft` → `{pending, packed, ready, delivered, cancelled}`
   * `pending` → `{packed, ready, delivered, cancelled}`
   * `packed` → `{ready, delivered, cancelled}`
   * `ready` → `{delivered, cancelled}`
   * `delivered` → `{cancelled}` (only when unbilled or billing voided)
   * `cancelled` → terminal (cannot modify or re-open)
4. **Single `'original'` credit invariant:** `POST /api/orders/{id}/bill` creates one `'original'` credit transaction linked via `order_id` (`idx_transactions_unique_original_order`). Even after voiding, a second `'original'` credit is forbidden (`409 rebill_required`).
5. **Void before cancel:** Orders with `billing_status IN ('billed', 'rebilled')` cannot be cancelled (`409 order_billing_active`) until their linked credit transaction is explicitly voided via `POST /api/orders/{id}/void-billing` or `POST /api/undo`.
6. **Audited rebill:** Rebilling after voiding requires `POST /api/orders/{id}/rebill` with a non-blank `reason`. This creates a `'rebill'` transaction, preserves `billed_transaction_id` on the original transaction, updates `latest_transaction_id`, and logs a `'rebilled'` row in `order_billing_events`.
7. **Permanent cancellation audit:** Cancelled orders retain all `orders` and `order_items` rows (`ON DELETE RESTRICT`).

### 1.4 Purchase Reminders
* Standalone shop restocking records (`pending` | `completed` | `cancelled`) with canonical decimal `TEXT` quantities (`quantity`), optional `unit`, `YYYY-MM-DD` `reminder_date`, and `notes`. Not linked to customers or orders.

### 1.5 Voice/Text Pending Workflow
* Transactions extracted from speech or text (`add_credit`, `add_payment`, `undo_last`) create a `pending_entries` record expiring 5 minutes after `created_at` unless confirmed, clarified, or cancelled.
* Missing amount or customer details trigger `clarification_required`; multiple matching active customers return candidates for `POST /api/pending/{id}/customer`; unknown transaction customers prompt `customer_creation_confirmation`.
* Repeated cancellation of an already cancelled pending entry returns `409 already_cancelled`; confirming an expired entry returns `410 expired`.

---

## 2. REST API Endpoint Specification

### 2.1 System
| Method & Path | Purpose | Responses |
| --- | --- | --- |
| `GET /` | Serve Vite SPA `frontend/dist/index.html` or JSON status | `200` |
| `GET /health` | Render liveness check | `200 {"status": "ok"}` |
| `GET /health/db` | Verify live SQLite connection & schema version | `200 {"status": "ok", "connected": true, "schema_version": 1, ...}`; `503` when DB unavailable |
| `GET /health/ready` | Verify DB connectivity, prompt asset presence, frontend bundle flag, and boolean AI integration flags | `200 {"status": "ready", ...}`; `503` when core readiness checks fail |

### 2.2 Customers
| Method & Path | Request Body / Query | Responses |
| --- | --- | --- |
| `GET /api/customers` | Query: `include_archived: bool = false`, `q?: str` | `200 {"customers": [{id, name, phone, notes, is_active, archived_at, created_at, updated_at, balance}]}` |
| `GET /api/customers/check-duplicate` | Query: `name: str`, `exclude_id?: int` | `200 {"normalized_name", "exact_match", "similar_customers"}` |
| `GET /api/customers/{customer_id}` | — | `200 {"customer": {...}}`; `404` unknown ID |
| `POST /api/customers` | `{name, phone?, notes?, confirm_similar?: false}` | `201 {"status": "created", "customer": {...}, "similar_customers": [...]}`; `409` (`similar_customers_found` or `customer_exists`); `422` validation error |
| `PATCH /api/customers/{customer_id}` | `{name?, phone?, notes?, is_active?, confirm_similar?: false}` | `200 {"customer": {...}}`; `404` unknown ID; `409` (`similar_customers_found` or `customer_exists`); `422` validation error |

### 2.3 Ledger & Reporting
| Method & Path | Request Body | Responses |
| --- | --- | --- |
| `GET /api/customers/{customer_id}/ledger` | — | `200 {"customer_id", "customer_name", "is_active", "transactions": [...], "balance"}`; `404` unknown customer |
| `GET /api/customers/{customer_id}/balance` | — | `200 {"customer_id", "customer_name", "balance"}`; `404` unknown customer |
| `POST /api/customers/{customer_id}/credit` | `{"amount": int \| str, "description"?: str, "transaction_date"?: str}` (optional `Idempotency-Key` header) | `201 {"status": "created", "transaction_id", "transaction", "balance"}`; `404` unknown customer; `409` `customer_archived` / `idempotency_conflict`; `422` validation |
| `POST /api/customers/{customer_id}/payment` | `{"amount": int \| str, "description"?: str, "transaction_date"?: str}` (optional `Idempotency-Key` header) | `201 {"status": "created", "transaction_id", "transaction", "balance"}`; `404` unknown customer; `409` `customer_archived` / `idempotency_conflict`; `422` validation |
| `POST /api/undo` | `{"customer_id": int, "expected_transaction_id"?: int, "reason"?: str}` | `200 {"status": "voided", "transaction_id", "balance", "transaction"}` (also syncs `orders.billing_status = 'billing_voided'` if linked); `404` unknown customer; `409` no active transaction or stale `expected_transaction_id` |
| `GET /api/summary/today` | — | `200 {"total_credits", "total_payments", "transaction_count"}` (IST day) |
| `GET /api/dashboard` | — | `200 {"today", "outstanding", "purchase_items", "orders"}` |

### 2.4 Voice, Text & Pending Lifecycle
| Method & Path | Input | Responses |
| --- | --- | --- |
| `GET /api/intents` | Query: `executable_only: bool = false` | `200 {"intents": [{intent, legacy_key, category, requires_confirmation, executable_in_pipeline, required_entities, optional_entities, description}]}` |
| `POST /api/extract` | `{"text": str}` | `200 {"extraction": CommandExtraction, "resolved_required_date", "resolved_report_date"}`; `503` `gemini_not_configured`; `502` provider failure |
| `POST /api/text` | `{"text": str, "pending_id"?: int}` | `200` (`confirmation_required`, `clarification_required`, `customer_creation_confirmation`, `balance`, `daily_summary`, `unknown_intent`, `nothing_to_undo`, `cancelled`); `404`/`409`/`410`/`422`/`502`/`503` on pending/provider/input errors |
| `POST /api/voice` | Multipart form: `audio_file`, `pending_id?`, `language` (`te-IN` \| `en-IN`) | `200` / state-mapped status (`{transcript, result, spoken_reply, audio, timings_ms}`); `400`, `404`, `409`, `410`, `413`, `422`, `500`, `502`, `503`, `504` |
| `POST /api/confirm/{pending_id}` | — | `200` (`confirmed` or `voided` or `clarification_required`); `404` `not_found`; `409` (`already_confirmed`, `already_cancelled`, `confirmation_in_progress`, `customer_required`, `customer_archived`, `amount_required`, `nothing_to_undo`); `410` `expired`; `503` retryable lock |
| `POST /api/pending/{pending_id}/customer` | `{"customer_id": int}` | `200` (`confirmation_required`); `404`, `409` (including `customer_archived`, `nothing_to_undo`), `410`, `422` (`invalid_customer_selection`), `503` |
| `PATCH /api/pending/{pending_id}` | `{customer_id?, transaction_type? ("credit"\|"payment"), amount?, description?}` | `200` (`confirmation_required` \| `clarification_required`); `404`, `409` (`already_confirmed`, `cancelled`, `customer_archived`, `correction_not_supported`), `410`, `422`, `503` |
| `POST /api/cancel/{pending_id}` | — | `200 {"status": "cancelled", "pending_id", "expires_at"}`; `404` `not_found`; `409` (`already_cancelled`, `already_confirmed`, `confirmation_in_progress`); `410` `expired`; `503` |

### 2.5 Orders & Audited Billing
| Method & Path | Request Body / Query | Responses |
| --- | --- | --- |
| `POST /api/orders` | `{customer_id? \| (customer_name, customer_phone?), items: [{item_name, quantity, unit?, unit_price?}], order_date?, required_date?, notes?, special_instructions?, confirm?: true}` | `201 {"order": {...}}`; `404` unknown customer ID; `409` (`customer_archived`, `order_empty`); `422` validation |
| `GET /api/orders` | Query: `customer_id?`, `status?`, `required_date?`, `scope? ("today"\|"tomorrow"\|"upcoming")`, `q?` | `200 {"orders": [...]}`; `422` invalid filter |
| `GET /api/orders/{order_id}` | — | `200 {"order": {...}}` (includes `items` & `billing_events`); `404` unknown order |
| `PATCH /api/orders/{order_id}` | `{items?, status?, order_date?, required_date?, notes?, special_instructions?}` | `200 {"order": {...}}`; `404`; `409` (`order_cancelled`, `order_already_billed`, `order_empty`, `invalid_status_transition`, `order_billing_active`); `422` |
| `POST /api/orders/{order_id}/cancel` | — | `200 {"order": {...}}`; `404`; `409` (`order_billing_active`, `order_cancelled`) |
| `POST /api/orders/{order_id}/bill` | — | `200 {"order": {...}, "transaction": {...}}`; `404`; `409` (`order_already_billed`, `rebill_required`, `order_cancelled`, `order_empty`, `order_total_missing`, `customer_archived`) |
| `POST /api/orders/{order_id}/void-billing` | Optional `{"reason"?: str}` | `200 {"order": {...}}`; `404`; `409` (`order_not_billed`) |
| `POST /api/orders/{order_id}/rebill` | `{"reason": str}` (non-blank required) | `200 {"order": {...}, "transaction": {...}}`; `404`; `409` (`order_billing_not_voided`, `order_already_billed`, `order_cancelled`, `customer_archived`); `422` blank reason |

### 2.6 Purchase Reminders
| Method & Path | Request Body / Query | Responses |
| --- | --- | --- |
| `POST /api/reminders` | `{item_name, quantity?, unit?, reminder_date?, notes?, confirm_duplicate?: false}` | `201 {"reminder": {...}}`; `409` `duplicate_purchase_item`; `422` validation |
| `GET /api/reminders/check-duplicate` | Query: `item_name: str` | `200 {"item_name", "has_duplicate", "duplicates"}` |
| `GET /api/reminders` | Query: `status?`, `reminder_date?` | `200 {"reminders": [...]}`; `422` invalid filter |
| `PATCH /api/reminders/{reminder_id}` | `{item_name?, quantity?, unit?, reminder_date?, status?, notes?}` | `200 {"reminder": {...}}`; `404` unknown ID; `422` validation |

| `GET /api/reports/financial` | Query: `preset?`, `start_date?`, `end_date?`, `customer_id?`, `transaction_type?` (`all`/`credit`/`payment`) | `200` financial report (`period`, `summary`, `credit_transactions`, `payment_transactions`, `customer_balances`, `ledger_activity`, `sales_reporting`); `422` invalid params |
| `GET /api/reports/operations` | Query: `preset?`, `start_date?`, `end_date?` | `200` order & purchase report (`period`, `purchases` pending/completed, `orders` due_today/due_tomorrow/overdue/completed); `422` invalid params |

### Sales Reporting Decision (Phase 8 D)

- **Decision:** Exclude sales totals from the first release until an explicit sales workflow exists.
- **Rationale:** Ledger `credit` entries record customer credit/udhar (not necessarily completed cash sales), `payment` entries settle prior balances (not new sales), and flexible `orders` may be unpriced (`total_amount_paise IS NULL`). Treating every credit or payment as a sale would misrepresent shop revenue.
