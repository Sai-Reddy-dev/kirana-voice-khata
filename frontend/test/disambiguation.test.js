import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const originalFetch = globalThis.fetch;
const originalDocument = globalThis.document;
const originalWindow = globalThis.window;
const originalMediaRecorder = globalThis.MediaRecorder;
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
  let html = "";
  let candidateButtons = [];

  const el = {
    value: "",
    textContent: "",
    disabled: false,
    scrollTop: 0,
    dataset: {},
    className: "",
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
    querySelector: () => createMockElement(),
    querySelectorAll: (selector) => {
      if (selector === ".candidate-btn") return candidateButtons;
      return [];
    },
  };

  Object.defineProperty(el, "innerHTML", {
    get() {
      return html;
    },
    set(val) {
      html = String(val);
      candidateButtons = [];
      const buttonRegex = /<button[\s\S]*?class="candidate-btn"[\s\S]*?data-customer-id="([^"]*)"[\s\S]*?data-customer-name="([^"]*)"[\s\S]*?<\/button>/g;
      for (const match of html.matchAll(buttonRegex)) {
        const btn = createMockElement();
        btn.dataset.customerId = match[1];
        btn.dataset.customerName = match[2];
        candidateButtons.push(btn);
      }
    },
  });

  return el;
}

async function setupDisambiguationHarness(fetchImpl) {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  globalThis.fetch = fetchImpl;
  globalThis.MediaRecorder = undefined;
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
  globalThis.window = {
    addEventListener() {},
    MediaRecorder: undefined,
  };
  Object.defineProperty(globalThis, "navigator", {
    value: { onLine: true, mediaDevices: {} },
    configurable: true,
    writable: true,
  });

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  for (const fn of docListeners.get("DOMContentLoaded") || []) {
    await fn();
  }
  return { elements };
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
  globalThis.MediaRecorder = originalMediaRecorder;
  if (originalNavigatorDescriptor) {
    Object.defineProperty(globalThis, "navigator", originalNavigatorDescriptor);
  }
});

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json" },
  });
}

test("app.js renders candidates for credit, selects second candidate without auto-selecting, and confirms with same pending_id", async () => {
  const calls = [];
  const { elements } = await setupDisambiguationHarness(async (url, options) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/text") {
      calls.push({ url, body: JSON.parse(options.body) });
      return jsonResponse({
        status: "clarification_required",
        intent: "add_credit",
        pending_id: 301,
        question: "Which customer did you mean?",
        matches: [
          { customer_id: 1, customer_name: "Suresh Kumar", score: 85 },
          { customer_id: 2, customer_name: "Suresh Reddy", score: 85 },
        ],
        transaction: { transaction_type: "credit", amount: 250, items: [] },
      });
    }
    if (url === "/api/pending/301/customer") {
      calls.push({ url, body: JSON.parse(options.body) });
      return jsonResponse({
        status: "confirmation_required",
        intent: "add_credit",
        pending_id: 301,
        customer: { customer_id: 2, customer_name: "Suresh Reddy" },
        transaction: { transaction_type: "credit", amount: 250, items: [] },
      });
    }
    if (url === "/api/confirm/301") {
      calls.push({ url });
      return jsonResponse({
        status: "confirmed",
        pending_id: 301,
        transaction_id: 55,
        balance: 250,
      });
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  elements.get("text-input").value = "Suresh ki 250 appu";
  await elements.get("btn-send-text").dispatch("click");

  const confirmCard = elements.get("confirm-card");
  const confirmBody = elements.get("confirm-body");
  const buttons = confirmBody.querySelectorAll(".candidate-btn");

  assert.equal(confirmCard.classList.contains("show"), true);
  assert.equal(confirmCard.classList.contains("confirm-card--clarify"), true);
  assert.equal(buttons.length, 2);
  assert.equal(buttons[0].dataset.customerName, "Suresh Kumar");
  assert.equal(buttons[1].dataset.customerName, "Suresh Reddy");
  // Did not auto-select
  assert.equal(calls.length, 1);

  await buttons[1].dispatch("click");
  assert.deepEqual(calls[1], { url: "/api/pending/301/customer", body: { customer_id: 2 } });
  assert.equal(confirmCard.classList.contains("confirm-card--clarify"), false);
  assert.equal(elements.get("btn-confirm").dataset.pendingId, "301");

  await elements.get("btn-confirm").dispatch("click");
  assert.deepEqual(calls[2], { url: "/api/confirm/301" });
  assert.equal(confirmCard.classList.contains("show"), false);
});

test("app.js handles disambiguation cancel, expired 410, and invalid 422 selection safely", async () => {
  let mode = "cancel";
  const calls = [];
  const { elements } = await setupDisambiguationHarness(async (url, options) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/text") {
      return jsonResponse({
        status: "clarification_required",
        intent: "add_payment",
        pending_id: 404,
        question: "Which customer did you mean?",
        matches: [
          { customer_id: 1, customer_name: "Suresh Kumar", score: 85 },
          { customer_id: 2, customer_name: "Suresh Reddy", score: 85 },
        ],
        transaction: { transaction_type: "payment", amount: 150, items: [] },
      });
    }
    if (url === "/api/cancel/404") {
      calls.push(url);
      return jsonResponse({ status: "cancelled", pending_id: 404 });
    }
    if (url === "/api/pending/404/customer") {
      calls.push({ url, body: JSON.parse(options.body) });
      if (mode === "expired") {
        return jsonResponse({ detail: { status: "expired" } }, 410);
      }
      return jsonResponse({ detail: { status: "invalid_customer_selection" } }, 422);
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  // 1. Cancel during disambiguation
  elements.get("text-input").value = "Suresh paid 150";
  await elements.get("btn-send-text").dispatch("click");
  assert.equal(elements.get("btn-cancel").dataset.pendingId, "404");
  await elements.get("btn-cancel").dispatch("click");
  assert.deepEqual(calls, ["/api/cancel/404"]);
  assert.equal(elements.get("confirm-card").classList.contains("show"), false);

  // 2. Invalid 422 keeps candidate list usable
  mode = "invalid";
  await elements.get("text-input").setValue?.();
  elements.get("text-input").value = "Suresh paid 150";
  await elements.get("btn-send-text").dispatch("click");
  let buttons = elements.get("confirm-body").querySelectorAll(".candidate-btn");
  await buttons[0].dispatch("click");
  assert.equal(elements.get("confirm-card").classList.contains("show"), true);
  assert.equal(buttons[0].disabled, false);

  // 3. Expired 410 closes card and shows expired error
  mode = "expired";
  await buttons[1].dispatch("click");
  assert.equal(elements.get("confirm-card").classList.contains("show"), false);
  assert.match(elements.get("toast-title").textContent, /గడువు/);
});

test("app.js shows canceled toast on spoken/typed vaddu and handles 409 already_cancelled on Cancel click", async () => {
  let cancelStatus = 200;
  const { elements } = await setupDisambiguationHarness(async (url) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/text") {
      return jsonResponse({
        status: "cancelled",
        pending_id: 500,
      });
    }
    if (url === "/api/cancel/501") {
      return jsonResponse({ detail: { status: "already_cancelled" } }, cancelStatus);
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  // Voice/text vaddu cancellation shows canceled toast, not transactionSaved
  elements.get("text-input").value = "వద్దు";
  await elements.get("btn-send-text").dispatch("click");
  assert.match(elements.get("toast-title").textContent, /రద్దు చేయబడింది/);

  // Repeated cancel 409 on Cancel button closes card and displays alreadyCanceled toast
  elements.get("btn-cancel").dataset.pendingId = "501";
  elements.get("confirm-card").classList.add("show");
  cancelStatus = 409;
  await elements.get("btn-cancel").dispatch("click");
  assert.equal(elements.get("confirm-card").classList.contains("show"), false);
  assert.match(elements.get("toast-title").textContent, /ఇప్పటికే రద్దు/);
});
