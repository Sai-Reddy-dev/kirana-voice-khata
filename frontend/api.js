// api.js — Centralized API adapter for Kirana Voice Khata.
//
// All backend communication goes through this module so response-field
// mappings are isolated and easy to adjust when the real backend response
// shapes are verified against docs/api_notes.md.
//
// Each adapter function documents the expected fields. If a field is
// uncertain, it is mapped defensively with a clear fallback rather than
// silently guessed.

// Configurable API base URL.
// - Local dev: same-origin FastAPI server ("/").
// - Production: same-origin deployment ("/").
// Override at runtime via window.KVK_API_BASE if needed.
const BASE = (typeof window !== "undefined" && window.KVK_API_BASE) || "";

function url(path) {
  // Normalize: BASE + path (path should start with "/").
  return `${BASE}${path}`;
}

// ---- Low-level fetch wrapper ---------------------------------------------

async function apiFetch(path, options = {}) {
  const opts = {
    headers: {},
    ...options,
  };
  // Don't set Content-Type for FormData — browser sets the boundary.
  if (!(opts.body instanceof FormData) && !opts.headers["Content-Type"]) {
    opts.headers["Content-Type"] = "application/json";
  }
  let res;
  try {
    res = await fetch(url(path), opts);
  } catch (err) {
    // Network error / server unreachable.
    const e = new Error("NETWORK_ERROR");
    e.cause = err;
    throw e;
  }
  if (!res.ok) {
    let responseData = null;
    let detail = "";
    try {
      responseData = await res.json();
      detail = formatBackendError(responseData);
    } catch {
      responseData = null;
    }
    const e = new Error(`HTTP_${res.status}`);
    e.status = res.status;
    e.detail = detail;
    e.debugDetail = detail;
    e.responseData = responseData;
    throw e;
  }
  // Some endpoints may return empty bodies (204).
  if (res.status === 204) return null;
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    return res.json();
  }
  // Non-JSON (e.g., raw audio blob).
  return res.blob();
}

// ---- Summary -------------------------------------------------------------
// GET /api/summary/today returns total_credits, total_payments, transaction_count.

export async function getTodaySummary() {
  const data = await apiFetch("/api/summary/today");
  return adaptSummary(data);
}

export async function getDashboard({ preset, startDate, endDate } = {}) {
  const params = new URLSearchParams();
  if (preset) params.set("preset", preset);
  if (startDate) params.set("start_date", startDate);
  if (endDate) params.set("end_date", endDate);
  const qs = params.toString();
  return apiFetch(qs ? `/api/dashboard?${qs}` : "/api/dashboard");
}

export async function getFinancialReport({
  preset,
  startDate,
  endDate,
  customerId,
  transactionType,
} = {}) {
  const params = new URLSearchParams();
  if (preset) params.set("preset", preset);
  if (startDate) params.set("start_date", startDate);
  if (endDate) params.set("end_date", endDate);
  if (customerId !== undefined && customerId !== null && customerId !== "") {
    params.set("customer_id", String(customerId));
  }
  if (transactionType && transactionType !== "all") {
    params.set("transaction_type", transactionType);
  }
  const qs = params.toString();
  return apiFetch(qs ? `/api/reports/financial?${qs}` : "/api/reports/financial");
}

export async function getOperationsReport({ preset, startDate, endDate } = {}) {
  const params = new URLSearchParams();
  if (preset) params.set("preset", preset);
  if (startDate) params.set("start_date", startDate);
  if (endDate) params.set("end_date", endDate);
  const qs = params.toString();
  return apiFetch(qs ? `/api/reports/operations?${qs}` : "/api/reports/operations");
}

export function adaptSummary(data) {
  if (!data) return { creditToday: null, paymentsToday: null, transactionCount: null };
  return {
    creditToday: pickOptionalNum(data.total_credits),
    paymentsToday: pickOptionalNum(data.total_payments),
    transactionCount: pickOptionalNum(data.transaction_count),
  };
}

// ---- Customers -----------------------------------------------------------
// GET /api/customers
// Customer-list rows contain id, name, created_at; balance is unavailable.

export async function getCustomers({ query = "", includeArchived = false } = {}) {
  const params = new URLSearchParams();
  if (includeArchived) params.set("include_archived", "true");
  const trimmed = String(query || "").trim();
  if (trimmed) params.set("q", trimmed);
  const qs = params.toString();
  const data = await apiFetch(qs ? `/api/customers?${qs}` : "/api/customers");
  return adaptCustomers(data);
}

export function adaptCustomer(c) {
  if (!c) return null;
  return {
    id: pickStr(c, ["id", "customer_id"]),
    name: pickStr(c, ["name", "customer_name"]),
    balance: pickOptionalNum(c.balance),
    phone: pickStr(c, ["phone", "mobile", "phone_number"]),
    notes: pickStr(c, ["notes"], ""),
    isActive: c.is_active !== false && c.is_active !== 0,
    archivedAt: c.archived_at || null,
    createdAt: c.created_at || null,
    updatedAt: c.updated_at || null,
  };
}

export function adaptCustomers(data) {
  const list = Array.isArray(data) ? data : (data && data.customers) || [];
  return list.map(adaptCustomer);
}

export async function getCustomer(customerId) {
  const data = await apiFetch(`/api/customers/${encodeURIComponent(customerId)}`);
  return adaptCustomer(data && data.customer ? data.customer : data);
}

export async function createCustomer({ name, phone = null, notes = null, confirmSimilar = false }) {
  const payload = {
    name: String(name || "").trim(),
    phone: phone && String(phone).trim() ? String(phone).trim() : null,
    notes: notes && String(notes).trim() ? String(notes).trim() : null,
    confirm_similar: Boolean(confirmSimilar),
  };
  const data = await apiFetch("/api/customers", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return {
    customer: adaptCustomer(data && data.customer),
    similarCustomers: (data && data.similar_customers) || [],
  };
}

export async function updateCustomer(customerId, { name, phone, notes, isActive, confirmSimilar = false }) {
  const payload = { confirm_similar: Boolean(confirmSimilar) };
  if (name !== undefined) payload.name = String(name || "").trim();
  if (phone !== undefined) payload.phone = phone && String(phone).trim() ? String(phone).trim() : null;
  if (notes !== undefined) payload.notes = notes && String(notes).trim() ? String(notes).trim() : null;
  if (isActive !== undefined) payload.is_active = Boolean(isActive);
  const data = await apiFetch(`/api/customers/${encodeURIComponent(customerId)}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
  return adaptCustomer(data && data.customer ? data.customer : data);
}

export async function checkCustomerDuplicate(name, excludeId = null) {
  const params = new URLSearchParams({ name: String(name || "").trim() });
  if (excludeId) params.set("exclude_id", String(excludeId));
  return apiFetch(`/api/customers/check-duplicate?${params.toString()}`);
}

async function postCustomerLedgerEntry(
  customerId,
  entryType,
  { amount, description = null, transactionDate = null, idempotencyKey = null },
) {
  const payload = {
    amount: String(amount || "").trim(),
    description: description && String(description).trim() ? String(description).trim() : null,
    transaction_date: transactionDate && String(transactionDate).trim() ? String(transactionDate).trim() : null,
  };
  const headers = {};
  if (idempotencyKey && String(idempotencyKey).trim()) {
    headers["Idempotency-Key"] = String(idempotencyKey).trim();
  }
  return apiFetch(`/api/customers/${encodeURIComponent(customerId)}/${entryType}`, {
    method: "POST",
    headers,
    body: JSON.stringify(payload),
  });
}

export async function addCustomerCredit(customerId, entry) {
  return postCustomerLedgerEntry(customerId, "credit", entry);
}

export async function addCustomerPayment(customerId, entry) {
  return postCustomerLedgerEntry(customerId, "payment", entry);
}

export function sortCustomersByBalance(customers) {
  if (!customers.every((customer) => Number.isFinite(customer.balance))) {
    return [...customers];
  }
  return [...customers].sort((a, b) => b.balance - a.balance);
}

// ---- Ledger --------------------------------------------------------------
// GET /api/customers/{customer_id}/ledger
// Expected fields (VERIFY):
//   customer name + balance at top level
//   entries: array of:
//     id, type ("credit" | "payment"), amount, description/items, date/timestamp

export async function getLedger(customerId) {
  const data = await apiFetch(`/api/customers/${encodeURIComponent(customerId)}/ledger`);
  return adaptLedger(data);
}

export function adaptLedger(data) {
  if (!data) return { customerName: "", balance: null, entries: [] };
  const entries = Array.isArray(data.entries)
    ? data.entries
    : Array.isArray(data.transactions)
      ? data.transactions
      : Array.isArray(data)
        ? data
        : [];
  return {
    customerName: pickStr(data, ["customer_name", "name", "customerName"]),
    balance: pickOptionalNum(data.balance),
    entries: entries.map(adaptLedgerEntry),
  };
}

export function adaptLedgerEntry(e) {
  const rawType = pickStr(e, ["type", "transaction_type", "entry_type"], "").toLowerCase();
  // Normalize: "credit" / "payment" / "debit" / "paid".
  let type = "credit";
  if (rawType === "payment" || rawType === "paid" || rawType === "debit" || rawType === "receipt") {
    type = "payment";
  }
  const items = e.items || e.description || e.details || e.note || e.notes;
  return {
    id: pickStr(e, ["id", "entry_id", "transaction_id"]),
    type,
    amount: pickNum(e, ["amount", "value", "total"]),
    description: Array.isArray(items) ? items.join(", ") : (items || ""),
    date: pickStr(e, ["transaction_date", "date", "timestamp", "created_at", "datetime", "time"]),
    isVoided: e.is_voided === true || e.is_voided === 1,
    voidedAt: pickStr(e, ["voided_at"], ""),
    voidReason: pickStr(e, ["void_reason"], ""),
  };
}

export function ledgerEntryClass(entry) {
  const typeClass = entry.type === "credit" ? "entry-credit" : "entry-payment";
  return `ledger-entry ${typeClass}${entry.isVoided ? " entry-voided" : ""}`;
}

// ---- Purchase Reminders --------------------------------------------------

export async function getReminders(filter = "pending") {
  const opts =
    typeof filter === "string"
      ? { status: filter, reminderDate: "" }
      : (filter || {});
  const params = new URLSearchParams();
  if (opts.status && opts.status !== "all") {
    params.set("status", String(opts.status));
  }
  if (opts.reminderDate && String(opts.reminderDate).trim()) {
    params.set("reminder_date", String(opts.reminderDate).trim());
  }
  const qs = params.toString();
  const data = await apiFetch(`/api/reminders${qs ? `?${qs}` : ""}`);
  return Array.isArray(data?.reminders) ? data.reminders : [];
}

export async function createReminder({
  itemName,
  quantity,
  unit,
  reminderDate,
  notes,
  confirmDuplicate = false,
} = {}) {
  const trimmedName = String(itemName || "").trim();
  if (!trimmedName) {
    throw new Error("ITEM_NAME_REQUIRED");
  }
  const body = { item_name: trimmedName };
  if (quantity !== undefined && quantity !== null && String(quantity).trim() !== "") {
    body.quantity = String(quantity).trim();
  }
  if (unit !== undefined && unit !== null && String(unit).trim() !== "") {
    body.unit = String(unit).trim();
  }
  if (reminderDate !== undefined && reminderDate !== null && String(reminderDate).trim() !== "") {
    body.reminder_date = String(reminderDate).trim();
  }
  if (notes !== undefined && notes !== null && String(notes).trim() !== "") {
    body.notes = String(notes).trim();
  }
  if (confirmDuplicate) {
    body.confirm_duplicate = true;
  }
  const data = await apiFetch("/api/reminders", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data?.reminder || null;
}

export async function updateReminder(reminderId, patch = {}) {
  const numericId = Number(reminderId);
  if (!Number.isInteger(numericId) || numericId <= 0) {
    throw new Error("INVALID_REMINDER_ID");
  }
  const data = await apiFetch(`/api/reminders/${encodeURIComponent(numericId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
  return data?.reminder || null;
}

// ---- Customer Orders -----------------------------------------------------

export async function getOrders({
  customerId,
  status,
  requiredDate,
  scope,
  q,
} = {}) {
  const params = new URLSearchParams();
  if (customerId !== undefined && customerId !== null && String(customerId).trim() !== "") {
    params.set("customer_id", String(customerId));
  }
  if (status && status !== "all") {
    params.set("status", String(status));
  }
  if (requiredDate && String(requiredDate).trim()) {
    params.set("required_date", String(requiredDate).trim());
  }
  if (scope && scope !== "all") {
    params.set("scope", String(scope));
  }
  if (q && String(q).trim()) {
    params.set("q", String(q).trim());
  }
  const qs = params.toString();
  const data = await apiFetch(`/api/orders${qs ? `?${qs}` : ""}`);
  return Array.isArray(data?.orders) ? data.orders : [];
}

export async function getOrder(orderId) {
  const numericId = Number(orderId);
  if (!Number.isInteger(numericId) || numericId <= 0) {
    throw new Error("INVALID_ORDER_ID");
  }
  const data = await apiFetch(`/api/orders/${encodeURIComponent(numericId)}`);
  return data?.order || null;
}

export async function updateOrder(orderId, patch = {}) {
  const numericId = Number(orderId);
  if (!Number.isInteger(numericId) || numericId <= 0) {
    throw new Error("INVALID_ORDER_ID");
  }
  const data = await apiFetch(`/api/orders/${encodeURIComponent(numericId)}`, {
    method: "PATCH",
    body: JSON.stringify(patch),
  });
  return data?.order || null;
}

export async function cancelOrder(orderId) {
  const numericId = Number(orderId);
  if (!Number.isInteger(numericId) || numericId <= 0) {
    throw new Error("INVALID_ORDER_ID");
  }
  const data = await apiFetch(`/api/orders/${encodeURIComponent(numericId)}/cancel`, {
    method: "POST",
  });
  return data?.order || null;
}

export async function deleteOrder(orderId) {
  const numericId = Number(orderId);
  if (!Number.isInteger(numericId) || numericId <= 0) {
    throw new Error("INVALID_ORDER_ID");
  }
  return apiFetch(`/api/orders/${encodeURIComponent(numericId)}`, {
    method: "DELETE",
  });
}

export async function createOrder({
  customerId,
  customerName,
  customerPhone,
  items,
  orderDate,
  requiredDate,
  notes,
  specialInstructions,
  confirm = true,
} = {}) {
  const hasCustomerId =
    customerId !== undefined && customerId !== null && String(customerId).trim() !== "";
  const numericCustomerId = hasCustomerId ? Number(customerId) : null;
  if (hasCustomerId && (!Number.isInteger(numericCustomerId) || numericCustomerId <= 0)) {
    throw new Error("CUSTOMER_REQUIRED");
  }
  const trimmedGuestName = String(customerName || "").trim();
  if (!hasCustomerId && !trimmedGuestName) {
    throw new Error("CUSTOMER_REQUIRED");
  }
  if (!Array.isArray(items) || items.length === 0) {
    throw new Error("ORDER_ITEMS_REQUIRED");
  }
  const normalizedItems = items.map((item) => {
    const out = {
      item_name: String(item.item_name || item.itemName || "").trim(),
      quantity: String(item.quantity ?? "").trim(),
    };
    if (item.unit && String(item.unit).trim()) {
      out.unit = String(item.unit).trim();
    }
    const unitPrice = item.unit_price ?? item.unitPrice;
    if (unitPrice !== undefined && unitPrice !== null && String(unitPrice).trim() !== "") {
      out.unit_price = String(unitPrice).trim();
    }
    return out;
  });
  const body = {
    items: normalizedItems,
    confirm: Boolean(confirm),
  };
  if (hasCustomerId) {
    body.customer_id = numericCustomerId;
  } else {
    body.customer_name = trimmedGuestName;
    if (customerPhone && String(customerPhone).trim()) {
      body.customer_phone = String(customerPhone).trim();
    }
  }
  if (orderDate && String(orderDate).trim()) {
    body.order_date = String(orderDate).trim();
  }
  if (requiredDate && String(requiredDate).trim()) {
    body.required_date = String(requiredDate).trim();
  }
  if (notes && String(notes).trim()) {
    body.notes = String(notes).trim();
  }
  if (specialInstructions && String(specialInstructions).trim()) {
    body.special_instructions = String(specialInstructions).trim();
  }
  const data = await apiFetch("/api/orders", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return data?.order || null;
}

// ---- Voice ---------------------------------------------------------------
// POST /api/voice returns a response envelope; transaction data is in result.
export async function postVoice(audioBlob, { pendingId, language, activeSection } = {}) {
  const formData = new FormData();
  const contentType = audioBlob.type || "application/octet-stream";
  const filename = audioBlob.name || `voice.${audioFileExtension(contentType)}`;
  formData.append("audio_file", audioBlob, filename);
  const normalizedPendingId = normalizePendingId(pendingId);
  if (normalizedPendingId !== null) {
    formData.append("pending_id", String(normalizedPendingId));
  }
  if (language) formData.append("language", language);
  if (activeSection) formData.append("active_section", String(activeSection));
  try {
    const data = await apiFetch("/api/voice", {
      method: "POST",
      body: formData,
    });
    return adaptBackendVoiceResponse(data);
  } catch (error) {
    if (error.responseData) {
      error.normalizedResponse = adaptBackendVoiceResponse(error.responseData);
    }
    throw error;
  }
}

// ---- Text ----------------------------------------------------------------
// POST /api/text
// Sends: { text: string, pending_id?: number }
// Returns: same shape as /api/voice.

export async function postText(text, { pendingId, activeSection } = {}) {
  const payload = { text };
  const normalizedPendingId = normalizePendingId(pendingId);
  if (normalizedPendingId !== null) {
    payload.pending_id = normalizedPendingId;
  }
  if (activeSection) {
    payload.active_section = String(activeSection);
  }
  const data = await apiFetch("/api/text", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return adaptBackendVoiceResponse(data);
}

function normalizePendingId(pendingId) {
  if (pendingId === undefined || pendingId === null) return null;
  const trimmed = String(pendingId).trim();
  if (!trimmed || !/^\d+$/.test(trimmed)) return null;
  const numeric = Number(trimmed);
  return Number.isSafeInteger(numeric) && numeric > 0 ? numeric : null;
}

// Adapt either the voice envelope or the direct pipeline response from /api/text.
export function adaptBackendVoiceResponse(data) {
  if (!data) {
    return { state: "error", message: "Empty response from server." };
  }
  const result = data.result && typeof data.result === "object" ? data.result : data;
  const transaction = result.transaction && typeof result.transaction === "object"
    ? result.transaction
    : {};
  const customer = result.customer && typeof result.customer === "object"
    ? result.customer
    : {};
  const matches = Array.isArray(result.matches) ? result.matches : [];
  const rawState = pickStr(result, ["interaction_state", "state", "status"], "");
  const normalizedRawState = rawState.toLowerCase().replace(/[-\s]/g, "_");
  const state =
    normalizedRawState === "clarification_required"
      ? (matches.length > 0 ? "customer_disambiguation" : "clarification")
      : normalizeState(rawState);
  const rawType = pickStr(
    transaction,
    ["transaction_type", "type", "entry_type"],
    pickStr(result, ["transaction_type", "type", "entry_type"], ""),
  ).toLowerCase();
  const rawItems = transaction.items || result.items || [];
  const items = Array.isArray(rawItems)
    ? rawItems.map((item) => {
      if (typeof item === "string") return item;
      if (!item || typeof item !== "object" || !item.name) return "";
      const quantity = item.quantity == null ? "" : ` ${item.quantity}`;
      const unit = item.unit ? ` ${item.unit}` : "";
      return `${item.name}${quantity}${unit}`;
    }).filter(Boolean).join(", ")
    : String(rawItems || "");
  const audio = data.audio;
  let replyAudio = null;
  if (audio && typeof audio === "object" && audio.data) {
    replyAudio = {
      kind: "base64",
      value: audio.data,
      contentType: audio.content_type || "application/octet-stream",
    };
  } else if (typeof audio === "string" && audio) {
    replyAudio = { kind: "base64", value: audio, contentType: "application/octet-stream" };
  } else if (audio && typeof audio === "object" && audio.url) {
    replyAudio = { kind: "url", value: audio.url };
  }

  return {
    state,
    status: pickStr(result, ["status"], ""),
    pendingId: pickStr(result, ["pending_id", "pendingId"], null),
    transactionId: pickStr(result, ["transaction_id"], null),
    intent: pickStr(result, ["intent"], ""),
    missingField: pickStr(result, ["missing_field"], ""),
    matches,
    duplicates: Array.isArray(result.duplicates) ? result.duplicates : [],
    proposedItems: Array.isArray(result.proposed_items) ? result.proposed_items : [],
    customerName: pickStr(
      customer,
      ["customer_name", "name"],
      pickStr(result, ["customer_name", "name"], pickStr(transaction, ["customer_name"], "")),
    ),
    txType: rawType === "payment" || rawType === "paid" || rawType === "debit"
      ? "payment"
      : rawType === "credit" ? "credit" : "",
    amount: pickNum(transaction, ["amount", "value", "total"], pickNum(result, ["amount"], 0)),
    items,
    description: pickStr(transaction, ["description"], pickStr(result, ["description"], "")),
    transcript: pickStr(data, ["transcript"], pickStr(result, ["transcript", "text"], "")),
    message: pickStr(
      result,
      ["message", "question", "question_en", "msg"],
      pickStr(data, ["spoken_reply"], ""),
    ),
    replyAudio,
    raw: data,
  };
}

function normalizeState(s) {
  const v = String(s || "").toLowerCase().replace(/[-\s]/g, "_");
  if (v === "purchase_duplicate_confirmation") {
    return "purchase_duplicate_confirmation";
  }
  if (v === "customer_creation_confirmation" || v === "create_customer" || v === "new_customer") {
    return "customer_creation_confirmation";
  }
  if (v === "confirmation_required" || v === "transaction_confirmation" || v === "confirmation" || v === "confirm") {
    return "transaction_confirmation";
  }
  if (["confirmed", "cancelled", "voided", "success", "ok", "done", "completed", "balance", "daily_summary", "purchase_items_added", "purchase_item_updated", "order_created", "order_updated", "orders_list"].includes(v)) {
    return "success";
  }
  return "error";
}

// ---- Confirm / Cancel / Undo ---------------------------------------------

// POST /api/confirm/{pending_id}
export async function postConfirm(pendingId) {
  const data = await apiFetch(`/api/confirm/${encodeURIComponent(pendingId)}`, {
    method: "POST",
  });
  return adaptActionResult(data);
}

// POST /api/cancel/{pending_id}
export async function postCancel(pendingId) {
  const data = await apiFetch(`/api/cancel/${encodeURIComponent(pendingId)}`, {
    method: "POST",
  });
  return adaptActionResult(data);
}

// POST /api/pending/{pending_id}/customer
export async function postSelectPendingCustomer(pendingId, customerId) {
  const normalizedPendingId = normalizePendingId(pendingId);
  if (normalizedPendingId === null) {
    throw new Error("PENDING_ID_REQUIRED");
  }
  const numericCustomerId = Number(customerId);
  if (!Number.isInteger(numericCustomerId) || numericCustomerId <= 0) {
    throw new Error("CUSTOMER_REQUIRED");
  }
  const data = await apiFetch(
    `/api/pending/${encodeURIComponent(normalizedPendingId)}/customer`,
    {
      method: "POST",
      body: JSON.stringify({ customer_id: numericCustomerId }),
    },
  );
  return adaptActionResult(data);
}

// PATCH /api/pending/{pending_id}
export async function patchPending(
  pendingId,
  { customerId, transactionType, amount, description } = {},
) {
  const normalizedPendingId = normalizePendingId(pendingId);
  if (normalizedPendingId === null) {
    throw new Error("PENDING_ID_REQUIRED");
  }
  const body = {};
  if (customerId !== undefined && customerId !== null) {
    const numericCustomerId = Number(customerId);
    if (!Number.isInteger(numericCustomerId) || numericCustomerId <= 0) {
      throw new Error("CUSTOMER_REQUIRED");
    }
    body.customer_id = numericCustomerId;
  }
  if (transactionType !== undefined && transactionType !== null) {
    body.transaction_type = String(transactionType);
  }
  if (amount !== undefined && amount !== null) {
    body.amount = typeof amount === "number" ? String(amount) : String(amount).trim();
  }
  if (description !== undefined) {
    body.description =
      description === null ? null : String(description).trim() || null;
  }
  const data = await apiFetch(
    `/api/pending/${encodeURIComponent(normalizedPendingId)}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  );
  return adaptActionResult(data);
}

// POST /api/undo
export async function postUndo(customerId, { expectedTransactionId = null, reason = null } = {}) {
  if (!Number.isInteger(Number(customerId)) || Number(customerId) <= 0) {
    throw new Error("CUSTOMER_REQUIRED");
  }
  const body = { customer_id: Number(customerId) };
  if (Number.isInteger(Number(expectedTransactionId)) && Number(expectedTransactionId) > 0) {
    body.expected_transaction_id = Number(expectedTransactionId);
  }
  if (reason && String(reason).trim()) {
    body.reason = String(reason).trim();
  }
  const data = await apiFetch("/api/undo", {
    method: "POST",
    body: JSON.stringify(body),
  });
  return adaptActionResult(data);
}

export function adaptActionResult(data) {
  return adaptBackendVoiceResponse(data);
}

export function isUndoSuccessful(result) {
  return result?.status === "voided"
    && result.transactionId !== null
    && result.transactionId !== ""
    && Number.isInteger(Number(result.transactionId))
    && Number(result.transactionId) > 0;
}

// ---- Health check (for status indicator) ---------------------------------
// We piggyback on /api/summary/today; if it fails, we show offline.
export async function checkServer() {
  try {
    await getTodaySummary();
    return true;
  } catch {
    return false;
  }
}

// ---- Helpers --------------------------------------------------------------

function pickNum(obj, keys, fallback = 0) {
  for (const k of keys) {
    if (obj && obj[k] !== undefined && obj[k] !== null && obj[k] !== "") {
      const n = Number(obj[k]);
      if (!Number.isNaN(n)) return n;
    }
  }
  return fallback;
}

function pickOptionalNum(value) {
  if (value === undefined || value === null || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function pickStr(obj, keys, fallback = "") {
  for (const k of keys) {
    if (obj && obj[k] !== undefined && obj[k] !== null && obj[k] !== "") {
      return String(obj[k]);
    }
  }
  return fallback;
}

export function formatBackendError(data) {
  const detail = data?.detail;
  const source = detail ?? data?.result ?? data;
  const messages = Array.isArray(source)
    ? source.map(errorItemMessage).filter(Boolean)
    : [errorItemMessage(source)].filter(Boolean);
  return messages.join("; ").slice(0, 240);
}

function errorItemMessage(item) {
  if (typeof item === "string") return item.trim();
  if (!item || typeof item !== "object") return "";
  return pickStr(item, ["message", "msg", "question", "status", "error"], "");
}

function audioFileExtension(contentType) {
  const mime = contentType.split(";")[0].toLowerCase();
  return {
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "mp4",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mpeg": "mp3",
  }[mime] || "audio";
}

// Export the BASE for service-worker or other modules if needed.
export { BASE };
