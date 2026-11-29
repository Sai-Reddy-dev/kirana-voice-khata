import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { afterEach, test } from "node:test";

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

function createMockElement(dataset = {}) {
  const classes = new Set();
  const listeners = new Map();
  const attrs = new Map();
  return {
    value: "",
    textContent: "",
    innerHTML: "",
    disabled: false,
    hidden: false,
    checked: false,
    dataset: { ...dataset },
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      toggle: (name, force) => {
        if (force === undefined) {
          if (classes.has(name)) classes.delete(name);
          else classes.add(name);
        } else if (force) {
          classes.add(name);
        } else {
          classes.delete(name);
        }
      },
      contains: (name) => classes.has(name),
    },
    setAttribute: (k, v) => attrs.set(k, String(v)),
    getAttribute: (k) => attrs.get(k) ?? null,
    removeAttribute: (k) => attrs.delete(k),
    addEventListener: (event, fn) => {
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(fn);
    },
    dispatch: async (event, payload = {}) => {
      for (const fn of listeners.get(event) || []) {
        await fn(payload);
      }
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: () => null,
  };
}

function makeNavContainer(pages) {
  const container = createMockElement();
  const buttons = pages.map((page) => createMockElement({ navPage: page }));
  container.querySelectorAll = () => buttons;
  container.buttons = buttons;
  return container;
}

async function setupPhase9Harness(fetchImpl, { mediaRecorder = undefined } = {}) {
  installTimerTracker();
  const elements = new Map();
  const docListeners = new Map();

  elements.set("app-shell", createMockElement({ shell: "phase9" }));
  const bottomNav = makeNavContainer(["dashboard", "credit", "stock", "orders"]);
  const sidebarNav = makeNavContainer(["dashboard", "credit", "stock", "orders"]);
  elements.set("bottom-nav", bottomNav);
  elements.set("sidebar-nav", sidebarNav);

  const voicePanel = createMockElement();
  voicePanel.hidden = true;
  elements.set("voice-panel", voicePanel);

  const voiceBackdrop = createMockElement();
  voiceBackdrop.hidden = true;
  elements.set("voice-panel-backdrop", voiceBackdrop);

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
    dispatchDoc: async (event, payload = {}) => {
      for (const fn of docListeners.get(event) || []) {
        await fn(payload);
      }
    },
  };
  globalThis.window = {
    addEventListener() {},
    MediaRecorder: mediaRecorder,
  };
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    value: {
      onLine: true,
      mediaDevices: mediaRecorder
        ? { getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }) }
        : {},
    },
  });

  await import(`../app.js?t=${Date.now()}-${Math.random()}`);
  await globalThis.document.dispatchDoc("DOMContentLoaded");
  return { elements, bottomNav, sidebarNav };
}

afterEach(() => {
  for (const id of activeTimers) originalClearTimeout(id);
  activeTimers.clear();
  globalThis.fetch = originalFetch;
  globalThis.document = originalDocument;
  globalThis.window = originalWindow;
  globalThis.setTimeout = originalSetTimeout;
  globalThis.clearTimeout = originalClearTimeout;
  if (originalNavigatorDescriptor) {
    Object.defineProperty(globalThis, "navigator", originalNavigatorDescriptor);
  }
});

test("Phase 9 navigation switches Dashboard, Credit, Stock, Orders while GlobalVoiceButton stays visible", async () => {
  const { elements, bottomNav, sidebarNav } = await setupPhase9Harness(async (url) => ({
    ok: true,
    status: 200,
    headers: { get: () => "application/json" },
    json: async () => (String(url).includes("/customers") ? { customers: [] } : {}),
  }));

  const globalVoiceBtn = elements.get("global-voice-btn");
  assert.equal(globalVoiceBtn.hidden, false);
  assert.equal(elements.get("page-dashboard").hidden, false);
  assert.equal(elements.get("page-credit").hidden, true);
  assert.equal(elements.get("page-stock").hidden, true);
  assert.equal(elements.get("page-orders").hidden, true);

  for (const [idx, page] of ["credit", "stock", "orders", "dashboard"].entries()) {
    const targetContainer = idx % 2 === 0 ? bottomNav : sidebarNav;
    const btn = targetContainer.buttons.find((b) => b.dataset.navPage === page);
    await targetContainer.dispatch("click", { target: { closest: () => btn } });

    assert.equal(elements.get(`page-${page}`).hidden, false);
    assert.equal(globalVoiceBtn.hidden, false);
    assert.equal(btn.getAttribute("aria-current"), "page");
  }
});

test("Global voice panel opens from any screen without navigation and passes active_section context", async () => {
  const sentPayloads = [];
  const { elements, bottomNav } = await setupPhase9Harness(async (url, init = {}) => {
    if (String(url).endsWith("/api/text")) {
      const body = JSON.parse(init.body);
      sentPayloads.push(body);
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({
          status: "confirmation_required",
          pending_id: 501,
          intent: "add_credit",
          customer_name: "Ramesh",
          amount: 500,
          message_te: "రాముకి ₹500 అప్పు?",
          message_en: "Add ₹500 credit to Ramesh?",
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => (String(url).includes("/customers") ? { customers: [] } : {}),
    };
  });

  // Navigate to Orders screen
  const ordersBtn = bottomNav.buttons.find((b) => b.dataset.navPage === "orders");
  await bottomNav.dispatch("click", { target: { closest: () => ordersBtn } });
  assert.equal(elements.get("page-orders").hidden, false);

  // Open global voice panel from Orders without leaving Orders
  await elements.get("global-voice-btn").dispatch("click");
  assert.equal(elements.get("voice-panel").hidden, false);
  assert.equal(elements.get("page-orders").hidden, false);
  assert.match(elements.get("voice-context-pill").textContent, /ఆర్డర్లు|Orders/);

  // Execute a credit/balance command from Orders -> active_section is sent, command is not restricted
  elements.get("text-input").value = "రాముకి 500 అప్పు రాయి";
  await elements.get("btn-send-text").dispatch("click");
  assert.equal(sentPayloads.length, 1);
  assert.equal(sentPayloads[0].active_section, "orders");
  assert.equal(elements.get("confirm-card").classList.contains("show"), true);

  // Close voice panel with Escape -> still on Orders page
  await globalThis.document.dispatchDoc("keydown", { key: "Escape" });
  assert.equal(elements.get("voice-panel").hidden, true);
  assert.equal(elements.get("page-orders").hidden, false);
});

test("Phase 9 HTML and CSS enforce mobile-first bottom nav, safe-area insets, and desktop sidebar", () => {
  const html = fs.readFileSync(path.resolve("index.html"), "utf8");
  const css = fs.readFileSync(path.resolve("styles.css"), "utf8");

  assert.match(html, /id="bottom-nav"/);
  assert.match(html, /id="sidebar-nav"/);
  assert.match(html, /id="global-voice-btn"/);
  assert.match(html, /id="voice-panel"/);
  assert.match(html, /id="page-dashboard"/);
  assert.match(html, /id="page-credit"/);
  assert.match(html, /id="page-stock"/);
  assert.match(html, /id="page-orders"/);
  assert.match(html, /Noto\+Sans\+Telugu/);
  assert.match(html, /viewport-fit=cover/);

  assert.match(css, /env\(safe-area-inset-bottom/);
  assert.match(css, /@media \(min-width: 900px\)/);
  assert.match(css, /overflow-x:\s*hidden/);
});

test("Orders page Clear button resets all order filters and reloads orders", async () => {
  const orderCalls = [];
  const { elements } = await setupPhase9Harness(async (url) => {
    const s = String(url);
    if (s.startsWith("/api/orders")) {
      orderCalls.push(s);
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({ orders: [] }),
      };
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => (s.includes("/customers") ? { customers: [] } : {}),
    };
  });

  elements.get("ord-search").value = "Lakshmi";
  elements.get("ord-filter-scope").value = "today";
  elements.get("ord-filter-status").value = "pending";
  elements.get("ord-filter-date").value = "2026-11-29";

  await elements.get("btn-ord-clear-filters").dispatch("click");

  assert.equal(elements.get("ord-search").value, "");
  assert.equal(elements.get("ord-filter-scope").value, "all");
  assert.equal(elements.get("ord-filter-status").value, "all");
  assert.equal(elements.get("ord-filter-date").value, "");
  assert.equal(orderCalls[orderCalls.length - 1], "/api/orders");
});

test("Language switcher toggles Telugu and English UI while keeping nav bilingual", async () => {
  const { elements } = await setupPhase9Harness(async (url) => ({
    ok: true,
    status: 200,
    headers: { get: () => "application/json" },
    json: async () => (String(url).includes("/customers") ? { customers: [] } : {}),
  }));

  const docEl = { dataset: {}, lang: "te" };
  globalThis.document.documentElement = docEl;

  const teBtn = createMockElement({ langChoice: "te" });
  const enBtn = createMockElement({ langChoice: "en" });
  const langSwitcher = elements.get("lang-switcher");
  langSwitcher.querySelectorAll = () => [teBtn, enBtn];

  const sampleHeading = createMockElement({ te: "కస్టమర్ ఆర్డర్లు", en: "Customer Orders" });
  globalThis.document.querySelectorAll = (sel) =>
    sel === "[data-te][data-en]" ? [sampleHeading] : [];

  await langSwitcher.dispatch("click", { target: { closest: () => enBtn } });
  assert.equal(docEl.dataset.lang, "en");
  assert.equal(docEl.lang, "en");
  assert.equal(sampleHeading.textContent, "Customer Orders");
  assert.equal(enBtn.classList.contains("active"), true);
  assert.equal(teBtn.classList.contains("active"), false);
  assert.match(elements.get("voice-context-pill").textContent, /Context: Dashboard/);

  await langSwitcher.dispatch("click", { target: { closest: () => teBtn } });
  assert.equal(docEl.dataset.lang, "te");
  assert.equal(docEl.lang, "te");
  assert.equal(sampleHeading.textContent, "కస్టమర్ ఆర్డర్లు");
  assert.equal(teBtn.classList.contains("active"), true);
  assert.equal(enBtn.classList.contains("active"), false);
});

test("Orders page checkboxes enable Clear Selected and cancel checked orders", async () => {
  const deletedUrls = [];
  const checkboxes = [
    createMockElement({ orderId: "11" }),
    createMockElement({ orderId: "12" }),
  ];
  const { elements } = await setupPhase9Harness(async (url, init = {}) => {
    const s = String(url);
    if (s.startsWith("/api/orders/") && init.method === "DELETE") {
      deletedUrls.push(s);
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({ deleted_order_id: 11 }),
      };
    }
    if (s.startsWith("/api/orders")) {
      return {
        ok: true,
        status: 200,
        headers: { get: () => "application/json" },
        json: async () => ({
          orders: [
            { id: 11, order_number: "ORD-11", status: "pending", items: [] },
            { id: 12, order_number: "ORD-12", status: "pending", items: [] },
          ],
        }),
      };
    }
    return {
      ok: true,
      status: 200,
      headers: { get: () => "application/json" },
      json: async () => (s.includes("/customers") ? { customers: [] } : {}),
    };
  });

  const orderList = elements.get("order-list");
  orderList.querySelectorAll = (sel) => (sel === ".ord-select-checkbox" ? checkboxes : []);

  // Re-trigger loadOrders via Clear Filters so renderOrders wires mock checkboxes
  await elements.get("btn-ord-clear-filters").dispatch("click");
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(elements.get("btn-ord-clear-selected").disabled, true);

  checkboxes[0].checked = true;
  await checkboxes[0].dispatch("change");
  assert.equal(elements.get("btn-ord-clear-selected").disabled, false);

  await elements.get("btn-ord-clear-selected").dispatch("click");
  assert.deepEqual(deletedUrls, ["/api/orders/11"]);
  assert.equal(elements.get("btn-ord-clear-selected").disabled, true);
});
