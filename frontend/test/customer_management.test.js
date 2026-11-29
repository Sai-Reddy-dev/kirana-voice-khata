import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

import {
  adaptLedgerEntry,
  addCustomerCredit,
  addCustomerPayment,
  checkCustomerDuplicate,
  cancelOrder,
  createCustomer,
  createOrder,
  createReminder,
  getCustomer,
  getCustomers,
  getDashboard,
  getFinancialReport,
  getOperationsReport,
  getOrder,
  getOrders,
  getReminders,
  patchPending,
  updateCustomer,
  updateOrder,
  updateReminder,
} from "../api.js";

const originalFetch = globalThis.fetch;
const originalDocument = globalThis.document;
const originalWindow = globalThis.window;
const originalSetTimeout = globalThis.setTimeout;
const originalClearTimeout = globalThis.clearTimeout;
const originalNavigatorDescriptor = Object.getOwnPropertyDescriptor(globalThis, "navigator");

const activeTimers = new Set();

function installTimerTracker() {
  globalThis.setTimeout = (fn, ms, ...args) => {
    const id = originalSetTimeout(() => {
      activeTimers.delete(id);
      fn(...args);
    }, ms);
    activeTimers.add(id);
    return id;
  };
  globalThis.clearTimeout = (id) => {
    activeTimers.delete(id);
    return originalClearTimeout(id);
  };
}

function createMockElement() {
  const listeners = new Map();
  const classes = new Set();
  const childButtons = new Map();
  let htmlValue = "";
  return {
    value: "",
    textContent: "",
    checked: false,
    hidden: false,
    disabled: false,
    scrollTop: 0,
    dataset: {},
    className: "",
    get innerHTML() {
      return htmlValue;
    },
    set innerHTML(val) {
      htmlValue = val;
      childButtons.clear();
    },
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      contains: (name) => classes.has(name),
    },
    addEventListener: (event, fn) => {
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(fn);
    },
    dispatch: async (event, payload = {}) => {
      for (const fn of listeners.get(event) || []) {
        await fn(payload);
      }
    },
    querySelector: (selector) => {
      if (!childButtons.has(selector)) {
        const sub = createMockElement();
        if (selector === "#btn-confirm-similar-customer" && htmlValue.includes("btn-confirm-similar-customer")) {
          childButtons.set(selector, sub);
        } else {
          return null;
        }
      }
      return childButtons.get(selector);
    },
    querySelectorAll: () => [],
  };
}

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json" },
  });
}

afterEach(() => {
  for (const id of activeTimers) {
    originalClearTimeout(id);
  }
  activeTimers.clear();
  globalThis.setTimeout = originalSetTimeout;
  globalThis.clearTimeout = originalClearTimeout;
  globalThis.fetch = originalFetch;
  globalThis.document = originalDocument;
  globalThis.window = originalWindow;
  if (originalNavigatorDescriptor) {
    Object.defineProperty(globalThis, "navigator", originalNavigatorDescriptor);
  }
});

test("customer API helpers handle search, detail, create, update, and duplicate check", async () => {
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    requests.push({ url, method: options.method || "GET", body: options.body || null });
    if (url.startsWith("/api/customers/check-duplicate")) {
      return jsonResponse({ normalized_name: "ramu", exact_match: null, similar_customers: [] });
    }
    if (url === "/api/customers/5" && options.method === "PATCH") {
      return jsonResponse({ customer: { id: 5, name: "Ramu", phone: "9998887776", is_active: false, balance: 50 } });
    }
    if (url === "/api/customers/5") {
      return jsonResponse({ customer: { id: 5, name: "Ramu", phone: "9876543210", notes: "Daily", is_active: true, balance: 50 } });
    }
    if (url.startsWith("/api/customers?")) {
      return jsonResponse({ customers: [{ id: 5, name: "Ramu", balance: 50, is_active: true }] });
    }
    if (options.method === "POST") {
      return jsonResponse({ status: "created", customer: { id: 5, name: "Ramu", balance: 0, is_active: true }, similar_customers: [] }, 201);
    }
    return jsonResponse({ customer: { id: 5, name: "Ramu", phone: "9998887776", is_active: false, balance: 50 } });
  };

  const searched = await getCustomers({ query: "Ramu", includeArchived: true });
  assert.equal(searched[0].id, "5");
  assert.equal(searched[0].isActive, true);

  const detail = await getCustomer("5");
  assert.equal(detail.phone, "9876543210");
  assert.equal(detail.notes, "Daily");

  const created = await createCustomer({ name: "Ramu", phone: "9876543210" });
  assert.equal(created.customer.id, "5");

  const updated = await updateCustomer("5", { phone: "9998887776", isActive: false });
  assert.equal(updated.isActive, false);

  const dup = await checkCustomerDuplicate("Ramu");
  assert.equal(dup.normalized_name, "ramu");
  assert.equal(requests[0].url, "/api/customers?include_archived=true&q=Ramu");
});

test("app.js customer modal flags similar names and allows explicit confirmation", async () => {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  const postBodies = [];
  let postAttempt = 0;

  globalThis.fetch = async (url, options = {}) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url.startsWith("/api/customers") && (!options.method || options.method === "GET")) {
      return jsonResponse({
        customers: [
          { id: 1, name: "Ramesh", phone: "9876543210", notes: "Corner", is_active: true, balance: 200 },
        ],
      });
    }
    if (url === "/api/customers" && options.method === "POST") {
      postAttempt += 1;
      postBodies.push(JSON.parse(options.body));
      if (postAttempt === 1) {
        return jsonResponse(
          {
            detail: {
              status: "similar_customers_found",
              message: "Similar customer names already exist",
              similar_customers: [{ customer_id: 1, customer_name: "Ramesh", phone: "9876543210" }],
            },
          },
          409,
        );
      }
      return jsonResponse(
        {
          status: "created",
          customer: { id: 2, name: "Ramesh anna", phone: "9111111111", is_active: true, balance: 0 },
          similar_customers: [],
        },
        201,
      );
    }
    return jsonResponse({});
  };

  globalThis.document = {
    body: { dataset: {} },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, createMockElement());
      return elements.get(id);
    },
    addEventListener(event, fn) {
      if (!docListeners.has(event)) docListeners.set(event, []);
      docListeners.get(event).push(fn);
    },
  };
  globalThis.window = { addEventListener() {} };
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true, mediaDevices: {} },
    configurable: true,
    writable: true,
  });

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  for (const fn of docListeners.get("DOMContentLoaded") || []) {
    await fn();
  }

  // Search by phone filters rendered customers.
  elements.get("customer-search").value = "98765";
  await elements.get("customer-search").dispatch("input");
  assert.match(elements.get("customer-list").innerHTML, /Ramesh/);
  assert.match(elements.get("customer-list").innerHTML, /9876543210/);

  // Open Add modal, submit similar name -> warning displayed with confirm button.
  await elements.get("btn-add-customer").dispatch("click");
  assert.equal(elements.get("customer-modal").classList.contains("show"), true);
  elements.get("cust-name-input").value = "Ramesh anna";
  elements.get("cust-phone-input").value = "9111111111";
  await elements.get("btn-save-customer").dispatch("click");

  assert.equal(elements.get("cust-similar-box").hidden, false);
  assert.match(elements.get("cust-similar-box").innerHTML, /Ramesh/);
  assert.equal(postBodies[0].confirm_similar, false);

  // Confirming separate customer resends with confirm_similar: true and closes modal.
  const confirmBtn = elements.get("cust-similar-box").querySelector("#btn-confirm-similar-customer");
  await confirmBtn.dispatch("click");
  assert.equal(postBodies[1].confirm_similar, true);
  assert.equal(elements.get("customer-modal").classList.contains("show"), false);
});

test("addCustomerCredit posts amount, description, and transaction_date and adaptLedgerEntry prefers transaction_date", async () => {
  let sentBody = null;
  let sentUrl = null;
  globalThis.fetch = async (url, options = {}) => {
    sentUrl = url;
    sentBody = JSON.parse(options.body);
    return jsonResponse({
      status: "created",
      transaction_id: 14,
      balance: 500,
      transaction: {
        id: 14,
        transaction_type: "credit",
        amount: 500,
        description: "Rice",
        transaction_date: "2026-11-28T06:30:00Z",
        is_voided: 0,
      },
    }, 201);
  };

  const created = await addCustomerCredit("7", {
    amount: "500",
    description: "Rice",
    transactionDate: "2026-11-28",
  });
  assert.equal(sentUrl, "/api/customers/7/credit");
  assert.deepEqual(sentBody, {
    amount: "500",
    description: "Rice",
    transaction_date: "2026-11-28",
  });
  const adapted = adaptLedgerEntry(created.transaction);
  assert.equal(adapted.date, "2026-11-28T06:30:00Z");
  assert.equal(adapted.type, "credit");
  assert.equal(adapted.amount, 500);
});

test("addCustomerPayment posts payment entry and adaptLedgerEntry maps payment", async () => {
  let sentUrl = null;
  let sentBody = null;
  globalThis.fetch = async (url, options = {}) => {
    sentUrl = url;
    sentBody = JSON.parse(options.body);
    return jsonResponse({
      status: "created",
      transaction_id: 15,
      balance: 300,
      transaction: {
        id: 15,
        transaction_type: "payment",
        amount: 200,
        description: "Cash",
        transaction_date: "2026-11-29T06:30:00Z",
        is_voided: 0,
      },
    }, 201);
  };

  const created = await addCustomerPayment("7", {
    amount: "200",
    description: "Cash",
    transactionDate: "2026-11-29",
  });
  assert.equal(sentUrl, "/api/customers/7/payment");
  assert.deepEqual(sentBody, {
    amount: "200",
    description: "Cash",
    transaction_date: "2026-11-29",
  });
  const adapted = adaptLedgerEntry(created.transaction);
  assert.equal(adapted.type, "payment");
  assert.equal(adapted.amount, 200);
});

test("ledger entry modal sends Idempotency-Key and guards duplicate click while in flight", async () => {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  let resolvePost;
  const postCalls = [];

  globalThis.fetch = async (url, options = {}) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url.startsWith("/api/customers?") || url === "/api/customers") {
      return jsonResponse({ customers: [{ id: 1, name: "Ramesh", balance: 0, is_active: true }] });
    }
    if (url === "/api/customers/1") {
      return jsonResponse({ customer: { id: 1, name: "Ramesh", balance: 0, is_active: true } });
    }
    if (url === "/api/customers/1/ledger") {
      return jsonResponse({
        customer_id: 1,
        customer_name: "Ramesh",
        balance: 0,
        transactions: [
          {
            id: 9,
            transaction_type: "credit",
            amount: 100,
            transaction_date: "2026-11-28T06:30:00Z",
            is_voided: 1,
            voided_at: "2026-11-29T06:00:00Z",
            void_reason: "Mistake",
          },
        ],
      });
    }
    if (url === "/api/customers/1/credit" && options.method === "POST") {
      postCalls.push({ headers: options.headers, body: JSON.parse(options.body) });
      await new Promise((resolve) => {
        resolvePost = resolve;
      });
      return jsonResponse({ status: "created", transaction_id: 10, balance: 250, transaction: { id: 10, amount: 250 } }, 201);
    }
    return jsonResponse({});
  };

  globalThis.document = {
    body: { dataset: {} },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, createMockElement());
      return elements.get(id);
    },
    addEventListener(event, fn) {
      if (!docListeners.has(event)) docListeners.set(event, []);
      docListeners.get(event).push(fn);
    },
  };
  globalThis.window = { addEventListener() {} };
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true, mediaDevices: {} },
    configurable: true,
    writable: true,
  });

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  for (const fn of docListeners.get("DOMContentLoaded") || []) {
    await fn();
  }

  // Open ledger view for Ramesh via customer card fallback or direct button dispatch.
  elements.get("customer-list").innerHTML = "";
  const cards = [];
  const origQueryAll = elements.get("customer-list").querySelectorAll;
  elements.get("customer-list").querySelectorAll = () => cards;

  // Open credit modal cleanly when ledgerCustomerId is active via edit/openLedger click path:
  // Trigger customer creation/render isn't needed if we open via renderCustomers mock card:
  const cardMock = createMockElement();
  cardMock.dataset = { customerId: "1", customerName: "Ramesh" };
  cards.push(cardMock);
  // Simulate click directly via re-rendering or simpler: dispatch on customerSearch after seeding card:
  elements.get("customer-search").value = "Ramesh";
  await elements.get("customer-search").dispatch("input");
  await cardMock.dispatch("click");
  await new Promise((resolve) => originalSetTimeout(resolve, 10));

  // Voided audit info appears in ledger list & undo button disabled since 0 active entries.
  assert.match(elements.get("ledger-list").innerHTML, /Mistake/);
  assert.equal(elements.get("btn-ledger-undo").disabled, true);

  await elements.get("btn-add-credit").dispatch("click");
  elements.get("credit-amount-input").value = "250";
  const p1 = elements.get("btn-save-credit").dispatch("click");
  const p2 = elements.get("btn-save-credit").dispatch("click");
  assert.equal(postCalls.length, 1);
  assert.ok(postCalls[0].headers["Idempotency-Key"]);
  resolvePost();
  await Promise.all([p1, p2]);
});

test("patchPending sends PATCH /api/pending/{id} and #btn-correct updates confirmation card before confirm", async () => {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  const patchCalls = [];
  const confirmCalls = [];

  globalThis.fetch = async (url, options = {}) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url.startsWith("/api/customers")) {
      return jsonResponse({
        customers: [
          { id: 1, name: "Ramesh", balance: 0, is_active: true },
          { id: 2, name: "Suresh", balance: 0, is_active: true },
        ],
      });
    }
    if (url === "/api/text" && options.method === "POST") {
      return jsonResponse({
        status: "confirmation_required",
        intent: "add_credit",
        pending_id: 55,
        customer: { customer_id: 1, customer_name: "Ramesh" },
        transaction: { transaction_type: "credit", amount: 500, description: "Rice" },
      });
    }
    if (url === "/api/pending/55" && options.method === "PATCH") {
      patchCalls.push(JSON.parse(options.body));
      return jsonResponse({
        status: "confirmation_required",
        intent: "add_payment",
        pending_id: 55,
        customer: { customer_id: 2, customer_name: "Suresh" },
        transaction: { transaction_type: "payment", amount: 250, description: "Cash" },
      });
    }
    if (url === "/api/confirm/55" && options.method === "POST") {
      confirmCalls.push(url);
      return jsonResponse({ status: "confirmed", transaction_id: 99, balance: -250 });
    }
    return jsonResponse({});
  };

  globalThis.document = {
    body: { dataset: {} },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, createMockElement());
      return elements.get(id);
    },
    addEventListener(event, fn) {
      if (!docListeners.has(event)) docListeners.set(event, []);
      docListeners.get(event).push(fn);
    },
  };
  globalThis.window = { addEventListener() {} };
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true, mediaDevices: {} },
    configurable: true,
    writable: true,
  });

  // Direct adapter verification.
  const direct = await patchPending(55, {
    customerId: 2,
    transactionType: "payment",
    amount: "250",
    description: "Cash",
  });
  assert.equal(direct.state, "transaction_confirmation");
  assert.equal(direct.customerName, "Suresh");
  assert.equal(direct.amount, 250);
  patchCalls.length = 0;

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  for (const fn of docListeners.get("DOMContentLoaded") || []) {
    await fn();
  }

  elements.get("text-input").value = "Ramesh ki 500 appu";
  await elements.get("btn-send-text").dispatch("click");
  assert.equal(elements.get("btn-correct").hidden, false);

  await elements.get("btn-correct").dispatch("click");
  assert.equal(elements.get("confirm-edit-panel").hidden, false);
  assert.equal(elements.get("confirm-edit-amount").value, "500");

  elements.get("confirm-edit-type").value = "payment";
  elements.get("confirm-edit-customer").value = "2";
  elements.get("confirm-edit-amount").value = "250";
  elements.get("confirm-edit-desc").value = "Cash";
  await elements.get("btn-save-correction").dispatch("click");

  assert.equal(patchCalls.length, 1);
  assert.deepEqual(patchCalls[0], {
    customer_id: 2,
    transaction_type: "payment",
    amount: "250",
    description: "Cash",
  });
  assert.equal(elements.get("confirm-edit-panel").hidden, true);
  assert.match(elements.get("confirm-body").innerHTML, /Suresh/);
  assert.match(elements.get("confirm-body").innerHTML, /250/);
  assert.equal(confirmCalls.length, 0);

  await elements.get("btn-confirm").dispatch("click");
  assert.deepEqual(confirmCalls, ["/api/confirm/55"]);
});

test("purchase reminders UI adds item with quantity/unit/date/notes and refreshes list", async () => {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  const createdPayloads = [];
  let remindersStore = [];

  globalThis.fetch = async (url, options = {}) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url.startsWith("/api/customers")) {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/reminders" && options.method === "POST") {
      const payload = JSON.parse(options.body);
      createdPayloads.push(payload);
      const created = { id: 10, status: "pending", ...payload };
      remindersStore = [created];
      return jsonResponse({ reminder: created }, 201);
    }
    if (url === "/api/reminders?status=pending" || url === "/api/reminders") {
      return jsonResponse({ reminders: remindersStore });
    }
    return jsonResponse({});
  };

  globalThis.document = {
    body: { dataset: {} },
    getElementById(id) {
      if (!elements.has(id)) elements.set(id, createMockElement());
      return elements.get(id);
    },
    addEventListener(event, fn) {
      if (!docListeners.has(event)) docListeners.set(event, []);
      docListeners.get(event).push(fn);
    },
  };
  globalThis.window = { addEventListener() {} };
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true, mediaDevices: {} },
    configurable: true,
    writable: true,
  });

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  for (const fn of docListeners.get("DOMContentLoaded") || []) {
    await fn();
  }

  await elements.get("btn-add-reminder").dispatch("click");
  elements.get("rem-item-input").value = "rice";
  elements.get("rem-qty-input").value = "10";
  elements.get("rem-unit-input").value = "bags";
  elements.get("rem-date-input").value = "2026-11-30";
  elements.get("rem-notes-input").value = "Morning stock";
  await elements.get("btn-save-reminder").dispatch("click");

  assert.equal(createdPayloads.length, 1);
  assert.deepEqual(createdPayloads[0], {
    item_name: "rice",
    quantity: "10",
    unit: "bags",
    reminder_date: "2026-11-30",
    notes: "Morning stock",
  });
  assert.equal(elements.get("reminders-count").textContent, "1");
  assert.match(elements.get("reminder-list").innerHTML, /rice/);
  assert.match(elements.get("reminder-list").innerHTML, /10 bags/);
});

test("purchase reminders management filters by status/date and supports edit/complete/cancel", async () => {
  const seenUrls = [];
  const patches = [];
  globalThis.fetch = async (url, options = {}) => {
    seenUrls.push(url);
    if (url.startsWith("/api/reminders/") && options.method === "PATCH") {
      const body = JSON.parse(options.body);
      patches.push({ url, body });
      return jsonResponse({ reminder: { id: 10, item_name: "Oil", ...body } });
    }
    return jsonResponse({
      reminders: [
        { id: 10, item_name: "Oil", quantity: "5", unit: "liters", reminder_date: "2026-12-01", status: "completed", notes: "" },
      ],
    });
  };

  const filtered = await getReminders({ status: "completed", reminderDate: "2026-12-01" });
  assert.equal(filtered.length, 1);
  assert.equal(seenUrls[0], "/api/reminders?status=completed&reminder_date=2026-12-01");

  await getReminders({ status: "all", reminderDate: "" });
  assert.equal(seenUrls[1], "/api/reminders");

  await updateReminder(10, { item_name: "Refined Oil", status: "cancelled" });
  assert.deepEqual(patches[0], {
    url: "/api/reminders/10",
    body: { item_name: "Refined Oil", status: "cancelled" },
  });
});

test("createReminder sends confirm_duplicate when requested and adapts purchase_duplicate_confirmation", async () => {
  const posted = [];
  globalThis.fetch = async (_url, options = {}) => {
    posted.push(JSON.parse(options.body));
    return jsonResponse({ reminder: { id: 12, item_name: "Oil", quantity: "3", unit: "liters" } }, 201);
  };

  await createReminder({
    itemName: "Oil",
    quantity: "3",
    unit: "liters",
    confirmDuplicate: true,
  });
  assert.deepEqual(posted[0], {
    item_name: "Oil",
    quantity: "3",
    unit: "liters",
    confirm_duplicate: true,
  });
});

test("app.js handles 409 duplicate_purchase_item and allows updating existing pending reminder", async () => {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  const patchCalls = [];
  let dupUpdateBtn = null;

  globalThis.fetch = async (url, options = {}) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url.startsWith("/api/customers")) {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/reminders" && options.method === "POST") {
      return jsonResponse(
        {
          detail: {
            status: "duplicate_purchase_item",
            item_name: "Oil",
            message_en: "Already on pending list",
            duplicates: [{ id: 7, item_name: "Oil", quantity: "2", unit: "liters", status: "pending" }],
          },
        },
        409,
      );
    }
    if (url === "/api/reminders?status=pending" || url === "/api/reminders") {
      return jsonResponse({
        reminders: [{ id: 7, item_name: "Oil", quantity: "2", unit: "liters", status: "pending" }],
      });
    }
    if (url === "/api/reminders/7" && options.method === "PATCH") {
      const body = JSON.parse(options.body);
      patchCalls.push(body);
      return jsonResponse({ reminder: { id: 7, status: "pending", ...body } });
    }
    return jsonResponse({});
  };

  globalThis.document = {
    body: { dataset: {} },
    getElementById(id) {
      if (!elements.has(id)) {
        const el = createMockElement();
        if (id === "rem-duplicate-box") {
          const origQuery = el.querySelector;
          el.querySelector = (sel) => {
            if (sel === "#btn-rem-dup-update") {
              if (!dupUpdateBtn) dupUpdateBtn = createMockElement();
              return dupUpdateBtn;
            }
            return origQuery(sel);
          };
        }
        elements.set(id, el);
      }
      return elements.get(id);
    },
    addEventListener(event, fn) {
      if (!docListeners.has(event)) docListeners.set(event, []);
      docListeners.get(event).push(fn);
    },
  };
  globalThis.window = { addEventListener() {} };
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true, mediaDevices: {} },
    configurable: true,
    writable: true,
  });

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  for (const fn of docListeners.get("DOMContentLoaded") || []) {
    await fn();
  }

  await elements.get("btn-add-reminder").dispatch("click");
  elements.get("rem-item-input").value = "Oil";
  elements.get("rem-qty-input").value = "5";
  elements.get("rem-unit-input").value = "liters";
  await elements.get("btn-save-reminder").dispatch("click");

  assert.equal(elements.get("rem-duplicate-box").hidden, false);
  await dupUpdateBtn.dispatch("click");
  assert.equal(patchCalls.length, 1);
  assert.equal(patchCalls[0].quantity, "5");
});

test("createOrder and getOrders support flexible items, required_date, and notes", async () => {
  const requests = [];
  globalThis.fetch = async (url, options = {}) => {
    requests.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (options.method === "POST" && url === "/api/orders") {
      return jsonResponse(
        {
          order: {
            id: 1,
            order_number: "ORD-0001",
            customer_id: 2,
            customer_name: "Lakshmi",
            status: "pending",
            required_date: "2026-11-30",
            notes: "Happy Birthday",
            items: [{ item_name: "chocolate cake", quantity: "2", unit: "kg" }],
          },
        },
        201,
      );
    }
    return jsonResponse({ orders: [{ id: 1, order_number: "ORD-0001", customer_name: "Lakshmi", status: "pending", items: [] }] });
  };

  const created = await createOrder({
    customerId: 2,
    items: [
      { item_name: "chocolate cake", quantity: "2", unit: "kg" },
      { item_name: "candles", quantity: "1", unit: "pack", unit_price: "40" },
    ],
    orderDate: "2026-11-29",
    requiredDate: "2026-11-30",
    notes: "Evening pickup",
    specialInstructions: "Happy Birthday",
  });
  assert.equal(created.order_number, "ORD-0001");
  assert.deepEqual(requests[0].body, {
    customer_id: 2,
    items: [
      { item_name: "chocolate cake", quantity: "2", unit: "kg" },
      { item_name: "candles", quantity: "1", unit: "pack", unit_price: "40" },
    ],
    confirm: true,
    order_date: "2026-11-29",
    required_date: "2026-11-30",
    notes: "Evening pickup",
    special_instructions: "Happy Birthday",
  });

  const orders = await getOrders({ customerId: 2, requiredDate: "2026-11-30" });
  assert.equal(orders.length, 1);
  assert.equal(requests[1].url, "/api/orders?customer_id=2&required_date=2026-11-30");
});

test("getOrders scope/search, getOrder, updateOrder, and cancelOrder call expected endpoints", async () => {
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, method: options.method || "GET", body: options.body ? JSON.parse(options.body) : null });
    if (url === "/api/orders/12" && !options.method) {
      return jsonResponse({ order: { id: 12, order_number: "ORD-0012", customer_name: "Lakshmi", items: [] } });
    }
    if (url === "/api/orders/12" && options.method === "PATCH") {
      return jsonResponse({ order: { id: 12, status: "ready", items: [] } });
    }
    if (url === "/api/orders/12/cancel" && options.method === "POST") {
      return jsonResponse({ order: { id: 12, status: "cancelled", items: [] } });
    }
    return jsonResponse({ orders: [] });
  };

  await getOrders({ scope: "upcoming", status: "pending", q: "Lakshmi" });
  assert.equal(calls[0].url, "/api/orders?status=pending&scope=upcoming&q=Lakshmi");

  const detail = await getOrder(12);
  assert.equal(detail.order_number, "ORD-0012");

  const updated = await updateOrder(12, { status: "ready" });
  assert.equal(updated.status, "ready");

  const cancelled = await cancelOrder(12);
  assert.equal(cancelled.status, "cancelled");
});

test("createOrder supports unregistered walk-in customer without customer_id", async () => {
  const sentBodies = [];
  globalThis.fetch = async (_url, options = {}) => {
    sentBodies.push(JSON.parse(options.body));
    return jsonResponse({ order: { id: 15, customer_id: null, customer_name: "Priya", items: [] } }, 201);
  };

  await createOrder({
    customerId: null,
    customerName: "Priya",
    customerPhone: "9876543210",
    items: [{ item_name: "Plum cake", quantity: "1", unit: "kg" }],
  });
  assert.deepEqual(sentBodies[0], {
    items: [{ item_name: "Plum cake", quantity: "1", unit: "kg" }],
    confirm: true,
    customer_name: "Priya",
    customer_phone: "9876543210",
  });
});

test("getDashboard fetches /api/dashboard with today, outstanding, purchases, and orders", async () => {
  let calledUrl = null;
  globalThis.fetch = async (url) => {
    calledUrl = url;
    return jsonResponse({
      today: { total_credits: 500, total_payments: 200, transaction_count: 2, recent_transactions: [] },
      outstanding: { total_outstanding: 300, customer_count: 1, top_customers: [] },
      purchase_items: { pending_count: 3, items: [] },
      orders: { due_today_count: 1, due_today: [], upcoming_count: 2, upcoming: [] },
    });
  };
  const dash = await getDashboard();
  assert.equal(calledUrl, "/api/dashboard");
  assert.equal(dash.outstanding.total_outstanding, 300);
  assert.equal(dash.purchase_items.pending_count, 3);
  assert.equal(dash.orders.due_today_count, 1);
  assert.equal(dash.orders.upcoming_count, 2);
});


test("getDashboard sends preset and custom date range query params", async () => {
  const seenUrls = [];
  globalThis.fetch = async (url) => {
    seenUrls.push(String(url));
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => ({
        today: { total_credits: 0, total_payments: 0, transaction_count: 0, recent_transactions: [] },
        period: { preset: "last_7_days", start_date: "2026-11-23", end_date: "2026-11-29", total_credits: 350, total_payments: 40, transaction_count: 3, recent_transactions: [] },
        outstanding: { total_outstanding: 0, customer_count: 0, top_customers: [] },
        purchase_items: { pending_count: 0, items: [] },
        orders: { due_today_count: 0, due_today: [], upcoming_count: 0, upcoming: [] },
      }),
    };
  };

  await getDashboard({ preset: "last_7_days" });
  await getDashboard({ preset: "custom", startDate: "2026-11-01", endDate: "2026-11-15" });

  assert.equal(seenUrls[0], "/api/dashboard?preset=last_7_days");
  assert.equal(
    seenUrls[1],
    "/api/dashboard?preset=custom&start_date=2026-11-01&end_date=2026-11-15",
  );
});


test("getFinancialReport queries /api/reports/financial with filters", async () => {
  const seenUrls = [];
  globalThis.fetch = async (url) => {
    seenUrls.push(String(url));
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => ({
        period: { preset: "custom", start_date: "2026-11-01", end_date: "2026-11-15" },
        summary: {
          total_credits: 500,
          credit_count: 1,
          total_payments: 200,
          payment_count: 1,
          net_credit: 300,
          transaction_count: 2,
          total_outstanding: 300,
          outstanding_customer_count: 1,
        },
        credit_transactions: [],
        payment_transactions: [],
        customer_balances: [],
        ledger_activity: [],
      }),
    };
  };

  await getFinancialReport({
    preset: "custom",
    startDate: "2026-11-01",
    endDate: "2026-11-15",
    transactionType: "credit",
    customerId: 7,
  });

  assert.equal(
    seenUrls[0],
    "/api/reports/financial?preset=custom&start_date=2026-11-01&end_date=2026-11-15&customer_id=7&transaction_type=credit",
  );
});


test("getOperationsReport queries /api/reports/operations with date filters", async () => {
  const seenUrls = [];
  globalThis.fetch = async (url) => {
    seenUrls.push(String(url));
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => ({
        period: { preset: "this_month", start_date: "2026-11-01", end_date: "2026-11-29" },
        purchases: { pending_count: 0, pending: [], completed_count: 0, completed: [] },
        orders: {
          due_today_count: 0,
          due_today: [],
          due_tomorrow_count: 0,
          due_tomorrow: [],
          overdue_count: 0,
          overdue: [],
          completed_count: 0,
          completed: [],
        },
      }),
    };
  };

  await getOperationsReport({ preset: "this_month" });
  assert.equal(seenUrls[0], "/api/reports/operations?preset=this_month");
});
