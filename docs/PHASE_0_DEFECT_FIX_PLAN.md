# Kirana Voice Khata — Phase 0 Prioritized Defect-Fix Plan

**Status:** Frozen at Phase 0 (Planning Only — No Fixes Implemented)  
**Scope:** Prioritized remediation plan for all verified defects from Phase 0 audit ([phase0_audit_report.md](file:///c:/Users/saiga/kirana-voice-khata/docs/phase0_audit_report.md)).  
**Constraints:** Preserve ledger math integrity, keep SQLite data intact, avoid broad dependency upgrades, and do not rewrite unrelated modules.

---

## Priority 1 (P1) — Core Functionality

### P1-1. Connect `undo_last` from Gemini Extraction to Backend Undo Logic
- **Severity:** High
- **Evidence from the audit:**
  - `TransactionExtraction.intent` in [backend/models.py](file:///c:/Users/saiga/kirana-voice-khata/backend/models.py#L20-L27) includes `"undo_last"`.
  - [prompts/extract_system.txt](file:///c:/Users/saiga/kirana-voice-khata/prompts/extract_system.txt#L9) and lines `49–53` explicitly instruct Gemini to extract `"undo_last"` (both with and without `customer_name`).
  - `pipeline.handle_text()` in [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L696-L740) handles `"daily_summary"`, `"check_balance"`, `"add_credit"`, and `"add_payment"`, so `"undo_last"` hits line `732` (`if extraction.intent not in {"add_credit", "add_payment"}`) and returns `status: "unknown_intent"`.
  - Meanwhile, `ledger.void_last(customer_id)` ([backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L208-L230)) and `POST /api/undo` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L195-L209)) already implement soft-voiding.
- **Affected files:**
  - [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py)
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) (`_voice_reply()`)
  - [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py) (if pending undo confirmation uses `pending_entries`)
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js), [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js)
- **Expected behavior:**
  - Speaking or typing an `undo_last` utterance (e.g., *"మోహన్ చివరి ఎంట్రీ undo చేయి"*) resolves the customer (or asks for clarification if missing/ambiguous, or defaults cleanly only if scoped to a single unambiguous target), shows a confirmation prompt with the target transaction details, and upon confirmation calls `ledger.void_last(customer_id)` to mark `is_voided = 1` and return updated balance.
  - Must **never** auto-void a transaction without confirmation.
- **Proposed fix:**
  1. Add an `extraction.intent == "undo_last"` branch in `pipeline.handle_text()` before the `add_credit`/`add_payment` guard.
  2. Resolve `extraction.customer_name` via `_resolve()` (or prompt `"Which customer's last transaction would you like to undo?"` when `customer_name` is null, and return candidate `matches` on `multiple_matches`).
  3. Stage a pending undo confirmation (e.g., extend `pending_entries.interaction_state` with `'undo_confirmation'` and allow `transaction_type` to be nullable for undo, or look up the target latest active `transaction_id` on confirmation) and return `status: "confirmation_required"` with `intent: "undo_last"`, `customer`, and target `transaction` preview.
  4. In `confirm_pending()`, execute `ledger.void_last()` inside the `BEGIN IMMEDIATE` transaction and return `status: "voided"` / `"confirmed"` with updated `balance`.
  5. Update `_voice_reply()` in [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L252-L287) and confirmation card rendering in [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L416-L463) to display undo confirmation clearly.
- **Regression tests required:**
  - `tests/test_pipeline.py`: `undo_last` with matched customer creates pending undo without voiding; `confirm_pending` voids latest active transaction and preserves history; `undo_last` with no transactions returns non-mutating error; `undo_last` with missing/ambiguous customer returns `clarification_required`.
  - `tests/test_api.py` & `tests/test_voice.py`: `/api/text` and `/api/voice` end-to-end `undo_last` → `avunu` / `POST /api/confirm/{id}`.
- **Dependencies or risks:**
  - Check existing SQLite `CHECK` constraints on `pending_entries` in [backend/database.py](file:///c:/Users/saiga/kirana-voice-khata/backend/database.py#L46-L66) (`interaction_state` and `transaction_type` constraints). Any schema adjustment must preserve existing rows in `data/kirana.db`.

---

### P1-2. Fix Clarification Entries so Users Can Supply Missing Amounts or Customer Information
- **Severity:** High
- **Evidence from the audit:**
  - In [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L765-L795), when `extraction.amount_ambiguous or extraction.amount is None` or `customer_resolution is None`, `handle_text()` inserts a `pending_entries` row and returns `status: "clarification_required"` with `pending_id`, `"What amount should I record?"`, or `"Which customer is this transaction for?"`.
  - However, no API endpoint exists to update `amount` or `customer_name`/`customer_id` on an existing `pending_id`. Calling `POST /api/confirm/{pending_id}` fails with `409 amount_required` or `409 customer_required` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L456-L478)).
  - Furthermore, if *both* customer is unknown (`not_found`) and amount is missing, `customer_creation_confirmation` is skipped (lines `759–764`), leaving an uncompletable `pending_entry`.
- **Affected files:**
  - [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py)
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py)
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js), [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js)
- **Expected behavior:**
  - When a `pending_id` requires a missing amount or customer name, the user can supply the missing detail via UI input, follow-up text, or follow-up voice message (`pending_id` attached), updating the existing pending entry and transitioning cleanly to `customer_creation_confirmation` (if new customer), `clarification_required` (if still missing/ambiguous), or `confirmation_required` (once complete).
  - Ambiguous or missing amounts must still never auto-save to `transactions`.
- **Proposed fix:**
  1. Add a pipeline helper (e.g., `pipeline.update_pending_details(pending_id, *, amount=None, customer_name=None)`) guarded by `BEGIN IMMEDIATE` and 5-minute TTL checks, validating `amount > 0` strictly and resolving `customer_name` via `resolver.resolve_customer_on_connection()`.
  2. Add `POST /api/pending/{pending_id}/clarify` (or allow follow-up `POST /api/text` / `POST /api/voice` when `pending_id` is passed for a `pending` entry awaiting clarification) to fill in the missing field without re-creating duplicate pending rows.
  3. Update `frontend/api.js` and `frontend/app.js` to render a clarification input/prompt when `status === "clarification_required"` so the user can type or speak the missing amount/customer name.
- **Regression tests required:**
  - Missing amount flow: `POST /api/text` (`"Sita ki 2 kilo biyyam appu"`) → `clarification_required` → supply `250` → `confirmation_required` → `confirm` → balance `250`.
  - Missing customer flow: supply customer name → resolves existing or enters `customer_creation_confirmation`.
  - Invalid/non-positive/zero amount clarification rejected with `422` without mutating ledger.
- **Dependencies or risks:**
  - Depends on **P1-3** (frontend `pendingId` propagation) for seamless voice/text follow-up clarification.

---

### P1-3. Fix Pending ID Propagation in Frontend Voice and Text Requests
- **Severity:** High
- **Evidence from the audit:**
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L303) calls `await postVoice(blob)` without passing `pendingId`, even when `#confirm-card` is open (`el.btnConfirm.dataset.pendingId`).
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L332) calls `await postText(text)` and [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L192-L198) `postText(text)` does not accept or send `pending_id` in the JSON body.
  - Backend [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L71-L88) and lines `446–470` require `pending_id` when spoken or typed `"avunu"`/`"అవును"` or `"vaddu"`/`"వద్దు"` is sent, resulting in `409 pending_id_required` from the UI.
- **Affected files:**
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js)
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js)
  - [frontend/test/api.test.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/api.test.js)
- **Expected behavior:**
  - When a pending action is active in the UI (`App.activePendingId` / `el.btnConfirm.dataset.pendingId`), `postVoice()` and `postText()` automatically include `pending_id` so spoken or typed `"అవును"`/`"avunu"` or `"వద్దు"`/`"vaddu"` confirms or cancels the active card; after confirmation/cancellation/new utterance completion, the active `pendingId` is cleared (or replaced by the returned `resumed_pending_id`).
- **Proposed fix:**
  1. Store `App.pendingId` explicitly in `App` state in [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L25-L38) (alongside button dataset attributes) when entering `transaction_confirmation`, `customer_creation_confirmation`, or `clarification_required`, and clear it on `confirmed`, `cancelled`, `expired`, or `hideConfirmCard()`.
  2. Update `postText(text, { pendingId } = {})` in [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L192-L198) to include `pending_id: Number(pendingId)` when set.
  3. Pass `{ pendingId: App.pendingId }` from `uploadVoice()` and `onSendText()` in `frontend/app.js`, and avoid calling `hideConfirmCard()` before `onSendText` if the user is replying to the active card (or capture `pendingId` before hiding).
- **Regression tests required:**
  - `frontend/test/api.test.js`: verify `postText("అవును", { pendingId: "18" })` sends `{ text: "అవును", pending_id: 18 }` and `postVoice(blob, { pendingId: "18" })` includes `pending_id`.
  - Frontend DOM tests (P3-1): verify spoken/typed `avunu`/`vaddu` while confirmation card is visible confirms/cancels and clears `App.pendingId`.
- **Dependencies or risks:**
  - Careful handling needed if a user speaks a *brand new* transaction while a prior confirmation card is still open: `routes.py` only uses `pending_id` when `_spoken_decision()` matches `avunu`/`vaddu`, otherwise `handle_text()` creates a new pending entry—so the frontend should update `App.pendingId` from the latest response.

---

### P1-4. Implement Customer Candidate Disambiguation UI Using Existing API
- **Severity:** High
- **Evidence from the audit:**
  - Backend [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L797-L809) returns `status: "clarification_required"` with `matches: [{customer_id, customer_name, score}]` and `pending_id`, and [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L146-L168) exposes `POST /api/pending/{pending_id}/customer`.
  - Frontend [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L272-L284) `normalizeState()` maps `"clarification_required"` to `"error"`, and has no function calling `POST /api/pending/{pending_id}/customer`.
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L357-L382) has no UI state or button rendering for candidate selection.
- **Affected files:**
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js)
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js)
  - [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js)
  - [frontend/styles.css](file:///c:/Users/saiga/kirana-voice-khata/frontend/styles.css)
- **Expected behavior:**
  - When multiple customers match (e.g., `"Suresh Kumar"` and `"Suresh Reddy"`), the UI displays a Telugu/English disambiguation card listing each candidate button (plus Cancel). Clicking a candidate calls `POST /api/pending/{pending_id}/customer` and transitions directly to `#confirm-card` (`transaction_confirmation`) without re-running Gemini extraction.
- **Proposed fix:**
  1. In [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js), map `clarification_required` (preserving `matches` array and `question`) to a dedicated UI state (e.g., `"customer_disambiguation"` when `Array.isArray(result.matches) && result.matches.length > 0`, or `"clarification"` otherwise) instead of `"error"`.
  2. Add `postSelectPendingCustomer(pendingId, customerId)` calling `POST /api/pending/${encodeURIComponent(pendingId)}/customer`.
  3. Render candidate selection buttons in [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js) with bilingual labels in [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js) and feed the returned `confirmation_required` payload into `showTransactionCard(result)`.
  4. Note: Also ensure `check_balance` `multiple_matches` (which has no `pending_id`, see `pipeline.py` lines `712–720`) can click a candidate to call `getLedger(customerId)` or open their balance directly.
- **Regression tests required:**
  - `frontend/test/api.test.js`: test `adaptBackendVoiceResponse` on `clarification_required` with `matches` and test `postSelectPendingCustomer(pendingId, customerId)`.
  - Frontend DOM tests (P3-1): verify clicking a candidate triggers `POST /api/pending/{id}/customer` and displays the confirmation card.
- **Dependencies or risks:**
  - Candidate list must handle XSS safely via existing `escapeHtml()` in `app.js`.

---

### P1-5. Ensure Repeated Cancellation Returns HTTP 409 Conflict Response
- **Severity:** Medium–High (API state consistency)
- **Evidence from the audit:**
  - `pipeline.cancel_pending()` in [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L582-L584) returns `_unavailable_result(pending_id, "cancelled", row[5])` (`{"status": "cancelled", ...}`) when `row[9]` (`cancelled_at`) is already non-null.
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L43-L66) `_pending_response()` maps `"cancelled"` to HTTP `409`, **but** lines `102–103` (`submit_text`) and lines `190–191` (`cancel`) short-circuit with `if result.get("status") == "cancelled": return result`, returning HTTP `200` on repeated cancellations.
  - By contrast, `confirm_pending()` on a cancelled entry returns `409`, and `submit_voice()` (lines `458–467`) returns `"already_cancelled"` (`409`).
- **Affected files:**
  - [backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py)
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py)
  - [tests/test_api.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_api.py), [tests/test_pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_pipeline.py)
- **Expected behavior:**
  - First cancellation returns `200` with `status: "cancelled"`.
  - Any subsequent cancellation attempt on the same `pending_id` (via `POST /api/cancel/{id}`, `POST /api/text`, or `POST /api/voice`) returns HTTP `409` with `already_cancelled` (consistent with `already_confirmed` on repeated confirmation).
- **Proposed fix:**
  1. In `pipeline.cancel_pending()` ([backend/pipeline.py](file:///c:/Users/saiga/kirana-voice-khata/backend/pipeline.py#L582-L584)), when `row[9] is not None` (and similarly for `resumed_row[9] is not None`), return `_unavailable_result(pending_id, "already_cancelled", row[5])` (and `"already_cancelled"` in `get_pending_entry` / `confirm_pending` or map `"already_cancelled": 409` in `_pending_response()`).
  2. Keep `confirm_pending()` returning `"cancelled"` (`409`) when confirming an already-cancelled entry so existing `tests/test_api.py` line `263` (`assert confirmation.json()["detail"]["status"] == "cancelled"`) stays 100% backward-compatible.
  3. Add `"already_cancelled": 409` to `status_codes` in `_pending_response()` ([backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L46-L56)), and simplify `submit_voice()` lines `458–469` to call `pipeline.cancel_pending()` directly once `cancel_pending` distinguishes `"cancelled"` vs `"already_cancelled"`.
- **Regression tests required:**
  - `test_repeated_cancellation_returns_conflict_409` for `POST /api/cancel/{id}` and `POST /api/text` (`"vaddu"`).
  - Verify existing `test_cancel_pending_prevents_confirmation` and `test_voice.py` `already_cancelled` tests still pass unchanged.
- **Dependencies or risks:**
  - Low risk; must verify `tests/test_api.py`, `tests/test_pipeline.py`, and `tests/test_voice.py` expectations on `status` strings (`"cancelled"` vs `"already_cancelled"`).

---

## Priority 2 (P2) — API and Frontend Consistency

### P2-1. Add Customer Balances to Customer-List Responses (`GET /api/customers`)
- **Severity:** Medium
- **Evidence from the audit:**
  - `ledger.list_customers()` in [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L168-L176) runs `SELECT id, name, created_at FROM customers ORDER BY id ASC`, omitting `balance`.
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L99), [#L104-L109](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L104-L109) (`adaptCustomers`, `sortCustomersByBalance`) and [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L666-L670) already support `balance` and currently fall back to `"అందుబాటులో లేదు · Not provided"` on every customer card.
- **Affected files:**
  - [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py)
  - [tests/test_api.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_api.py), [tests/test_ledger.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_ledger.py)
- **Expected behavior:**
  - `GET /api/customers` includes integer `balance` per customer calculated from non-voided `transactions` (`0` if no active transactions), enabling the frontend to display actual balances and sort highest dues first.
- **Proposed fix:**
  - Update `list_customers()` SQL query in [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py#L168-L176) to `LEFT JOIN transactions t ON t.customer_id = c.id AND t.is_voided = 0` and compute `COALESCE(SUM(CASE t.transaction_type WHEN 'credit' THEN t.amount WHEN 'payment' THEN -t.amount ELSE 0 END), 0) AS balance` grouped by `c.id`.
- **Regression tests required:**
  - Verify `GET /api/customers` returns `balance: 0` for new customers, net balance after credit + payment, and excludes voided transactions.
  - Verify existing tests checking `id`, `name`, `created_at` on `list_customers()` still pass.
- **Dependencies or risks:**
  - Check whether any existing test in `tests/test_api.py` or `tests/test_frontend_serving.py` asserts exact dict equality on customer objects (e.g., `assert customers.json() == ...`). Currently `test_api.py` line `353` checks `[customer["name"] ...]` and `test_frontend_serving.py` checks `{"customers": []}`.

---

### P2-2. Include Customer Name in Customer Ledger Responses (`GET /api/customers/{customer_id}/ledger`)
- **Severity:** Low–Medium
- **Evidence from the audit:**
  - `customer_ledger()` in [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py#L217-L228) returns `{"customer_id": customer_id, "transactions": transactions, "balance": balance}` without `customer_name`.
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L133) already reads `pickStr(data, ["customer_name", "name", "customerName"])`, and [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L756) relies on `fallbackName`.
- **Affected files:**
  - [backend/ledger.py](file:///c:/Users/saiga/kirana-voice-khata/backend/ledger.py) (add `get_customer_name` or `get_customer`)
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py)
  - [tests/test_api.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_api.py)
- **Expected behavior:**
  - `GET /api/customers/{customer_id}/ledger` includes `"customer_name": "<name>"` alongside `customer_id`, `transactions`, and `balance`.
- **Proposed fix:**
  - Fetch `name` from `customers` in `ledger` (or return it alongside validation in `_require_customer`) and include `"customer_name"` in the `customer_ledger()` JSON response.
- **Regression tests required:**
  - Assert `customer_ledger.json()["customer_name"] == "Asha"` in [tests/test_api.py](file:///c:/Users/saiga/kirana-voice-khata/tests/test_api.py#L343-L358).
- **Dependencies or risks:**
  - Additive non-breaking JSON field; zero risk to existing consumers.

---

### P2-3. Fix Incorrect `"Transaction recorded."` Toast Messages for `balance` and `daily_summary`
- **Severity:** High (misleading UX)
- **Evidence from the audit:**
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L280-L282) `normalizeState()` maps `"balance"` and `"daily_summary"` to `"success"`.
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L366-L369) executes `showSuccess(result.message || t.transactionSaved, t.transactionSavedEn)` for `case "success"`.
  - Because `pipeline.py` returns `{status: "balance", customer, balance}` and `{status: "daily_summary", summary}` without a `message` key (and `routes.py` `_voice_reply` lines `252–256` returns `None` for both), the UI displays **"లావాదేవీ నమోదైంది. / Transaction recorded."** when the shopkeeper asks for a balance or today's summary.
- **Affected files:**
  - [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js)
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js)
  - [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js)
  - [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) (optional Telugu/English `spoken_reply` for voice queries, checking `tests/test_voice.py` line `203` `test_voice_read_only_balance_skips_tts` first!)
- **Expected behavior:**
  - `check_balance` shows the customer's name and formatted balance (`₹...`) in the UI (and optionally opens their ledger or displays a clear bilingual result card/toast—never `"Transaction recorded."`).
  - `daily_summary` displays today's credits, payments, and transaction count cleanly (and refreshes summary cards).
  - `cancelled` shows cancellation message (`t.canceled`), not `"Transaction recorded."`.
- **Proposed fix:**
  1. In [frontend/api.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/api.js#L244-L284), return distinct normalized states (`"balance"`, `"daily_summary"`, `"cancelled"`) or populate `balance` and `summary` fields on the normalized response object.
  2. In [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L357-L382), add explicit `case "balance"`, `case "daily_summary"`, and `case "cancelled"` handlers in `handleVoiceOrTextResult()` with dedicated Telugu/English messages from [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js).
  3. Keep `routes.py` `_voice_reply()` returning `None` for `check_balance`/`daily_summary` unless `tests/test_voice.py` (`test_voice_read_only_balance_skips_tts`) is intentionally updated alongside it.
- **Regression tests required:**
  - `frontend/test/api.test.js`: verify `balance`, `daily_summary`, and `cancelled` responses do not fall back to `transactionSaved`.
  - Frontend DOM tests (P3-1): verify rendered toast/card displays customer balance or summary totals.
- **Dependencies or risks:**
  - Changing `normalizeState("balance")` / `normalizeState("daily_summary")` must align with existing assertions in `frontend/test/api.test.js`.

---

### P2-4. Show Useful Backend Error Messages Without Exposing Internal Details
- **Severity:** Medium
- **Evidence from the audit:**
  - `frontend/api.js` line `47` safely extracts `err.detail` via `formatBackendError(responseData)` (e.g., `"This pending transaction has expired."`, `"Speech recognition timed out."`), and [backend/routes.py](file:///c:/Users/saiga/kirana-voice-khata/backend/routes.py) already returns sanitized user-facing messages (never stack traces or DB paths, verified by `test_internal_database_errors_are_not_returned_to_clients`).
  - However, `handleApiError()` in [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js#L844-L854) ignores `err.detail` and always renders generic `t.serverError` (`"సర్వర్‌తో సమస్య. కొద్దిసేపట్లో మళ్లీ ప్రయత్నించండి."`), logging `err.debugDetail` only to `console.debug`.
- **Affected files:**
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js)
  - [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js)
- **Expected behavior:**
  - Known structured backend status/error codes (`expired`, `already_confirmed`, `already_cancelled`, `stt_timeout`, `stt_not_configured`, `stt_unavailable`, `invalid_audio`, `retryable_error`, `pending_id_required`) map to clear Telugu + English user-friendly messages in the toast; unknown 5xx errors fall back to `t.serverError` without exposing raw internal error objects.
- **Proposed fix:**
  - Map `err.responseData?.result?.error`, `err.responseData?.result?.status`, `err.responseData?.detail?.status`, and `err.status` (`410`, `409`, `413`, `503`, `504`) in `handleApiError()` to a bilingual lookup table in [frontend/i18n.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/i18n.js), falling back to `fallbackTe`/`t.serverError`.
- **Regression tests required:**
  - Frontend tests verifying 410 `expired`, 504 `stt_timeout`, and 500 internal error map to localized safe messages and never render raw stack traces.
- **Dependencies or risks:**
  - Must ensure `escapeHtml` / `textContent` is always used (already true for `el.toastTitle.textContent`).

---

## Priority 3 (P3) — Testing and Deployment

### P3-1. Add Frontend DOM Tests for Main App Workflows
- **Severity:** Medium
- **Evidence from the audit:**
  - [frontend/test/api.test.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/api.test.js) and [frontend/test/pwa.test.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/test/pwa.test.js) pass (19/19), **but** [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js) (872 lines of state machine & DOM rendering) has zero automated tests.
- **Affected files:**
  - [frontend/app.js](file:///c:/Users/saiga/kirana-voice-khata/frontend/app.js) (only minimal export hooks if needed, without rewriting)
  - New test file(s) under `frontend/test/`
- **Expected behavior:**
  - Automated `node --test` tests exercise `app.js` DOM rendering, button states, confirmation cards, customer search, ledger view switching, undo modal, and error toast behavior.
- **Proposed fix:**
  - Use a lightweight DOM shim or minimal HTML/element mock with `node --test` (avoiding heavy framework upgrades) to test `init()`, `onSendText()`, `onConfirm()`, `onCancel()`, `openLedger()`, `onUndoConfirm()`, and `handleVoiceOrTextResult()`.
- **Regression tests required:**
  - All existing 19 Node tests + new DOM workflow tests pass via `cd frontend && npm test`.
- **Dependencies or risks:**
  - `frontend/app.js` attaches `DOMContentLoaded` listener at module top level; tests will need `document`/`window` globals initialized before dynamic `import("../app.js")`.

### P3-2. Test Voice/Text Confirmation, Cancellation, Undo, and Customer Disambiguation End-to-End (Mocked Providers)
- **Severity:** Medium
- **Evidence from the audit:**
  - Backend `pytest` covers mocked voice/text confirmation, cancellation, and `POST /api/pending/{id}/customer`, while frontend `app.js` integration for spoken/typed confirmation, disambiguation UI, and voice/text `undo_last` is untested (and currently disconnected per P1-1..P1-4).
- **Affected files:**
  - `tests/test_api.py`, `tests/test_voice.py`, `frontend/test/`
- **Expected behavior:**
  - End-to-end mocked tests verify full round-trips for: (1) voice/text `avunu` confirmation, (2) `vaddu` cancellation + repeated cancel `409`, (3) `undo_last` extraction → confirmation → voided ledger, and (4) `multiple_matches` → candidate selection → confirmation.
- **Proposed fix:**
  - Add backend integration test cases and matching frontend workflow tests once P1 fixes are implemented; also ensure all `tests/test_voice.py` tests monkeypatch `routes.VOICE_LOG_PATH` to `tmp_path` so running `pytest` never mutates `data/voice_requests.jsonl`.
- **Regression tests required:**
  - Full `pytest` + `npm test` run with `git diff data/voice_requests.jsonl` remaining empty.
- **Dependencies or risks:**
  - Blocked on completing P1-1, P1-3, P1-4, and P1-5.

### P3-3. Build the Docker Image Once Docker Desktop Is Running
- **Severity:** Medium (deployment readiness)
- **Evidence from the audit:**
  - Phase 0 audit found [Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile) and [render.yaml](file:///c:/Users/saiga/kirana-voice-khata/render.yaml) present and `docker.exe` `29.7.2` installed, **but** Docker Desktop daemon was not running (`npipe:////./pipe/dockerDesktopLinuxEngine` unavailable), leaving the Docker build **NOT TESTED**.
- **Affected files:**
  - [Dockerfile](file:///c:/Users/saiga/kirana-voice-khata/Dockerfile) (verification target)
- **Expected behavior:**
  - `docker build -t kirana-voice-khata:audit .` succeeds cleanly, compiles `frontend/dist`, installs `requirements.txt` and `ffmpeg`, and serves `/health` and `/` when started locally with a temp volume.
- **Proposed fix:**
  - Start Docker Desktop, execute `docker build`, run container smoke test (`GET /health` and `GET /` returning `200` without auth popup), and verify `ffmpeg -version` inside the image.
- **Regression tests required:**
  - Container smoke test: `GET /health` (`200`), `GET /` (`200 text/html`), `GET /api/customers` (`200`).
- **Dependencies or risks:**
  - Requires Docker Desktop daemon running locally; multi-stage build requires internet access to pull base images (`node:22-bookworm-slim`, `python:3.12-slim`) and npm/pip packages.

### P3-4. Document Live Gemini / Gnani Verification as Pending Until Explicitly Authorized
- **Severity:** Low (QA governance)
- **Evidence from the audit:**
  - Phase 0 confirmed `GEMINI_API_KEY`, `PRISMA_API_KEY`, and `TIMBRE_API_KEY` are configured in `.env`, while all 193 `pytest` tests mock external APIs (`scripts/evaluate_extraction.py`, `scripts/test_llm.py`, `scripts/test_stt.py`, `scripts/test_tts.py`, `scripts/test_voice.py` exist for manual runs).
- **Affected files:**
  - [docs/PHASE_0_FINAL_STATUS.md](file:///c:/Users/saiga/kirana-voice-khata/docs/PHASE_0_FINAL_STATUS.md), [README.md](file:///c:/Users/saiga/kirana-voice-khata/README.md) (if needed)
- **Expected behavior:**
  - Live API verification (Gemini Telugu extraction eval + Gnani Prisma STT + Gnani Timbre TTS round-trip) remains explicitly marked **PENDING AUTHORIZATION** until the user approves spending live API credits.
- **Proposed fix:**
  - Run `scripts/evaluate_extraction.py` and `scripts/test_voice.py` only after explicit user authorization in a later phase, recording latency and accuracy results without exposing keys or real customer data.
- **Regression tests required:**
  - Automated `pytest` must continue mocking external providers (`tests/test_script_import_safety.py`).
- **Dependencies or risks:**
  - Consumes paid provider quota on Gemini and Gnani APIs when executed.
