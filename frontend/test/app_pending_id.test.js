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

function setNavigatorMock(value) {
  Object.defineProperty(globalThis, "navigator", {
    value,
    configurable: true,
    writable: true,
  });
}

function createMockElement() {
  const listeners = new Map();
  const classes = new Set();
  return {
    value: "",
    textContent: "",
    innerHTML: "",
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
    querySelectorAll: () => [],
  };
}

async function setupAppHarness(fetchImpl, { mediaRecorder = undefined } = {}) {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();
  globalThis.fetch = fetchImpl;
  globalThis.MediaRecorder = mediaRecorder;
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
    MediaRecorder: mediaRecorder,
  };
  setNavigatorMock({
    onLine: true,
    mediaDevices: mediaRecorder
      ? { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) }
      : {},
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

test("app.js propagates active pending_id on text follow-ups and clears it after confirmation", async () => {
  const textRequests = [];
  const { elements } = await setupAppHarness(async (url, options) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/text") {
      const body = JSON.parse(options.body);
      textRequests.push(body);
      if (textRequests.length === 1) {
        return jsonResponse({
          status: "confirmation_required",
          pending_id: 42,
          customer: { customer_id: 1, customer_name: "రాము" },
          transaction: { transaction_type: "credit", amount: 500, items: [] },
        });
      }
      return jsonResponse({
        status: "confirmed",
        pending_id: 42,
        transaction_id: 99,
        balance: 500,
      });
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  const textInput = elements.get("text-input");
  const sendBtn = elements.get("btn-send-text");
  const confirmCard = elements.get("confirm-card");

  textInput.value = "రాము 500 బాకీ";
  await sendBtn.dispatch("click");
  assert.equal(confirmCard.classList.contains("show"), true);
  assert.deepEqual(textRequests[0], { text: "రాము 500 బాకీ" });

  textInput.value = "అవును";
  await sendBtn.dispatch("click");
  assert.deepEqual(textRequests[1], { text: "అవును", pending_id: 42 });
  assert.equal(confirmCard.classList.contains("show"), false);

  textInput.value = "సీత 100 బాకీ";
  await sendBtn.dispatch("click");
  assert.deepEqual(textRequests[2], { text: "సీత 100 బాకీ" });
});

test("app.js propagates active pending_id on voice follow-ups", async () => {
  const voiceForms = [];

  class FakeMediaRecorder {
    static isTypeSupported() { return true; }
    constructor() { this.state = "inactive"; this.mimeType = "audio/wav"; }
    start() { this.state = "recording"; }
    stop() { this.state = "inactive"; if (this.onstop) this.onstop(); }
  }

  let resolveVoiceCall;
  const nextVoiceCall = () => new Promise((resolve) => { resolveVoiceCall = resolve; });

  const { elements } = await setupAppHarness(async (url, options) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/voice") {
      voiceForms.push(options.body);
      const reply = voiceForms.length === 1
        ? jsonResponse({
            transcript: "రాము 500 బాకీ",
            result: {
              status: "confirmation_required",
              pending_id: 77,
              customer: { customer_id: 1, customer_name: "రాము" },
              transaction: { transaction_type: "credit", amount: 500, items: [] },
            },
          })
        : jsonResponse({
            transcript: "అవును",
            result: { status: "confirmed", pending_id: 77, transaction_id: 100, balance: 500 },
          });
      queueMicrotask(() => resolveVoiceCall?.());
      return reply;
    }
    throw new Error(`Unexpected URL: ${url}`);
  }, { mediaRecorder: FakeMediaRecorder });

  const micBtn = elements.get("mic-button");

  let done = nextVoiceCall();
  await micBtn.dispatch("click");
  await micBtn.dispatch("click");
  await done;
  await new Promise((r) => originalSetTimeout(r, 10));

  assert.equal(voiceForms[0].has("pending_id"), false);
  assert.equal(elements.get("confirm-card").classList.contains("show"), true);

  done = nextVoiceCall();
  await micBtn.dispatch("click");
  await micBtn.dispatch("click");
  await done;
  await new Promise((r) => originalSetTimeout(r, 10));

  assert.equal(voiceForms[1].get("pending_id"), "77");
  assert.equal(elements.get("confirm-card").classList.contains("show"), false);
});

test("app.js renders clarification card and retains original pending_id across text follow-up and cancel", async () => {
  const textRequests = [];
  const cancelledIds = [];
  const { elements } = await setupAppHarness(async (url, options) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 0, total_payments: 0, transaction_count: 0 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [] });
    }
    if (url === "/api/text") {
      const body = JSON.parse(options.body);
      textRequests.push(body);
      if (textRequests.length === 1) {
        return jsonResponse({
          status: "clarification_required",
          pending_id: 88,
          missing_field: "amount",
          question: "What amount should I record?",
          transaction: { transaction_type: "credit", customer_name: "Sita", items: [] },
        });
      }
      return jsonResponse({
        status: "confirmation_required",
        pending_id: 88,
        customer: { customer_id: 2, customer_name: "Sita" },
        transaction: { transaction_type: "credit", amount: 250, items: [] },
      });
    }
    if (url === "/api/cancel/88") {
      cancelledIds.push(88);
      return jsonResponse({ status: "cancelled", pending_id: 88 });
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  const textInput = elements.get("text-input");
  const sendBtn = elements.get("btn-send-text");
  const confirmCard = elements.get("confirm-card");
  const cancelBtn = elements.get("btn-cancel");

  textInput.value = "Sita ki rice appu";
  await sendBtn.dispatch("click");
  assert.equal(confirmCard.classList.contains("show"), true);
  assert.equal(confirmCard.classList.contains("confirm-card--clarify"), true);
  assert.equal(cancelBtn.dataset.pendingId, "88");

  textInput.value = "250";
  await sendBtn.dispatch("click");
  assert.deepEqual(textRequests[1], { text: "250", pending_id: 88 });
  assert.equal(confirmCard.classList.contains("confirm-card--clarify"), false);
  assert.equal(elements.get("btn-confirm").dataset.pendingId, "88");

  await cancelBtn.dispatch("click");
  assert.deepEqual(cancelledIds, [88]);
  assert.equal(confirmCard.classList.contains("show"), false);
});

test("app.js handles undo_last clarification, confirmation title, and voided toast", async () => {
  const textRequests = [];
  const { elements } = await setupAppHarness(async (url, options) => {
    if (url === "/api/summary/today") {
      return jsonResponse({ total_credits: 500, total_payments: 0, transaction_count: 1 });
    }
    if (url === "/api/customers") {
      return jsonResponse({ customers: [{ id: 1, name: "రాము" }] });
    }
    if (url === "/api/text") {
      const body = JSON.parse(options.body);
      textRequests.push(body);
      if (textRequests.length === 1) {
        return jsonResponse({
          status: "clarification_required",
          intent: "undo_last",
          pending_id: 91,
          missing_field: "customer",
          question: "Which customer's last transaction would you like to undo?",
          transaction: { transaction_type: null, amount: null, items: [] },
        });
      }
      if (textRequests.length === 2) {
        return jsonResponse({
          status: "confirmation_required",
          intent: "undo_last",
          pending_id: 91,
          customer: { customer_id: 1, customer_name: "రాము" },
          transaction: { transaction_type: "credit", amount: 500, items: [] },
        });
      }
      return jsonResponse({
        status: "voided",
        intent: "undo_last",
        pending_id: 91,
        transaction_id: 10,
        balance: 0,
      });
    }
    throw new Error(`Unexpected URL: ${url}`);
  });

  const textInput = elements.get("text-input");
  const sendBtn = elements.get("btn-send-text");
  const confirmCard = elements.get("confirm-card");

  textInput.value = "చివరి లావాదేవీ రద్దు చేయి";
  await sendBtn.dispatch("click");
  assert.equal(confirmCard.classList.contains("confirm-card--clarify"), true);

  textInput.value = "రాము";
  await sendBtn.dispatch("click");
  assert.deepEqual(textRequests[1], { text: "రాము", pending_id: 91 });
  assert.equal(confirmCard.classList.contains("confirm-card--clarify"), false);
  assert.match(elements.get("confirm-title").textContent, /రద్దు/);

  textInput.value = "అవును";
  await sendBtn.dispatch("click");
  assert.deepEqual(textRequests[2], { text: "అవును", pending_id: 91 });
  assert.equal(confirmCard.classList.contains("show"), false);
  assert.match(elements.get("toast-title").textContent, /రద్దు/);
});
