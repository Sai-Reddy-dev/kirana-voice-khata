// app.js — Main controller for Kirana Voice Khata.
//
// Manages the UI state machine, wires DOM events to API/voice modules,
// and renders dynamic content. Imports from i18n.js, api.js, voice.js.

import { t, formatDateTe, formatDateShortTe, formatRupees } from "./i18n.js";
import {
  getTodaySummary,
  getDashboard,
  getFinancialReport,
  getOperationsReport,
  getCustomers,
  getCustomer,
  createCustomer,
  updateCustomer,
  checkCustomerDuplicate,
  addCustomerCredit,
  addCustomerPayment,
  getLedger,
  postVoice,
  postText,
  postConfirm,
  postCancel,
  postSelectPendingCustomer,
  patchPending,
  getReminders,
  createReminder,
  updateReminder,
  getOrders,
  getOrder,
  createOrder,
  updateOrder,
  cancelOrder,
  deleteOrder,
  postUndo,
  isUndoSuccessful,
  ledgerEntryClass,
  sortCustomersByBalance,
  checkServer,
} from "./api.js";
import { VoiceRecorder, makePlayableAudio } from "./voice.js";

// ---- App state -----------------------------------------------------------

const App = {
  state: "idle", // idle | recording | processing | customer_creation_confirmation | transaction_confirmation | success | error
  pendingId: null,
  pendingConfirmation: null,
  recorder: null,
  lastAudioObjectUrl: null,
  lastAudioRevoke: false,
  isSubmitting: false, // guards against duplicate voice/text submissions
  isConfirming: false, // guards confirm/cancel
  customers: [],
  customersLoaded: false,
  includeArchived: false,
  editingCustomerId: null,
  reminders: [],
  editingReminderId: null,
  remFilterStatus: "pending",
  remFilterDate: "",
  orders: [],
  editingOrderId: null,
  ordFilterScope: "all",
  ordFilterStatus: "all",
  ordFilterDate: "",
  ordSearchQuery: "",
  selectedOrderIds: new Set(),
  orderDraftRows: [],
  ledgerEntryType: "credit",
  ledgerEntryIdempotencyKey: null,
  isSavingCustomer: false,
  isSavingLedgerEntry: false,
  isUndoing: false,
  latestActiveTxId: null,
  currentCustomer: null,
  view: "main", // main | ledger
  activePage: "dashboard", // dashboard | credit | stock | orders
  voicePanelOpen: false,
  hasAppShell: false,
  lang: "te",
  ledgerCustomerId: null,
  ledgerCustomerName: "",
  dashPreset: "today",
  dashStartDate: "",
  dashEndDate: "",
  finTxType: "all",
  serverOnline: null,
};

// ---- DOM refs (populated on DOMContentLoaded) ---------------------------

let el = {};

function cacheDom() {
  el = {
    // Header & Navigation
    appShell: document.getElementById("app-shell"),
    bottomNav: document.getElementById("bottom-nav"),
    sidebarNav: document.getElementById("sidebar-nav"),
    pageDashboard: document.getElementById("page-dashboard"),
    pageCredit: document.getElementById("page-credit"),
    pageStock: document.getElementById("page-stock"),
    pageOrders: document.getElementById("page-orders"),
    dashQuickSearch: document.getElementById("dash-quick-search"),
    btnDashQuickSearch: document.getElementById("btn-dash-quick-search"),
    globalVoiceBtn: document.getElementById("global-voice-btn"),
    voicePanel: document.getElementById("voice-panel"),
    voicePanelBackdrop: document.getElementById("voice-panel-backdrop"),
    btnCloseVoicePanel: document.getElementById("btn-close-voice-panel"),
    voiceContextPill: document.getElementById("voice-context-pill"),
    btnCancelRecording: document.getElementById("btn-cancel-recording"),
    voiceProcessingIndicator: document.getElementById("voice-processing-indicator"),
    voiceErrorBox: document.getElementById("voice-error-box"),
    voiceErrorText: document.getElementById("voice-error-text"),
    btnVoiceRetry: document.getElementById("btn-voice-retry"),
    langSwitcher: document.getElementById("lang-switcher"),
    dateLabel: document.getElementById("date-label"),
    statusDot: document.getElementById("status-dot"),
    statusText: document.getElementById("status-text"),

    // Summary & Dashboard
    creditToday: document.getElementById("credit-today"),
    paymentsToday: document.getElementById("payments-today"),
    transactionCount: document.getElementById("transaction-count"),
    summaryError: document.getElementById("summary-error"),
    dashOutstandingTotal: document.getElementById("dash-outstanding-total"),
    dashPendingPurchases: document.getElementById("dash-pending-purchases"),
    dashOrdersToday: document.getElementById("dash-orders-today"),
    dashOrdersUpcoming: document.getElementById("dash-orders-upcoming"),
    dashActivityList: document.getElementById("dash-activity-list"),
    dashFilterBar: document.getElementById("dash-filter-bar"),
    dashCustomRange: document.getElementById("dash-custom-range"),
    dashStartDate: document.getElementById("dash-start-date"),
    dashEndDate: document.getElementById("dash-end-date"),
    dashApplyRange: document.getElementById("dash-apply-range"),
    dashPeriodSummary: document.getElementById("dash-period-summary"),
    finTypeTabs: document.getElementById("fin-type-tabs"),
    finSummaryLine: document.getElementById("fin-summary-line"),
    finCreditList: document.getElementById("fin-credit-list"),
    finPaymentList: document.getElementById("fin-payment-list"),
    finBalanceList: document.getElementById("fin-balance-list"),
    finActivityList: document.getElementById("fin-activity-list"),
    opsPendingPurchases: document.getElementById("ops-pending-purchases"),
    opsCompletedPurchases: document.getElementById("ops-completed-purchases"),
    opsOrdersToday: document.getElementById("ops-orders-today"),
    opsOrdersTomorrow: document.getElementById("ops-orders-tomorrow"),
    opsOrdersOverdue: document.getElementById("ops-orders-overdue"),
    opsOrdersCompleted: document.getElementById("ops-orders-completed"),

    // Voice
    micButton: document.getElementById("mic-button"),
    micLabel: document.getElementById("mic-label"),
    micLabelEn: document.getElementById("mic-label-en"),
    micIcon: document.getElementById("mic-icon"),
    recordTimer: document.getElementById("record-timer"),
    transcriptBox: document.getElementById("transcript-box"),
    transcriptText: document.getElementById("transcript-text"),
    voiceHint: document.getElementById("voice-hint"),

    // Confirmation card
    confirmCard: document.getElementById("confirm-card"),
    confirmTitle: document.getElementById("confirm-title"),
    confirmTitleEn: document.getElementById("confirm-title-en"),
    confirmBody: document.getElementById("confirm-body"),
    btnConfirm: document.getElementById("btn-confirm"),
    btnCorrect: document.getElementById("btn-correct"),
    btnCancel: document.getElementById("btn-cancel"),
    confirmButtons: document.querySelector?.(".confirm-buttons") || null,
    confirmEditPanel: document.getElementById("confirm-edit-panel"),
    confirmEditType: document.getElementById("confirm-edit-type"),
    confirmEditCustomer: document.getElementById("confirm-edit-customer"),
    confirmEditAmount: document.getElementById("confirm-edit-amount"),
    confirmEditDesc: document.getElementById("confirm-edit-desc"),
    confirmEditError: document.getElementById("confirm-edit-error"),
    btnSaveCorrection: document.getElementById("btn-save-correction"),
    btnCancelCorrection: document.getElementById("btn-cancel-correction"),
    confirmSpinner: document.getElementById("confirm-spinner"),

    // Success / error toast
    toast: document.getElementById("toast"),
    toastTitle: document.getElementById("toast-title"),
    toastEn: document.getElementById("toast-en"),
    toastIcon: document.getElementById("toast-icon"),

    // Customers
    customerList: document.getElementById("customer-list"),
    customerSearch: document.getElementById("customer-search"),
    customersError: document.getElementById("customers-error"),
    customersCount: document.getElementById("customers-count"),
    btnAddCustomer: document.getElementById("btn-add-customer"),
    toggleArchived: document.getElementById("toggle-archived"),

    // Purchase reminders
    remindersCount: document.getElementById("reminders-count"),
    reminderList: document.getElementById("reminder-list"),
    remindersError: document.getElementById("reminders-error"),
    remFilterStatus: document.getElementById("rem-filter-status"),
    remFilterDate: document.getElementById("rem-filter-date"),
    btnRemClearDate: document.getElementById("btn-rem-clear-date"),
    btnAddReminder: document.getElementById("btn-add-reminder"),
    reminderForm: document.getElementById("reminder-form"),
    remItemInput: document.getElementById("rem-item-input"),
    remQtyInput: document.getElementById("rem-qty-input"),
    remUnitInput: document.getElementById("rem-unit-input"),
    remDateInput: document.getElementById("rem-date-input"),
    remNotesInput: document.getElementById("rem-notes-input"),
    remFormError: document.getElementById("rem-form-error"),
    remDuplicateBox: document.getElementById("rem-duplicate-box"),
    btnSaveReminder: document.getElementById("btn-save-reminder"),
    btnCancelReminder: document.getElementById("btn-cancel-reminder"),

    // Customer orders
    ordersCount: document.getElementById("orders-count"),
    orderList: document.getElementById("order-list"),
    ordersError: document.getElementById("orders-error"),
    ordSearch: document.getElementById("ord-search"),
    ordFilterScope: document.getElementById("ord-filter-scope"),
    ordFilterStatus: document.getElementById("ord-filter-status"),
    ordFilterDate: document.getElementById("ord-filter-date"),
    btnOrdClearFilters: document.getElementById("btn-ord-clear-filters"),
    btnOrdClearSelected: document.getElementById("btn-ord-clear-selected"),
    btnAddOrder: document.getElementById("btn-add-order"),
    orderForm: document.getElementById("order-form"),
    ordCustomerSelect: document.getElementById("ord-customer-select"),
    ordGuestFields: document.getElementById("ord-guest-fields"),
    ordGuestNameInput: document.getElementById("ord-guest-name-input"),
    ordGuestPhoneInput: document.getElementById("ord-guest-phone-input"),
    ordOrderDateInput: document.getElementById("ord-order-date-input"),
    ordDateInput: document.getElementById("ord-date-input"),
    ordItemsContainer: document.getElementById("ord-items-container"),
    btnOrdAddItem: document.getElementById("btn-ord-add-item"),
    ordNotesInput: document.getElementById("ord-notes-input"),
    ordInstructionsInput: document.getElementById("ord-instructions-input"),
    ordFormError: document.getElementById("ord-form-error"),
    btnSaveOrder: document.getElementById("btn-save-order"),
    btnCancelOrder: document.getElementById("btn-cancel-order"),
    orderDetailModal: document.getElementById("order-detail-modal"),
    ordDetailTitle: document.getElementById("ord-detail-title"),
    ordDetailSubtitle: document.getElementById("ord-detail-subtitle"),
    ordDetailBody: document.getElementById("ord-detail-body"),
    btnOrdDetailClose: document.getElementById("btn-ord-detail-close"),

    // Ledger view
    ledgerView: document.getElementById("ledger-view"),
    mainView: document.getElementById("main-view"),
    ledgerName: document.getElementById("ledger-name"),
    ledgerStatusBadge: document.getElementById("ledger-status-badge"),
    ledgerPhone: document.getElementById("ledger-phone"),
    ledgerNotes: document.getElementById("ledger-notes"),
    btnEditCustomer: document.getElementById("btn-edit-customer"),
    btnToggleArchive: document.getElementById("btn-toggle-archive"),
    ledgerBalance: document.getElementById("ledger-balance"),
    ledgerBalanceLabel: document.getElementById("ledger-balance-label"),
    ledgerList: document.getElementById("ledger-list"),
    ledgerError: document.getElementById("ledger-error"),
    btnBack: document.getElementById("btn-back"),

    // Customer add/edit modal
    customerModal: document.getElementById("customer-modal"),
    customerModalTitle: document.getElementById("customer-modal-title"),
    customerModalTitleEn: document.getElementById("customer-modal-title-en"),
    custNameInput: document.getElementById("cust-name-input"),
    custPhoneInput: document.getElementById("cust-phone-input"),
    custNotesInput: document.getElementById("cust-notes-input"),
    custFormError: document.getElementById("cust-form-error"),
    custSimilarBox: document.getElementById("cust-similar-box"),
    btnSaveCustomer: document.getElementById("btn-save-customer"),
    btnCancelCustomerModal: document.getElementById("btn-cancel-customer-modal"),

    // Add credit/payment modal
    btnAddCredit: document.getElementById("btn-add-credit"),
    btnAddPayment: document.getElementById("btn-add-payment"),
    btnLedgerUndo: document.getElementById("btn-ledger-undo"),
    creditModal: document.getElementById("credit-modal"),
    creditModalTitle: document.getElementById("credit-modal-title"),
    creditModalTitleEn: document.getElementById("credit-modal-title-en"),
    creditAmountInput: document.getElementById("credit-amount-input"),
    creditDescInput: document.getElementById("credit-desc-input"),
    creditDateInput: document.getElementById("credit-date-input"),
    creditFormError: document.getElementById("credit-form-error"),
    btnSaveCredit: document.getElementById("btn-save-credit"),
    btnCancelCreditModal: document.getElementById("btn-cancel-credit-modal"),

    // Manual text input
    textInput: document.getElementById("text-input"),
    btnSendText: document.getElementById("btn-send-text"),
    sendSpinner: document.getElementById("send-spinner"),

    // Undo
    btnUndo: document.getElementById("btn-undo"),
    undoHint: document.getElementById("undo-hint"),

    // Modal (undo confirm)
    modal: document.getElementById("modal"),
    modalTitle: document.getElementById("modal-title"),
    modalTitleEn: document.getElementById("modal-title-en"),
    modalYes: document.getElementById("modal-yes"),
    modalNo: document.getElementById("modal-no"),
    modalSpinner: document.getElementById("modal-spinner"),
  };
}

// ---- Bootstrap -----------------------------------------------------------

document.addEventListener("DOMContentLoaded", init);

async function init() {
  cacheDom();
  App.hasAppShell = el.appShell?.dataset?.shell === "phase9";
  el.dateLabel.textContent = formatDateTe(new Date());
  if (App.hasAppShell) {
    let savedLang = "te";
    try {
      savedLang = globalThis.localStorage?.getItem?.("kvk_lang") || "te";
    } catch {
      savedLang = "te";
    }
    setLanguage(savedLang, { persist: false });
    navigateToPage("dashboard");
  }
  if (el.langSwitcher) {
    el.langSwitcher.addEventListener("click", (event) => {
      const btn = event.target.closest?.("[data-lang-choice]");
      if (!btn) return;
      setLanguage(btn.dataset.langChoice || "te");
    });
  }

  // Wire events
  el.micButton.addEventListener("click", onMicClick);
  if (el.globalVoiceBtn) {
    el.globalVoiceBtn.addEventListener("click", onGlobalVoiceClick);
  }
  if (el.btnCloseVoicePanel) {
    el.btnCloseVoicePanel.addEventListener("click", closeVoicePanel);
  }
  if (el.voicePanelBackdrop) {
    el.voicePanelBackdrop.addEventListener("click", closeVoicePanel);
  }
  if (el.btnCancelRecording) {
    el.btnCancelRecording.addEventListener("click", onCancelRecording);
  }
  if (el.btnVoiceRetry) {
    el.btnVoiceRetry.addEventListener("click", () => {
      if (el.voiceErrorBox) el.voiceErrorBox.hidden = true;
      onMicClick();
    });
  }
  const bindNavContainer = (container) => {
    if (!container) return;
    container.addEventListener("click", (event) => {
      const btn = event.target.closest?.("[data-nav-page]");
      if (!btn) return;
      navigateToPage(btn.dataset.navPage || "dashboard");
    });
  };
  bindNavContainer(el.bottomNav);
  bindNavContainer(el.sidebarNav);
  if (el.btnDashQuickSearch && el.dashQuickSearch) {
    const runQuickSearch = () => {
      const q = (el.dashQuickSearch.value || "").trim();
      navigateToPage("credit");
      if (el.customerSearch) {
        el.customerSearch.value = q;
        onCustomerSearch();
      }
    };
    el.btnDashQuickSearch.addEventListener("click", runQuickSearch);
    el.dashQuickSearch.addEventListener("keydown", (e) => {
      if (e.key === "Enter") runQuickSearch();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && App.voicePanelOpen) {
      closeVoicePanel();
    }
  });
  el.btnConfirm.addEventListener("click", () => onConfirm(false));
  if (el.btnCorrect) {
    el.btnCorrect.addEventListener("click", openPendingEditPanel);
  }
  if (el.btnSaveCorrection) {
    el.btnSaveCorrection.addEventListener("click", onSavePendingCorrection);
  }
  if (el.btnCancelCorrection) {
    el.btnCancelCorrection.addEventListener("click", hidePendingEditPanel);
  }
  el.btnCancel.addEventListener("click", onCancel);
  el.btnSendText.addEventListener("click", onSendText);
  el.textInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") onSendText();
  });
  el.btnUndo.addEventListener("click", onUndoClick);
  el.btnBack.addEventListener("click", showMainView);
  el.customerSearch.addEventListener("input", onCustomerSearch);
  if (el.btnAddCustomer) {
    el.btnAddCustomer.addEventListener("click", () => openCustomerModal(null));
  }
  if (el.dashFilterBar) {
    el.dashFilterBar.addEventListener("click", (event) => {
      const btn = event.target.closest?.("[data-dash-preset]");
      if (!btn) return;
      const preset = btn.dataset.dashPreset || "today";
      App.dashPreset = preset;
      const chips = el.dashFilterBar.querySelectorAll?.("[data-dash-preset]") || [];
      chips.forEach((chip) => {
        chip.classList.toggle("active", chip.dataset.dashPreset === preset);
      });
      if (el.dashCustomRange) {
        el.dashCustomRange.hidden = preset !== "custom";
      }
      if (preset !== "custom") {
        loadDashboard();
        loadFinancialReport();
        loadOperationsReport();
      }
    });
  }
  if (el.dashApplyRange) {
    el.dashApplyRange.addEventListener("click", () => {
      const start = (el.dashStartDate?.value || "").trim();
      const end = (el.dashEndDate?.value || "").trim();
      if (!start || !end || start > end) {
        showError("సరైన తేదీ శ్రేణిని ఎంచుకోండి", "Choose a valid start and end date");
        return;
      }
      App.dashPreset = "custom";
      App.dashStartDate = start;
      App.dashEndDate = end;
      loadDashboard();
      loadFinancialReport();
      loadOperationsReport();
    });
  }
  if (el.finTypeTabs) {
    el.finTypeTabs.addEventListener("click", (event) => {
      const btn = event.target.closest?.("[data-fin-type]");
      if (!btn) return;
      const txType = btn.dataset.finType || "all";
      App.finTxType = txType;
      const chips = el.finTypeTabs.querySelectorAll?.("[data-fin-type]") || [];
      chips.forEach((chip) => {
        chip.classList.toggle("active", chip.dataset.finType === txType);
      });
      loadFinancialReport();
    });
  }
  if (el.btnAddReminder) {
    el.btnAddReminder.addEventListener("click", () => {
      if (!el.reminderForm) return;
      if (App.editingReminderId !== null || el.reminderForm.hidden) {
        openReminderForm(null);
      } else {
        closeReminderForm();
      }
    });
  }
  if (el.btnCancelReminder) {
    el.btnCancelReminder.addEventListener("click", closeReminderForm);
  }
  if (el.btnSaveReminder) {
    el.btnSaveReminder.addEventListener("click", onSaveReminder);
  }
  if (el.remFilterStatus) {
    el.remFilterStatus.addEventListener("change", () => {
      App.remFilterStatus = el.remFilterStatus.value || "pending";
      loadReminders();
    });
  }
  if (el.remFilterDate) {
    el.remFilterDate.addEventListener("change", () => {
      App.remFilterDate = el.remFilterDate.value || "";
      loadReminders();
    });
  }
  if (el.btnRemClearDate) {
    el.btnRemClearDate.addEventListener("click", () => {
      if (el.remFilterDate) el.remFilterDate.value = "";
      App.remFilterDate = "";
      loadReminders();
    });
  }
  if (el.btnAddOrder) {
    el.btnAddOrder.addEventListener("click", () => {
      if (!el.orderForm) return;
      if (App.editingOrderId !== null || el.orderForm.hidden) {
        openOrderForm(null);
      } else {
        closeOrderForm();
      }
    });
  }
  if (el.btnCancelOrder) {
    el.btnCancelOrder.addEventListener("click", closeOrderForm);
  }
  if (el.btnOrdAddItem) {
    el.btnOrdAddItem.addEventListener("click", () => {
      syncOrderDraftRowsFromDom();
      App.orderDraftRows.push({ item_name: "", quantity: "", unit: "", unit_price: "" });
      renderOrderDraftRows();
    });
  }
  if (el.btnSaveOrder) {
    el.btnSaveOrder.addEventListener("click", onSaveOrder);
  }
  if (el.ordCustomerSelect) {
    el.ordCustomerSelect.addEventListener("change", () => {
      if (el.ordGuestFields) {
        el.ordGuestFields.hidden = Boolean(el.ordCustomerSelect.value);
      }
    });
  }
  if (el.ordSearch) {
    el.ordSearch.addEventListener("input", () => {
      App.ordSearchQuery = (el.ordSearch.value || "").trim();
      loadOrders();
    });
  }
  if (el.ordFilterScope) {
    el.ordFilterScope.addEventListener("change", () => {
      App.ordFilterScope = el.ordFilterScope.value || "all";
      if (App.ordFilterScope !== "all" && el.ordFilterDate) {
        el.ordFilterDate.value = "";
        App.ordFilterDate = "";
      }
      loadOrders();
    });
  }
  if (el.ordFilterStatus) {
    el.ordFilterStatus.addEventListener("change", () => {
      App.ordFilterStatus = el.ordFilterStatus.value || "all";
      loadOrders();
    });
  }
  if (el.ordFilterDate) {
    el.ordFilterDate.addEventListener("change", () => {
      App.ordFilterDate = el.ordFilterDate.value || "";
      if (App.ordFilterDate && el.ordFilterScope) {
        el.ordFilterScope.value = "all";
        App.ordFilterScope = "all";
      }
      loadOrders();
    });
  }
  if (el.btnOrdClearFilters) {
    el.btnOrdClearFilters.addEventListener("click", () => {
      if (el.ordSearch) el.ordSearch.value = "";
      if (el.ordFilterScope) el.ordFilterScope.value = "all";
      if (el.ordFilterStatus) el.ordFilterStatus.value = "all";
      if (el.ordFilterDate) el.ordFilterDate.value = "";
      App.ordSearchQuery = "";
      App.ordFilterScope = "all";
      App.ordFilterStatus = "all";
      App.ordFilterDate = "";
      loadOrders();
    });
  }
  if (el.btnOrdClearSelected) {
    el.btnOrdClearSelected.addEventListener("click", onClearSelectedOrders);
  }
  if (el.btnOrdDetailClose) {
    el.btnOrdDetailClose.addEventListener("click", () => {
      if (el.orderDetailModal) el.orderDetailModal.classList.remove("show");
    });
  }
  if (el.toggleArchived) {
    el.toggleArchived.addEventListener("change", () => {
      App.includeArchived = Boolean(el.toggleArchived.checked);
      loadCustomers();
    });
  }
  if (el.btnEditCustomer) {
    el.btnEditCustomer.addEventListener("click", () => {
      if (App.currentCustomer) openCustomerModal(App.currentCustomer);
    });
  }
  if (el.btnToggleArchive) {
    el.btnToggleArchive.addEventListener("click", onToggleArchiveCustomer);
  }
  if (el.btnSaveCustomer) {
    el.btnSaveCustomer.addEventListener("click", () => onSaveCustomer(false));
  }
  if (el.btnCancelCustomerModal) {
    el.btnCancelCustomerModal.addEventListener("click", closeCustomerModal);
  }
  if (el.btnAddCredit) {
    el.btnAddCredit.addEventListener("click", () => openLedgerEntryModal("credit"));
  }
  if (el.btnAddPayment) {
    el.btnAddPayment.addEventListener("click", () => openLedgerEntryModal("payment"));
  }
  if (el.btnLedgerUndo) {
    el.btnLedgerUndo.addEventListener("click", onUndoClick);
  }
  if (el.btnSaveCredit) {
    el.btnSaveCredit.addEventListener("click", onSaveCreditEntry);
  }
  if (el.btnCancelCreditModal) {
    el.btnCancelCreditModal.addEventListener("click", closeCreditModal);
  }
  el.modalYes.addEventListener("click", onUndoConfirm);
  el.modalNo.addEventListener("click", hideModal);
  updateUndoAvailability();

  // Keyboard: Space toggles recording when idle/recording and not focused in input.
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space" && !isTypingTarget(e.target)) {
      e.preventDefault();
      onMicClick();
    }
  });

  // Initialize recorder
  if (VoiceRecorder.isSupported()) {
    App.recorder = new VoiceRecorder();
    App.recorder.onDurationUpdate = (secs) => {
      el.recordTimer.textContent = formatDuration(secs);
    };
    App.recorder.onStop = (blob) => {
      // Upload the recorded audio.
      uploadVoice(blob);
    };
    App.recorder.onError = (err) => {
      showError(t.recordError, t.recordErrorEn);
      setState("idle");
    };
  } else {
    // Disable mic button, show unsupported note.
    el.micButton.disabled = true;
    el.micLabel.textContent = t.micUnsupported;
    el.micLabelEn.textContent = t.micUnsupportedEn;
    el.micButton.classList.add("mic-unsupported");
  }

  // Register service worker for PWA.
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/service-worker.js", { scope: "/" }).catch(() => {
      // SW registration failure is non-fatal.
    });
  }

  // Online/offline indicator events.
  window.addEventListener("online", () => updateOnlineStatus());
  window.addEventListener("offline", () => updateOnlineStatus());

  // Initial data load.
  updateOnlineStatus();
  await refreshAll();
}

function isTypingTarget(target) {
  if (!target) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || target.isContentEditable;
}

function formatDuration(secs) {
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

// ---- State machine -------------------------------------------------------

function setState(newState) {
  App.state = newState;
  document.body.dataset.state = newState;

  if (el.globalVoiceBtn) {
    if (newState === "recording") {
      el.globalVoiceBtn.classList.add("listening");
    } else {
      el.globalVoiceBtn.classList.remove("listening");
    }
    el.globalVoiceBtn.dataset.listening = newState === "recording" ? "true" : "false";
  }
  if (el.btnCancelRecording) {
    el.btnCancelRecording.hidden = newState !== "recording";
  }
  if (el.voiceProcessingIndicator) {
    el.voiceProcessingIndicator.hidden = newState !== "processing";
  }
  if (el.voiceErrorBox && (newState === "recording" || newState === "processing")) {
    el.voiceErrorBox.hidden = true;
  }

  // Mic button labels.
  switch (newState) {
    case "recording":
      el.micLabel.textContent = t.listening;
      el.micLabelEn.textContent = t.listeningEn;
      el.micButton.classList.add("recording");
      el.recordTimer.classList.add("show");
      el.voiceHint.textContent = t.tapToStop;
      break;
    case "processing":
      el.micLabel.textContent = t.processing;
      el.micLabelEn.textContent = t.processingEn;
      el.micButton.classList.remove("recording");
      el.micButton.classList.add("processing");
      el.micButton.disabled = true;
      el.recordTimer.classList.remove("show");
      el.voiceHint.textContent = "";
      break;
    case "idle":
      el.micLabel.textContent = t.speak;
      el.micLabelEn.textContent = t.speakEn;
      el.micButton.classList.remove("recording", "processing");
      el.micButton.disabled = false;
      el.recordTimer.classList.remove("show");
      el.recordTimer.textContent = "00:00";
      el.voiceHint.textContent = t.tapToSpeak;
      break;
    default:
      // For confirmation/success/error states, mic returns to idle appearance.
      el.micButton.classList.remove("recording", "processing");
      el.micButton.disabled = false;
      el.recordTimer.classList.remove("show");
      el.voiceHint.textContent = t.tapToSpeak;
      el.micLabel.textContent = t.speak;
      el.micLabelEn.textContent = t.speakEn;
      break;
  }
}

// ---- Online/offline ------------------------------------------------------

function updateOnlineStatus() {
  const online = navigator.onLine;
  if (online) {
    el.statusDot.classList.remove("offline");
    el.statusDot.classList.add("online");
    el.statusText.textContent = L(t.online, "Online");
  } else {
    el.statusDot.classList.remove("online");
    el.statusDot.classList.add("offline");
    el.statusText.textContent = L(t.offline, "Offline");
  }
  App.serverOnline = online ? App.serverOnline : false;
}

// ---- Language switcher ---------------------------------------------------

function L(teText, enText) {
  return App.lang === "en" ? enText : teText;
}

function setLanguage(lang, { persist = true } = {}) {
  const nextLang = lang === "en" ? "en" : "te";
  App.lang = nextLang;
  if (document.documentElement) {
    if (!document.documentElement.dataset) document.documentElement.dataset = {};
    document.documentElement.dataset.lang = nextLang;
    document.documentElement.lang = nextLang;
  }
  if (persist) {
    try {
      globalThis.localStorage?.setItem?.("kvk_lang", nextLang);
    } catch {
      // Ignore storage errors in restricted/private contexts.
    }
  }
  if (el.langSwitcher) {
    const btns = el.langSwitcher.querySelectorAll?.("[data-lang-choice]") || [];
    btns.forEach((btn) => {
      const isActive = btn.dataset.langChoice === nextLang;
      if (isActive) btn.classList.add("active");
      else btn.classList.remove("active");
    });
  }
  const textNodes = document.querySelectorAll?.("[data-te][data-en]") || [];
  textNodes.forEach((node) => {
    node.textContent = nextLang === "en" ? node.dataset.en : node.dataset.te;
  });
  const placeholderNodes =
    document.querySelectorAll?.("[data-placeholder-te][data-placeholder-en]") || [];
  placeholderNodes.forEach((node) => {
    node.placeholder =
      nextLang === "en" ? node.dataset.placeholderEn : node.dataset.placeholderTe;
  });
  if (el.dateLabel) {
    el.dateLabel.textContent =
      nextLang === "en"
        ? new Date().toLocaleDateString("en-IN", {
            weekday: "short",
            day: "numeric",
            month: "short",
            year: "numeric",
          })
        : formatDateTe(new Date());
  }
  updateOnlineStatus();
  updateVoiceContextUi();
  if (el.customerList && Array.isArray(App.customers) && App.customers.length > 0) {
    renderCustomers(App.customers);
  }
  if (el.reminderList && Array.isArray(App.reminders) && App.reminders.length > 0) {
    renderReminders(App.reminders);
  }
  if (el.orderList && Array.isArray(App.orders) && App.orders.length > 0) {
    renderOrders(App.orders);
  }
  updateOrdClearSelectedBtn();
  if (App.currentLedger && App.view === "ledger") {
    renderLedger(App.currentLedger, App.ledgerCustomerName);
  }
}

// ---- AppShell navigation & GlobalVoicePanel ------------------------------

const PAGE_CONTEXT_META = {
  dashboard: {
    pillTe: "సందర్భం: డాష్‌బోర్డ్",
    pillEn: "Context: Dashboard",
    hintTe: "ఉదా: ఈరోజు సారాంశం చెప్పు",
    hintEn: "e.g. Today's summary cheppu",
  },
  credit: {
    pillTe: "సందర్భం: అప్పు / ఖాతా",
    pillEn: "Context: Credit",
    hintTe: "ఉదా: రాముకి 500 అప్పు రాయి",
    hintEn: "e.g. Add 500 credit to Ramesh",
  },
  stock: {
    pillTe: "సందర్భం: సరుకు / కొనుగోలు",
    pillEn: "Context: Stock",
    hintTe: "ఉదా: ఆయిల్ కొనుగోలు జాబితాలో చేర్చు",
    hintEn: "e.g. Add oil to purchase list",
  },
  orders: {
    pillTe: "సందర్భం: ఆర్డర్లు",
    pillEn: "Context: Orders",
    hintTe: "ఉదా: రేపు లక్ష్మికి కేక్ ఆర్డర్ రాయి",
    hintEn: "e.g. Note cake order for Lakshmi tomorrow",
  },
};

function updateVoiceContextUi() {
  const meta = PAGE_CONTEXT_META[App.activePage] || PAGE_CONTEXT_META.dashboard;
  if (el.voiceContextPill) {
    el.voiceContextPill.textContent = L(meta.pillTe, meta.pillEn);
  }
  if (el.voiceHint && App.state === "idle") {
    el.voiceHint.textContent = L(meta.hintTe, meta.hintEn);
  }
}

function navigateToPage(page) {
  const targetPage = PAGE_CONTEXT_META[page] ? page : "dashboard";
  App.activePage = targetPage;

  if (App.view === "ledger") {
    showMainView();
  }

  const pageMap = {
    dashboard: el.pageDashboard,
    credit: el.pageCredit,
    stock: el.pageStock,
    orders: el.pageOrders,
  };
  Object.entries(pageMap).forEach(([key, section]) => {
    if (!section) return;
    const isActive = key === targetPage;
    section.hidden = !isActive;
    section.classList.toggle("active", isActive);
  });

  [el.bottomNav, el.sidebarNav].forEach((nav) => {
    if (!nav) return;
    const buttons = nav.querySelectorAll?.("[data-nav-page]") || [];
    buttons.forEach((btn) => {
      const isActive = btn.dataset.navPage === targetPage;
      btn.classList.toggle("active", isActive);
      if (isActive) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    });
  });

  updateVoiceContextUi();
}

function openVoicePanel({ startListening = false } = {}) {
  App.voicePanelOpen = true;
  if (el.voicePanel) el.voicePanel.hidden = false;
  if (el.voicePanelBackdrop) el.voicePanelBackdrop.hidden = false;
  if (el.globalVoiceBtn) {
    el.globalVoiceBtn.setAttribute("aria-expanded", "true");
  }
  updateVoiceContextUi();
  if (startListening && App.state === "idle" && !App.isSubmitting) {
    onMicClick();
  }
}

function closeVoicePanel() {
  if (App.state === "recording") {
    onCancelRecording();
  }
  App.voicePanelOpen = false;
  if (el.voicePanel) el.voicePanel.hidden = true;
  if (el.voicePanelBackdrop) el.voicePanelBackdrop.hidden = true;
  if (el.globalVoiceBtn) {
    el.globalVoiceBtn.setAttribute("aria-expanded", "false");
  }
}

function onGlobalVoiceClick() {
  if (App.state === "recording") {
    onMicClick();
    return;
  }
  if (!App.voicePanelOpen) {
    openVoicePanel({ startListening: Boolean(App.recorder) });
    return;
  }
  onMicClick();
}

function onCancelRecording() {
  if (App.recorder && typeof App.recorder.cancel === "function") {
    App.recorder.cancel();
  } else if (App.recorder && App.state === "recording") {
    App.ignoreNextStop = true;
    App.recorder.stop();
  }
  setState("idle");
}

// ---- Voice recording -----------------------------------------------------

async function onMicClick() {
  if (App.state === "recording") {
    // Stop recording → triggers upload via onStop callback.
    App.recorder.stop();
    setState("processing");
    return;
  }
  if (App.state === "processing" || App.isSubmitting) return;
  if (!App.recorder) {
    showError(t.micUnsupported, t.micUnsupportedEn);
    return;
  }
  // Keep any active confirmation card visible while speaking a decision (avunu/vaddu).
  if (!App.pendingId) {
    hideConfirmCard();
  }
  hideToast();
  hideTranscript();

  try {
    await App.recorder.start();
    setState("recording");
  } catch (err) {
    handleMicError(err);
  }
}

function handleMicError(err) {
  const msg = err && err.message;
  if (msg === "PERMISSION_DENIED") {
    showError(t.micDenied, t.micDeniedEn);
  } else if (msg === "UNSUPPORTED") {
    showError(t.micUnsupported, t.micUnsupportedEn);
  } else {
    showError(t.recordError, t.recordErrorEn);
  }
  setState("idle");
}

async function uploadVoice(blob) {
  if (App.ignoreNextStop) {
    App.ignoreNextStop = false;
    setState("idle");
    return;
  }
  if (App.isSubmitting) return;
  App.isSubmitting = true;
  setState("processing");
  const pendingId = App.pendingId;
  try {
    const opts = {
      ...(pendingId ? { pendingId } : {}),
      ...(App.hasAppShell
        ? {
            activeSection: App.activePage,
            language: App.lang === "en" ? "en-IN" : "te-IN",
          }
        : {}),
    };
    const result = await postVoice(blob, opts);
    handleVoiceOrTextResult(result);
  } catch (err) {
    if (err.normalizedResponse?.transcript) {
      showTranscript(err.normalizedResponse.transcript);
    }
    if ([404, 409, 410].includes(err.status) && pendingId) {
      hideConfirmCard();
    }
    if (el.voiceErrorBox && el.voiceErrorText && App.voicePanelOpen) {
      el.voiceErrorText.textContent = err.detail || err.message || t.genericErrorEn;
      el.voiceErrorBox.hidden = false;
    }
    handleApiError(err);
  } finally {
    App.isSubmitting = false;
  }
}

// ---- Manual text input ---------------------------------------------------

async function onSendText() {
  const text = (el.textInput.value || "").trim();
  if (!text) {
    showError(t.emptyText, t.emptyTextEn);
    return;
  }
  if (App.isSubmitting) return;
  App.isSubmitting = true;
  el.btnSendText.disabled = true;
  el.sendSpinner.classList.add("show");
  const pendingId = App.pendingId;
  if (!pendingId) {
    hideConfirmCard();
  }
  hideToast();
  hideTranscript();
  setState("processing");
  try {
    const opts = {
      ...(pendingId ? { pendingId } : {}),
      ...(App.hasAppShell ? { activeSection: App.activePage } : {}),
    };
    const result = await postText(text, opts);
    handleVoiceOrTextResult(result);
    el.textInput.value = "";
  } catch (err) {
    if ([404, 409, 410].includes(err.status) && pendingId) {
      hideConfirmCard();
    }
    if (el.voiceErrorBox && el.voiceErrorText && App.voicePanelOpen) {
      el.voiceErrorText.textContent = err.detail || err.message || t.genericErrorEn;
      el.voiceErrorBox.hidden = false;
    }
    handleApiError(err);
  } finally {
    App.isSubmitting = false;
    el.btnSendText.disabled = false;
    el.sendSpinner.classList.remove("show");
  }
}

// ---- Shared result handler (voice & text) --------------------------------

function handleVoiceOrTextResult(result) {
  // Play reply audio if present.
  if (result.replyAudio) {
    playReplyAudio(result.replyAudio);
  }

  // Show transcript if present.
  if (result.transcript) {
    showTranscript(result.transcript);
  }

  switch (result.state) {
    case "customer_disambiguation":
      showCustomerDisambiguationCard(result);
      setState("customer_disambiguation");
      break;
    case "clarification":
      showClarificationCard(result);
      setState("clarification");
      break;
    case "transaction_confirmation":
      showTransactionCard(result);
      setState("transaction_confirmation");
      break;
    case "customer_creation_confirmation":
      showCustomerCreationCard(result);
      setState("customer_creation_confirmation");
      break;
    case "purchase_duplicate_confirmation":
      showPurchaseDuplicateCard(result);
      setState("clarification");
      refreshAll();
      break;
    case "success":
      hideConfirmCard();
      if (result.status === "voided") {
        showSuccess(t.undoSuccess, t.undoSuccessEn);
        if (App.view === "ledger" && App.ledgerCustomerId) {
          refreshSelectedLedger(App.ledgerCustomerId);
        }
      } else if (result.status === "cancelled") {
        showSuccess(t.canceled, t.canceledEn);
      } else {
        showSuccess(result.message || t.transactionSaved, t.transactionSavedEn);
      }
      refreshAll();
      break;
    case "error":
      if (result.status !== "unclear") {
        hideConfirmCard();
      }
      if (result.status === "nothing_to_undo") {
        showError(t.nothingToUndo, t.nothingToUndoEn);
      } else {
        showError(
          result.message || t.couldNotHear,
          result.message ? "" : t.couldNotHearEn,
        );
      }
      setState("error");
      setTimeout(() => setState("idle"), 3000);
      break;
    default:
      hideConfirmCard();
      showError(result.message || t.couldNotHear, t.couldNotHearEn);
      setState("error");
      setTimeout(() => setState("idle"), 3000);
  }
}

// ---- Audio playback ------------------------------------------------------

let currentAudioEl = null;

function playReplyAudio(replyAudio) {
  // Clean up previous audio.
  if (App.lastAudioObjectUrl && App.lastAudioRevoke) {
    URL.revokeObjectURL(App.lastAudioObjectUrl);
    App.lastAudioObjectUrl = null;
    App.lastAudioRevoke = false;
  }
  if (currentAudioEl) {
    currentAudioEl.pause();
    currentAudioEl = null;
  }

  const playable = makePlayableAudio(replyAudio);
  if (!playable) return;
  App.lastAudioObjectUrl = playable.url;
  App.lastAudioRevoke = playable.revoke;

  const audio = new Audio(playable.url);
  currentAudioEl = audio;
  audio.play().catch(() => {
    // Autoplay may be blocked until user interaction; ignore silently.
    // The user will have tapped a button, so this is rare.
  });
}

// ---- Transaction confirmation card --------------------------------------

function setCorrectButtonVisible(visible) {
  if (el.btnCorrect) {
    el.btnCorrect.hidden = !visible;
    el.btnCorrect.disabled = !visible;
  }
  if (el.confirmButtons?.classList) {
    el.confirmButtons.classList.toggle("has-correct", Boolean(visible));
  }
}

function hidePendingEditPanel() {
  if (el.confirmEditPanel) {
    el.confirmEditPanel.hidden = true;
  }
  if (el.confirmEditError) {
    el.confirmEditError.textContent = "";
  }
}

async function openPendingEditPanel() {
  const pending = App.pendingConfirmation;
  if (!pending || pending.intent === "undo_last" || !el.confirmEditPanel) return;

  if (!App.customersLoaded) {
    try {
      App.customers = await getCustomers({ includeArchived: false });
      App.customersLoaded = true;
    } catch {
      // Fall back to already cached customers if fetch fails.
    }
  }

  if (el.confirmEditType) {
    el.confirmEditType.value = pending.txType === "payment" ? "payment" : "credit";
  }
  if (el.confirmEditCustomer) {
    const activeCustomers = (App.customers || []).filter((c) => c.is_active !== false);
    const hasCurrent = activeCustomers.some(
      (c) => String(c.id) === String(pending.customerId),
    );
    const options = activeCustomers.map(
      (c) =>
        `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`,
    );
    if (pending.customerId && !hasCurrent) {
      options.unshift(
        `<option value="${escapeHtml(pending.customerId)}">${escapeHtml(pending.customerName || "-")}</option>`,
      );
    }
    el.confirmEditCustomer.innerHTML = options.join("");
    if (pending.customerId) {
      el.confirmEditCustomer.value = String(pending.customerId);
    }
  }
  if (el.confirmEditAmount) {
    el.confirmEditAmount.value =
      pending.amount !== null && pending.amount !== undefined
        ? String(pending.amount)
        : "";
  }
  if (el.confirmEditDesc) {
    el.confirmEditDesc.value = pending.description || "";
  }
  if (el.confirmEditError) {
    el.confirmEditError.textContent = "";
  }
  el.confirmEditPanel.hidden = false;
}

async function onSavePendingCorrection() {
  const pendingId = App.pendingId;
  if (!pendingId || App.isConfirming) return;

  const transactionType = el.confirmEditType?.value || "credit";
  const customerId = el.confirmEditCustomer?.value;
  const amountRaw = (el.confirmEditAmount?.value || "").trim();
  const description = (el.confirmEditDesc?.value || "").trim();

  if (!customerId) {
    if (el.confirmEditError) {
      el.confirmEditError.textContent = "Customer is required.";
    }
    return;
  }
  if (!amountRaw || Number(amountRaw) <= 0 || Number.isNaN(Number(amountRaw))) {
    if (el.confirmEditError) {
      el.confirmEditError.textContent = "Enter a valid positive amount.";
    }
    return;
  }

  App.isConfirming = true;
  if (el.btnSaveCorrection) el.btnSaveCorrection.disabled = true;
  el.btnConfirm.disabled = true;
  el.btnCancel.disabled = true;
  if (el.btnCorrect) el.btnCorrect.disabled = true;
  el.confirmSpinner.classList.add("show");
  if (el.confirmEditError) el.confirmEditError.textContent = "";

  try {
    const updated = await patchPending(pendingId, {
      customerId,
      transactionType,
      amount: amountRaw,
      description,
    });
    hidePendingEditPanel();
    handleVoiceOrTextResult(updated);
  } catch (err) {
    if (err.status === 410 || err.status === 404 || err.status === 409) {
      if (err.status !== 409 || err?.responseData?.detail?.status !== "customer_archived") {
        hideConfirmCard();
      }
    }
    if (el.confirmEditError) {
      el.confirmEditError.textContent = err.message || t.correctErrorEn;
    }
    handleApiError(err, t.correctError, t.correctErrorEn);
  } finally {
    App.isConfirming = false;
    el.confirmSpinner.classList.remove("show");
    if (el.btnSaveCorrection) el.btnSaveCorrection.disabled = false;
    el.btnConfirm.disabled = false;
    el.btnCancel.disabled = false;
    if (el.btnCorrect && App.pendingConfirmation && App.pendingConfirmation.intent !== "undo_last") {
      el.btnCorrect.disabled = false;
    }
  }
}

function showTransactionCard(result) {
  el.confirmCard.classList.remove("confirm-card--clarify");
  el.confirmCard.classList.add("show");
  hidePendingEditPanel();
  const isUndo = result.intent === "undo_last";
  el.confirmTitle.textContent = isUndo ? t.undoAsk : t.confirmTransaction;
  el.confirmTitleEn.textContent = isUndo ? t.undoAskEn : t.confirmTransactionEn;
  el.confirmSpinner.classList.remove("show");
  el.btnConfirm.disabled = false;
  el.btnCancel.disabled = false;
  setCorrectButtonVisible(!isUndo);

  App.pendingConfirmation = isUndo
    ? null
    : {
        pendingId: result.pendingId || null,
        intent: result.intent || null,
        customerId: result.customerId || null,
        customerName: result.customerName || "",
        txType: result.txType || "credit",
        amount: result.amount,
        description: result.description || "",
      };

  const typeLabel = result.txType === "payment" ? t.payment : t.credit;
  const typeLabelEn = result.txType === "payment" ? t.paymentEn : t.creditEn;
  const typeClass = result.txType === "payment" ? "type-payment" : "type-credit";

  el.confirmBody.innerHTML = `
    <div class="confirm-row">
      <span class="confirm-label">${t.customer}</span>
      <span class="confirm-value">${escapeHtml(result.customerName || "-")}</span>
    </div>
    <div class="confirm-row">
      <span class="confirm-label">${t.type}</span>
      <span class="confirm-value ${typeClass}">${escapeHtml(typeLabel)} <small>(${escapeHtml(typeLabelEn)})</small></span>
    </div>
    <div class="confirm-row">
      <span class="confirm-label">${t.amount}</span>
      <span class="confirm-value amount-big">${formatRupees(result.amount)}</span>
    </div>
    ${result.items ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.items}</span>
      <span class="confirm-value">${escapeHtml(result.items)}</span>
    </div>` : ""}
    ${result.description ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.description}</span>
      <span class="confirm-value">${escapeHtml(result.description)}</span>
    </div>` : ""}
    ${result.transcript ? `
    <div class="confirm-row transcript-row">
      <span class="confirm-label">${t.transcriptLabel}</span>
      <span class="confirm-value transcript-value">${escapeHtml(result.transcript)}</span>
    </div>` : ""}
  `;

  // Store pending id for confirm/cancel and voice/text follow-ups.
  App.pendingId = result.pendingId || null;
  el.btnConfirm.dataset.pendingId = result.pendingId || "";
  el.btnCancel.dataset.pendingId = result.pendingId || "";
  delete el.btnConfirm.dataset.isCustomerCreation;
  delete el.btnCancel.dataset.isCustomerCreation;
}

function showClarificationCard(result) {
  el.confirmCard.classList.add("show", "confirm-card--clarify");
  hidePendingEditPanel();
  setCorrectButtonVisible(false);
  App.pendingConfirmation = null;
  el.confirmTitle.textContent = t.clarifyTitle;
  el.confirmTitleEn.textContent = t.clarifyTitleEn;
  el.confirmSpinner.classList.remove("show");
  el.btnConfirm.disabled = true;
  el.btnCancel.disabled = false;

  const isUndo = result.intent === "undo_last";
  const isCustomer =
    isUndo ||
    result.missingField === "customer" ||
    /which customer/i.test(result.message || "");
  const askTe = isUndo
    ? t.clarifyUndoCustomerAsk
    : isCustomer
      ? t.clarifyCustomerAsk
      : t.clarifyAmountAsk;
  const askEn = isUndo
    ? t.clarifyUndoCustomerAskEn
    : isCustomer
      ? t.clarifyCustomerAskEn
      : t.clarifyAmountAskEn;
  const placeholder = isCustomer
    ? t.clarifyCustomerPlaceholder
    : t.clarifyAmountPlaceholder;
  const typeLabel = result.txType === "payment" ? t.payment : t.credit;
  const typeLabelEn = result.txType === "payment" ? t.paymentEn : t.creditEn;
  const typeClass = result.txType === "payment" ? "type-payment" : "type-credit";

  el.confirmBody.innerHTML = `
    <div class="clarify-prompt">
      <p class="te-large">${escapeHtml(askTe)}</p>
      <p class="en-sub">${escapeHtml(askEn)}</p>
    </div>
    ${result.customerName ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.customer}</span>
      <span class="confirm-value">${escapeHtml(result.customerName)}</span>
    </div>` : ""}
    ${result.txType ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.type}</span>
      <span class="confirm-value ${typeClass}">${escapeHtml(typeLabel)} <small>(${escapeHtml(typeLabelEn)})</small></span>
    </div>` : ""}
    ${result.amount > 0 ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.amount}</span>
      <span class="confirm-value amount-big">${formatRupees(result.amount)}</span>
    </div>` : ""}
    ${result.items ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.items}</span>
      <span class="confirm-value">${escapeHtml(result.items)}</span>
    </div>` : ""}
    <div class="clarify-row">
      <input
        id="clarify-input"
        class="text-input"
        type="text"
        placeholder="${escapeHtml(placeholder)}"
        autocomplete="off"
      />
      <button id="btn-clarify-send" class="btn btn-send" type="button">
        ${t.clarifySubmit}
        <span class="btn-en">${t.clarifySubmitEn}</span>
      </button>
    </div>
  `;

  App.pendingId = result.pendingId || null;
  el.btnConfirm.dataset.pendingId = "";
  el.btnCancel.dataset.pendingId = result.pendingId || "";
  delete el.btnConfirm.dataset.isCustomerCreation;
  delete el.btnCancel.dataset.isCustomerCreation;

  const clarifyInput = document.getElementById("clarify-input");
  const clarifySendBtn = document.getElementById("btn-clarify-send");
  const submitClarification = async () => {
    const val = (clarifyInput?.value || "").trim();
    if (!val) {
      showError(t.emptyClarification, t.emptyClarificationEn);
      return;
    }
    if (App.isSubmitting || !App.pendingId) return;
    App.isSubmitting = true;
    if (clarifySendBtn) clarifySendBtn.disabled = true;
    el.confirmSpinner.classList.add("show");
    const pendingId = App.pendingId;
    try {
      const next = await postText(val, { pendingId });
      handleVoiceOrTextResult(next);
    } catch (err) {
      if ([404, 409, 410].includes(err.status)) {
        hideConfirmCard();
      }
      handleApiError(err);
    } finally {
      App.isSubmitting = false;
      if (clarifySendBtn) clarifySendBtn.disabled = false;
      el.confirmSpinner.classList.remove("show");
    }
  };

  if (clarifySendBtn) {
    clarifySendBtn.addEventListener("click", submitClarification);
  }
  if (clarifyInput) {
    clarifyInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") submitClarification();
    });
  }
}

function showCustomerDisambiguationCard(result) {
  el.confirmCard.classList.add("show", "confirm-card--clarify");
  hidePendingEditPanel();
  setCorrectButtonVisible(false);
  App.pendingConfirmation = null;
  el.confirmTitle.textContent = t.disambiguateTitle;
  el.confirmTitleEn.textContent = t.disambiguateTitleEn;
  el.confirmSpinner.classList.remove("show");
  el.btnConfirm.disabled = true;
  el.btnCancel.disabled = !result.pendingId;

  const isUndo = result.intent === "undo_last";
  const typeLabel = result.txType === "payment" ? t.payment : t.credit;
  const typeLabelEn = result.txType === "payment" ? t.paymentEn : t.creditEn;
  const typeClass = result.txType === "payment" ? "type-payment" : "type-credit";
  const matches = Array.isArray(result.matches) ? result.matches : [];

  el.confirmBody.innerHTML = `
    <div class="clarify-prompt">
      <p class="te-large">${escapeHtml(t.disambiguateAsk)}</p>
      <p class="en-sub">${escapeHtml(t.disambiguateAskEn)}</p>
    </div>
    ${isUndo ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.undo}</span>
      <span class="confirm-value">${escapeHtml(t.undoAsk)}</span>
    </div>` : ""}
    ${result.txType ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.type}</span>
      <span class="confirm-value ${typeClass}">${escapeHtml(typeLabel)} <small>(${escapeHtml(typeLabelEn)})</small></span>
    </div>` : ""}
    ${result.amount > 0 ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.amount}</span>
      <span class="confirm-value amount-big">${formatRupees(result.amount)}</span>
    </div>` : ""}
    ${result.items ? `
    <div class="confirm-row">
      <span class="confirm-label">${t.items}</span>
      <span class="confirm-value">${escapeHtml(result.items)}</span>
    </div>` : ""}
    <div id="candidate-list" class="candidate-list" role="group" aria-label="${escapeHtml(t.disambiguateTitleEn)}">
      ${matches
        .map(
          (m) => `
          <button
            class="candidate-btn"
            type="button"
            data-customer-id="${escapeHtml(m.customer_id)}"
            data-customer-name="${escapeHtml(m.customer_name || "")}"
          >
            <span class="candidate-name">${escapeHtml(m.customer_name || "")}</span>
          </button>
        `,
        )
        .join("")}
    </div>
  `;

  App.pendingId = result.pendingId || null;
  el.btnConfirm.dataset.pendingId = "";
  el.btnCancel.dataset.pendingId = result.pendingId || "";
  delete el.btnConfirm.dataset.isCustomerCreation;
  delete el.btnCancel.dataset.isCustomerCreation;

  const candidateButtons = el.confirmBody.querySelectorAll(".candidate-btn");
  candidateButtons.forEach((btn) => {
    btn.addEventListener("click", async () => {
      const customerId = btn.dataset.customerId;
      const customerName = btn.dataset.customerName || "";
      if (!customerId) return;

      if (!App.pendingId) {
        hideConfirmCard();
        openLedger(customerId, customerName);
        return;
      }

      if (App.isSubmitting) return;
      App.isSubmitting = true;
      candidateButtons.forEach((b) => {
        b.disabled = true;
      });
      el.btnCancel.disabled = true;
      el.confirmSpinner.classList.add("show");

      const pendingId = App.pendingId;
      try {
        const next = await postSelectPendingCustomer(pendingId, customerId);
        handleVoiceOrTextResult(next);
      } catch (err) {
        const detailStatus = err?.responseData?.detail?.status;
        if (err.status === 410 || detailStatus === "expired") {
          hideConfirmCard();
          showError(t.pendingExpired, t.pendingExpiredEn);
          setState("idle");
        } else if (err.status === 409 && detailStatus === "nothing_to_undo") {
          showError(t.nothingToUndo, t.nothingToUndoEn);
          setState("customer_disambiguation");
        } else if (err.status === 404 || err.status === 409) {
          hideConfirmCard();
          handleApiError(err, t.disambiguateSelectError, t.disambiguateSelectErrorEn);
        } else {
          handleApiError(err, t.disambiguateSelectError, t.disambiguateSelectErrorEn);
          setState("customer_disambiguation");
        }
      } finally {
        App.isSubmitting = false;
        el.confirmSpinner.classList.remove("show");
        if (App.pendingId) {
          candidateButtons.forEach((b) => {
            b.disabled = false;
          });
          el.btnCancel.disabled = false;
        }
      }
    });
  });
}

function showCustomerCreationCard(result) {
  el.confirmCard.classList.remove("confirm-card--clarify");
  el.confirmCard.classList.add("show");
  hidePendingEditPanel();
  setCorrectButtonVisible(false);
  App.pendingConfirmation = null;
  el.confirmTitle.textContent = "";
  el.confirmTitleEn.textContent = "";
  el.confirmSpinner.classList.remove("show");
  el.btnConfirm.disabled = false;
  el.btnCancel.disabled = false;

  const name = result.customerName || "";
  el.confirmBody.innerHTML = `
    <div class="customer-create-msg">
      <p class="te-large">"${escapeHtml(name)}" ${t.customerMissingPrefix}</p>
      <p class="en-sub">${escapeHtml(name)} ${t.customerMissingPrefixEn}</p>
      <p class="te-large ask">${t.createCustomerAsk}</p>
      <p class="en-sub">${t.createCustomerAskEn}</p>
    </div>
  `;

  // For customer creation, "confirm" creates the customer.
  App.pendingId = result.pendingId || null;
  el.btnConfirm.dataset.pendingId = result.pendingId || "";
  el.btnConfirm.dataset.isCustomerCreation = "true";
  el.btnCancel.dataset.pendingId = result.pendingId || "";
  el.btnCancel.dataset.isCustomerCreation = "true";
}

function showPurchaseDuplicateCard(result) {
  el.confirmCard.classList.add("show", "confirm-card--clarify");
  hidePendingEditPanel();
  setCorrectButtonVisible(false);
  App.pendingConfirmation = null;
  App.pendingId = null;
  el.confirmTitle.textContent = t.purchaseDuplicateTitle;
  el.confirmTitleEn.textContent = t.purchaseDuplicateTitleEn;
  el.confirmSpinner.classList.remove("show");
  el.btnConfirm.disabled = true;
  el.btnCancel.disabled = false;
  el.btnConfirm.dataset.pendingId = "";
  el.btnCancel.dataset.pendingId = "";

  const existing = (result.duplicates && result.duplicates[0]) || null;
  const proposed = (result.proposedItems && result.proposedItems[0]) || null;
  const existingMeta = existing
    ? [existing.item_name, [existing.quantity, existing.unit].filter(Boolean).join(" "), existing.reminder_date].filter(Boolean).join(" · ")
    : "";

  el.confirmBody.innerHTML = `
    <div class="clarify-prompt">
      <p class="te-large">${escapeHtml(result.message || t.purchaseDuplicateTitle)}</p>
      ${existingMeta ? `<p class="en-sub">${escapeHtml(existingMeta)}</p>` : ""}
    </div>
    <div class="similar-actions">
      ${existing ? `
      <button id="btn-voice-dup-update" class="btn-confirm btn-sm" type="button">
        ${escapeHtml(t.purchaseUpdateExisting)} · ${escapeHtml(t.purchaseUpdateExistingEn)}
      </button>` : ""}
      ${proposed ? `
      <button id="btn-voice-dup-add" class="btn-secondary btn-sm" type="button">
        ${escapeHtml(t.purchaseAddAnother)} · ${escapeHtml(t.purchaseAddAnotherEn)}
      </button>` : ""}
    </div>
  `;

  const updateBtn = el.confirmBody.querySelector("#btn-voice-dup-update");
  const addBtn = el.confirmBody.querySelector("#btn-voice-dup-add");
  if (updateBtn && existing && proposed) {
    updateBtn.addEventListener("click", async () => {
      updateBtn.disabled = true;
      try {
        const patch = {};
        if (proposed.quantity !== null && proposed.quantity !== undefined) patch.quantity = proposed.quantity;
        if (proposed.unit) patch.unit = proposed.unit;
        if (proposed.reminder_date) patch.reminder_date = proposed.reminder_date;
        if (proposed.notes) patch.notes = proposed.notes;
        await updateReminder(existing.id, Object.keys(patch).length ? patch : { item_name: existing.item_name });
        hideConfirmCard();
        showSuccess(t.purchaseItemUpdated, t.purchaseItemUpdatedEn);
        await loadReminders();
      } catch (err) {
        updateBtn.disabled = false;
        handleApiError(err);
      }
    });
  }
  if (addBtn && proposed) {
    addBtn.addEventListener("click", async () => {
      addBtn.disabled = true;
      try {
        await createReminder({
          itemName: proposed.item_name,
          quantity: proposed.quantity,
          unit: proposed.unit,
          reminderDate: proposed.reminder_date,
          notes: proposed.notes,
          confirmDuplicate: true,
        });
        hideConfirmCard();
        showSuccess(t.purchaseItemSaved, t.purchaseItemSavedEn);
        await loadReminders();
      } catch (err) {
        addBtn.disabled = false;
        handleApiError(err);
      }
    });
  }
}

function hideConfirmCard() {
  App.pendingId = null;
  App.pendingConfirmation = null;
  hidePendingEditPanel();
  setCorrectButtonVisible(false);
  el.confirmCard.classList.remove("show", "confirm-card--clarify");
  el.btnConfirm.dataset.pendingId = "";
  el.btnCancel.dataset.pendingId = "";
  delete el.btnConfirm.dataset.isCustomerCreation;
  delete el.btnCancel.dataset.isCustomerCreation;
}

// ---- Confirm / Cancel ----------------------------------------------------

async function onConfirm(isCustomerCreation) {
  const pendingId = el.btnConfirm.dataset.pendingId;
  if (!pendingId || App.isConfirming) return;
  App.isConfirming = true;
  el.btnConfirm.disabled = true;
  if (el.btnCorrect) el.btnCorrect.disabled = true;
  el.btnCancel.disabled = true;
  el.confirmSpinner.classList.add("show");

  try {
    const result = await postConfirm(pendingId);
    // Reset the customer-creation flag.
    delete el.btnConfirm.dataset.isCustomerCreation;

    // Play any new reply audio.
    if (result.replyAudio) playReplyAudio(result.replyAudio);

    if (result.state === "transaction_confirmation") {
      // After customer creation, backend returns a NEW pending transaction.
      // Show a fresh transaction confirmation card.
      showTransactionCard(result);
      setState("transaction_confirmation");
    } else if (result.state === "success") {
      hideConfirmCard();
      if (result.status === "voided") {
        showSuccess(t.undoSuccess, t.undoSuccessEn);
        if (App.view === "ledger" && App.ledgerCustomerId) {
          refreshSelectedLedger(App.ledgerCustomerId);
        }
      } else if (result.status === "cancelled") {
        showSuccess(t.canceled, t.canceledEn);
      } else {
        showSuccess(result.message || t.transactionSaved, t.transactionSavedEn);
      }
      refreshAll();
    } else if (result.state === "error") {
      showError(result.message || t.confirmError, t.confirmErrorEn);
    } else {
      showError(result.message || t.confirmError, t.confirmErrorEn);
      setState("error");
    }
  } catch (err) {
    handleApiError(err, t.confirmError, t.confirmErrorEn);
  } finally {
    App.isConfirming = false;
    el.confirmSpinner.classList.remove("show");
    el.btnConfirm.disabled = false;
    if (el.btnCorrect && App.pendingConfirmation && App.pendingConfirmation.intent !== "undo_last") {
      el.btnCorrect.disabled = false;
    }
    el.btnCancel.disabled = false;
  }
}

async function onCancel() {
  const pendingId = el.btnCancel.dataset.pendingId;
  if (!pendingId || App.isConfirming) return;
  App.isConfirming = true;
  el.btnConfirm.disabled = true;
  if (el.btnCorrect) el.btnCorrect.disabled = true;
  el.btnCancel.disabled = true;
  el.confirmSpinner.classList.add("show");

  try {
    const result = await postCancel(pendingId);
    if (result && result.state === "success") {
      hideConfirmCard();
      showSuccess(result.message || t.canceled, t.canceledEn);
      setState("idle");
    } else {
      showError(result.message || t.cancelError, t.cancelErrorEn);
      setState("error");
    }
  } catch (err) {
    const detailStatus = err?.responseData?.detail?.status;
    if (err.status === 410 || detailStatus === "expired") {
      hideConfirmCard();
      showError(t.pendingExpired, t.pendingExpiredEn);
      setState("idle");
    } else if (detailStatus === "already_cancelled") {
      hideConfirmCard();
      showError(t.alreadyCanceled, t.alreadyCanceledEn);
      setState("idle");
    } else if (detailStatus === "already_confirmed") {
      hideConfirmCard();
      showError(t.alreadyConfirmed, t.alreadyConfirmedEn);
      setState("idle");
    } else if (err.status === 404 || err.status === 409) {
      hideConfirmCard();
      handleApiError(err, t.cancelError, t.cancelErrorEn);
    } else {
      handleApiError(err, t.cancelError, t.cancelErrorEn);
    }
  } finally {
    App.isConfirming = false;
    el.confirmSpinner.classList.remove("show");
    if (App.pendingId) {
      el.btnConfirm.disabled = false;
      if (el.btnCorrect && App.pendingConfirmation && App.pendingConfirmation.intent !== "undo_last") {
        el.btnCorrect.disabled = false;
      }
      el.btnCancel.disabled = false;
    }
  }
}

// ---- Undo ----------------------------------------------------------------

function onUndoClick() {
  if (!App.ledgerCustomerId) {
    showError(t.selectCustomerForUndo, t.selectCustomerForUndoEn);
    return;
  }
  el.modal.classList.add("show");
  el.modalTitle.textContent = `${App.ledgerCustomerName}: ${t.undoAsk}`;
  el.modalTitleEn.textContent = `${t.undoAskEn} (${App.ledgerCustomerName})`;
  el.modalYes.disabled = false;
  el.modalNo.disabled = false;
  el.modalSpinner.classList.remove("show");
}

function hideModal() {
  el.modal.classList.remove("show");
}

async function onUndoConfirm() {
  if (App.isUndoing) return;
  const customerId = App.ledgerCustomerId;
  if (!customerId) {
    hideModal();
    showError(t.selectCustomerForUndo, t.selectCustomerForUndoEn);
    return;
  }
  App.isUndoing = true;
  el.modalYes.disabled = true;
  el.modalNo.disabled = true;
  el.modalSpinner.classList.add("show");
  try {
    const result = await postUndo(customerId, {
      expectedTransactionId: App.latestActiveTxId,
    });
    hideModal();
    if (!isUndoSuccessful(result)) {
      showError(t.undoError, t.undoErrorEn);
      return;
    }
    showSuccess(t.undoSuccess, t.undoSuccessEn);
    await Promise.all([loadSummary(), loadCustomers(), refreshSelectedLedger(customerId)]);
  } catch (err) {
    hideModal();
    if (err.status === 409 && /no non-voided transactions/i.test(err.debugDetail || "")) {
      showError(t.nothingToUndo, t.nothingToUndoEn);
    } else {
      handleApiError(err, t.undoError, t.undoErrorEn);
    }
  } finally {
    App.isUndoing = false;
    el.modalSpinner.classList.remove("show");
    el.modalYes.disabled = false;
    el.modalNo.disabled = false;
  }
}

// ---- Today's summary -----------------------------------------------------

async function loadSummary() {
  try {
    const s = await getTodaySummary();
    el.creditToday.textContent = s.creditToday === null ? t.unavailable : formatRupees(s.creditToday);
    el.paymentsToday.textContent = s.paymentsToday === null ? t.unavailable : formatRupees(s.paymentsToday);
    el.transactionCount.textContent = s.transactionCount === null ? t.unavailable : String(s.transactionCount);
    el.summaryError.classList.remove("show");
    App.serverOnline = true;
    updateOnlineStatus();
  } catch (err) {
    el.summaryError.classList.add("show");
    App.serverOnline = false;
    updateOnlineStatus();
  }
}

// ---- Customers -----------------------------------------------------------

async function loadCustomers() {
  try {
    const list = await getCustomers({ includeArchived: App.includeArchived });
    App.customers = list;
    App.customersLoaded = true;
    const activeSearch = el.customerSearch && (el.customerSearch.value || "").trim();
    if (activeSearch) {
      onCustomerSearch();
    } else {
      renderCustomers(list);
    }
    el.customersError.classList.remove("show");
  } catch (err) {
    el.customersError.classList.add("show");
  }
}

function renderCustomers(list) {
  // The backend's ID-ascending order is retained when list balances are unavailable.
  const sorted = sortCustomersByBalance(list);

  el.customersCount.textContent = sorted.length;

  if (sorted.length === 0) {
    el.customerList.innerHTML = `<p class="empty-state">${escapeHtml(L(t.noCustomers, t.noCustomersEn))}</p>`;
    return;
  }

  el.customerList.innerHTML = sorted
    .map((c) => {
      const bal = c.balance;
      const balClass = bal === null ? "balance-unavailable"
        : bal > 0 ? "has-dues" : bal < 0 ? "has-credit" : "zero-dues";
      const balText = bal === null ? t.unavailable : bal === 0 ? L(t.noDues, "No dues") : formatRupees(bal);
      const archivedTag = c.isActive === false
        ? `<span class="customer-archived-badge">${escapeHtml(L(t.archivedBadge, "Archived"))}</span>`
        : "";
      const phoneMeta = c.phone
        ? `<span class="customer-meta">${escapeHtml(c.phone)}</span>`
        : "";
      return `
        <button class="customer-card" data-customer-id="${escapeHtml(c.id)}" data-customer-name="${escapeHtml(c.name)}" type="button">
          <div class="customer-card-main">
            <span class="customer-name">${escapeHtml(c.name)} ${archivedTag}</span>
            ${phoneMeta}
          </div>
          <span class="customer-balance ${balClass}">${escapeHtml(balText)}</span>
        </button>
      `;
    })
    .join("");

  // Wire clicks.
  el.customerList.querySelectorAll(".customer-card").forEach((card) => {
    card.addEventListener("click", () => {
      const id = card.dataset.customerId;
      const fallback = card.dataset.customerName || card.querySelector(".customer-name").textContent;
      openLedger(id, fallback);
    });
  });
}

function onCustomerSearch() {
  const q = (el.customerSearch.value || "").trim().toLowerCase();
  if (!q) {
    renderCustomers(App.customers);
    return;
  }
  const filtered = App.customers.filter((c) =>
    (c.name || "").toLowerCase().includes(q)
    || (c.phone || "").toLowerCase().includes(q)
    || (c.notes || "").toLowerCase().includes(q),
  );
  if (filtered.length === 0) {
    el.customerList.innerHTML = `<p class="empty-state">${t.noMatch}<br><small>${t.noMatchEn}</small></p>`;
  } else {
    renderCustomers(filtered);
  }
}

function openCustomerModal(customer) {
  if (!el.customerModal) return;
  App.editingCustomerId = customer ? customer.id : null;
  const isEdit = Boolean(customer);
  if (el.customerModalTitle) {
    el.customerModalTitle.textContent = isEdit ? t.editCustomer : t.addCustomer;
  }
  if (el.customerModalTitleEn) {
    el.customerModalTitleEn.textContent = isEdit ? t.editCustomerEn : t.addCustomerEn;
  }
  if (el.custNameInput) el.custNameInput.value = customer ? customer.name || "" : "";
  if (el.custPhoneInput) el.custPhoneInput.value = customer ? customer.phone || "" : "";
  if (el.custNotesInput) el.custNotesInput.value = customer ? customer.notes || "" : "";
  clearCustomerModalFeedback();
  el.customerModal.classList.add("show");
}

function closeCustomerModal() {
  if (!el.customerModal) return;
  el.customerModal.classList.remove("show");
  App.editingCustomerId = null;
  clearCustomerModalFeedback();
}

function clearCustomerModalFeedback() {
  if (el.custFormError) {
    el.custFormError.textContent = "";
    el.custFormError.classList.remove("show");
  }
  if (el.custSimilarBox) {
    el.custSimilarBox.innerHTML = "";
    el.custSimilarBox.hidden = true;
  }
}

function renderSimilarCustomersWarning(similarCustomers, { allowConfirm = true, errorMessageTe = null, errorMessageEn = null } = {}) {
  if (!el.custSimilarBox) return;
  const heading = errorMessageTe
    ? `<p><strong>${escapeHtml(errorMessageTe)}</strong><br><small>${escapeHtml(errorMessageEn || "")}</small></p>`
    : `<p><strong>${escapeHtml(t.similarCustomersWarning)}</strong><br><small>${escapeHtml(t.similarCustomersWarningEn)}</small></p>`;
  const rows = (similarCustomers || [])
    .map((m) => {
      const cid = m.customer_id || m.id;
      const cname = m.customer_name || m.name || "";
      const cphone = m.phone ? ` · ${escapeHtml(m.phone)}` : "";
      return `
        <div class="similar-candidate-row">
          <span>${escapeHtml(cname)}${cphone}</span>
          <button type="button" class="btn-detail-action btn-view-existing" data-customer-id="${escapeHtml(cid)}" data-customer-name="${escapeHtml(cname)}">
            ${escapeHtml(t.viewExisting)} · ${escapeHtml(t.viewExistingEn)}
          </button>
        </div>
      `;
    })
    .join("");
  const forceBtn = allowConfirm
    ? `<button type="button" id="btn-confirm-similar-customer" class="btn-similar-confirm">${escapeHtml(t.createAnyway)} · ${escapeHtml(t.createAnywayEn)}</button>`
    : "";
  el.custSimilarBox.innerHTML = `${heading}${rows}${forceBtn}`;
  el.custSimilarBox.hidden = false;

  el.custSimilarBox.querySelectorAll(".btn-view-existing").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.dataset.customerId;
      const targetName = btn.dataset.customerName || "";
      closeCustomerModal();
      openLedger(targetId, targetName);
    });
  });
  const confirmBtn = el.custSimilarBox.querySelector("#btn-confirm-similar-customer");
  if (confirmBtn) {
    confirmBtn.addEventListener("click", () => onSaveCustomer(true));
  }
}

async function onSaveCustomer(confirmSimilar = false) {
  if (App.isSavingCustomer) return;
  const name = (el.custNameInput && el.custNameInput.value || "").trim();
  const phone = (el.custPhoneInput && el.custPhoneInput.value || "").trim();
  const notes = (el.custNotesInput && el.custNotesInput.value || "").trim();
  clearCustomerModalFeedback();

  if (!name) {
    if (el.custFormError) {
      el.custFormError.textContent = `${t.customerNameRequired} · ${t.customerNameRequiredEn}`;
      el.custFormError.classList.add("show");
    }
    return;
  }

  App.isSavingCustomer = true;
  if (el.btnSaveCustomer) el.btnSaveCustomer.disabled = true;
  try {
    if (App.editingCustomerId) {
      const updated = await updateCustomer(App.editingCustomerId, {
        name,
        phone,
        notes,
        confirmSimilar,
      });
      App.currentCustomer = updated;
      closeCustomerModal();
      await loadCustomers();
      if (App.view === "ledger" && App.ledgerCustomerId === String(updated.id)) {
        renderCustomerDetails(updated);
      }
      showSuccess(t.customerUpdated, t.customerUpdatedEn);
    } else {
      const created = await createCustomer({
        name,
        phone,
        notes,
        confirmSimilar,
      });
      closeCustomerModal();
      await loadCustomers();
      showSuccess(t.customerSaved, t.customerSavedEn);
      if (created && created.customer) {
        App.currentCustomer = created.customer;
      }
    }
  } catch (err) {
    const detail = err?.responseData?.detail;
    if (detail && detail.status === "similar_customers_found") {
      renderSimilarCustomersWarning(detail.similar_customers || [], { allowConfirm: true });
      return;
    }
    if (detail && detail.status === "customer_exists") {
      if (el.custFormError) {
        el.custFormError.textContent = `${t.duplicateCustomerError} · ${t.duplicateCustomerErrorEn}`;
        el.custFormError.classList.add("show");
      }
      try {
        const dup = await checkCustomerDuplicate(name, App.editingCustomerId);
        if (dup && dup.exact_match) {
          renderSimilarCustomersWarning([dup.exact_match], {
            allowConfirm: false,
            errorMessageTe: t.duplicateCustomerError,
            errorMessageEn: t.duplicateCustomerErrorEn,
          });
        }
      } catch {
        // Ignore follow-up check error; inline duplicate error is already visible.
      }
      return;
    }
    if (el.custFormError) {
      el.custFormError.textContent = err?.detail || t.serverErrorEn;
      el.custFormError.classList.add("show");
    }
  } finally {
    App.isSavingCustomer = false;
    if (el.btnSaveCustomer) el.btnSaveCustomer.disabled = false;
  }
}

async function onToggleArchiveCustomer() {
  if (!App.currentCustomer) return;
  const targetActive = App.currentCustomer.isActive === false;
  try {
    const updated = await updateCustomer(App.currentCustomer.id, { isActive: targetActive });
    App.currentCustomer = updated;
    renderCustomerDetails(updated);
    await loadCustomers();
    if (targetActive) {
      showSuccess(t.customerReactivatedMsg, t.customerReactivatedMsgEn);
    } else {
      showSuccess(t.customerArchivedMsg, t.customerArchivedMsgEn);
    }
  } catch (err) {
    handleApiError(err, t.serverError, t.serverErrorEn);
  }
}

function renderCustomerDetails(customer) {
  if (!customer) return;
  if (el.ledgerName) el.ledgerName.textContent = customer.name || App.ledgerCustomerName || "";
  if (el.ledgerPhone) {
    el.ledgerPhone.textContent = customer.phone ? `${t.phoneLabel}: ${customer.phone}` : "";
  }
  if (el.ledgerNotes) {
    el.ledgerNotes.textContent = customer.notes ? `${t.notesLabel}: ${customer.notes}` : "";
  }
  const active = customer.isActive !== false;
  if (el.ledgerStatusBadge) {
    el.ledgerStatusBadge.hidden = active;
  }
  if (el.btnToggleArchive) {
    el.btnToggleArchive.textContent = active
      ? `${t.archiveCustomer} · ${t.archiveCustomerEn}`
      : `${t.reactivateCustomer} · ${t.reactivateCustomerEn}`;
  }
  if (el.btnAddCredit) {
    el.btnAddCredit.disabled = !active;
  }
  if (el.btnAddPayment) {
    el.btnAddPayment.disabled = !active;
  }
}

function openLedgerEntryModal(entryType = "credit") {
  if (!el.creditModal || !App.ledgerCustomerId) return;
  App.ledgerEntryType = entryType === "payment" ? "payment" : "credit";
  App.ledgerEntryIdempotencyKey =
    (typeof globalThis.crypto?.randomUUID === "function"
      ? globalThis.crypto.randomUUID()
      : `entry-${Date.now()}-${Math.random()}`);
  const isPayment = App.ledgerEntryType === "payment";
  if (el.creditModalTitle) {
    el.creditModalTitle.textContent = isPayment ? t.addPayment : t.addCredit;
  }
  if (el.creditModalTitleEn) {
    el.creditModalTitleEn.textContent = isPayment ? t.addPaymentEn : t.addCreditEn;
  }
  if (el.creditAmountInput) el.creditAmountInput.value = "";
  if (el.creditDescInput) el.creditDescInput.value = "";
  if (el.creditDateInput) {
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    el.creditDateInput.value = `${y}-${m}-${d}`;
  }
  if (el.creditFormError) {
    el.creditFormError.textContent = "";
    el.creditFormError.classList.remove("show");
  }
  if (el.btnSaveCredit) el.btnSaveCredit.disabled = false;
  el.creditModal.classList.add("show");
}

function closeCreditModal() {
  if (!el.creditModal) return;
  App.ledgerEntryIdempotencyKey = null;
  el.creditModal.classList.remove("show");
}

async function onSaveCreditEntry() {
  if (!App.ledgerCustomerId || App.isSavingLedgerEntry) return;
  const amount = (el.creditAmountInput && el.creditAmountInput.value || "").trim();
  const description = (el.creditDescInput && el.creditDescInput.value || "").trim();
  const transactionDate = (el.creditDateInput && el.creditDateInput.value || "").trim();
  if (el.creditFormError) {
    el.creditFormError.textContent = "";
    el.creditFormError.classList.remove("show");
  }
  if (!amount) {
    if (el.creditFormError) {
      el.creditFormError.textContent = `${t.creditAmountRequired} · ${t.creditAmountRequiredEn}`;
      el.creditFormError.classList.add("show");
    }
    return;
  }
  const isPayment = App.ledgerEntryType === "payment";
  App.isSavingLedgerEntry = true;
  if (el.btnSaveCredit) el.btnSaveCredit.disabled = true;
  try {
    const submitFn = isPayment ? addCustomerPayment : addCustomerCredit;
    await submitFn(App.ledgerCustomerId, {
      amount,
      description,
      transactionDate,
      idempotencyKey: App.ledgerEntryIdempotencyKey,
    });
    closeCreditModal();
    await Promise.all([
      loadSummary(),
      loadCustomers(),
      refreshSelectedLedger(App.ledgerCustomerId),
    ]);
    showSuccess(
      isPayment ? t.paymentSaved : t.creditSaved,
      isPayment ? t.paymentSavedEn : t.creditSavedEn,
    );
  } catch (err) {
    if (el.creditFormError) {
      el.creditFormError.textContent = err?.detail || (isPayment ? t.paymentSaveErrorEn : t.creditSaveErrorEn);
      el.creditFormError.classList.add("show");
    }
  } finally {
    App.isSavingLedgerEntry = false;
    if (el.btnSaveCredit) el.btnSaveCredit.disabled = false;
  }
}

// ---- Ledger --------------------------------------------------------------

async function openLedger(customerId, fallbackName) {
  App.view = "ledger";
  App.ledgerCustomerId = String(customerId);
  App.ledgerCustomerName = fallbackName || "";
  App.currentCustomer = App.customers.find((c) => String(c.id) === String(customerId)) || {
    id: String(customerId),
    name: fallbackName || "",
    phone: "",
    notes: "",
    isActive: true,
  };
  updateUndoAvailability();
  el.mainView.classList.remove("show");
  el.ledgerView.classList.add("show");
  el.ledgerName.textContent = fallbackName || "";
  renderCustomerDetails(App.currentCustomer);
  el.ledgerBalance.textContent = t.loading;
  el.ledgerList.innerHTML = `<p class="empty-state">${t.loading}<br><small>${t.loadingEn}</small></p>`;
  el.ledgerError.classList.remove("show");
  // Scroll ledger to top.
  el.ledgerView.scrollTop = 0;

  try {
    const [ledger, detail] = await Promise.all([
      getLedger(customerId),
      getCustomer(customerId).catch(() => null),
    ]);
    if (detail) {
      App.currentCustomer = detail;
      App.ledgerCustomerName = detail.name || App.ledgerCustomerName;
      updateUndoAvailability();
      renderCustomerDetails(detail);
    }
    renderLedger(ledger, fallbackName);
  } catch (err) {
    el.ledgerList.innerHTML = "";
    el.ledgerError.classList.add("show");
  }
}

function updateUndoAvailability() {
  if (!el.btnUndo) return;
  const selected = Boolean(App.ledgerCustomerId);
  el.btnUndo.disabled = !selected;
  if (el.undoHint) {
    el.undoHint.textContent = selected
      ? `${t.undoSelectedCustomer}: ${App.ledgerCustomerName}`
      : `${t.selectCustomerForUndo} · ${t.selectCustomerForUndoEn}`;
  }
}

async function refreshSelectedLedger(customerId) {
  try {
    const ledger = await getLedger(customerId);
    if (App.view === "ledger" && App.ledgerCustomerId === String(customerId)) {
      renderLedger(ledger, App.ledgerCustomerName);
    }
  } catch {
    if (App.view === "ledger" && App.ledgerCustomerId === String(customerId)) {
      el.ledgerError.classList.add("show");
    } else {
      showError(t.undoRefreshError, t.undoRefreshErrorEn);
    }
  }
}

function renderLedger(ledger, fallbackName) {
  App.currentLedger = ledger;
  const name = ledger.customerName || fallbackName || "";
  el.ledgerName.textContent = name;
  const bal = ledger.balance;
  const balClass = bal === null ? "balance-unavailable"
    : bal > 0 ? "has-dues" : bal < 0 ? "has-credit" : "zero-dues";
  el.ledgerBalance.textContent = bal === null ? t.unavailable : bal === 0 ? L(t.noDues, "No dues") : formatRupees(bal);
  el.ledgerBalance.className = `ledger-balance-value ${balClass}`;

  const entries = ledger.entries || [];
  const activeEntries = entries.filter((e) => !e.isVoided);
  App.latestActiveTxId = activeEntries.length > 0 ? activeEntries[activeEntries.length - 1].id : null;
  if (el.btnLedgerUndo) {
    el.btnLedgerUndo.disabled = activeEntries.length === 0;
  }
  if (entries.length === 0) {
    el.ledgerList.innerHTML = `<p class="empty-state">${escapeHtml(L(t.noTransactions, t.noTransactionsEn))}</p>`;
    return;
  }

  el.ledgerList.innerHTML = entries
    .map((e) => {
      const isCredit = e.type === "credit";
      const typeLabel = L(isCredit ? t.credit : t.payment, isCredit ? t.creditEn : t.paymentEn);
      const sign = isCredit ? "+" : "-";
      const entryClass = ledgerEntryClass(e);
      const dateStr = formatDateShortTe(e.date);
      const voidAudit = e.isVoided && (e.voidReason || e.voidedAt)
        ? `<div class="entry-date">${escapeHtml(L(t.voided, t.voidedEn))}: ${escapeHtml(e.voidReason || "")}${e.voidedAt ? ` (${escapeHtml(formatDateShortTe(e.voidedAt))})` : ""}</div>`
        : "";
      return `
        <div class="${entryClass}"${e.isVoided ? ' aria-label="' + escapeHtml(L(t.voided, t.voidedEn)) + '"' : ""}>
          <div class="entry-top">
            <span class="entry-type">${escapeHtml(typeLabel)}${e.isVoided ? ` <span class="entry-voided-label">${escapeHtml(L(t.voided, t.voidedEn))}</span>` : ""}</span>
            <span class="entry-amount">${sign}${formatRupees(e.amount).replace("-", "")}</span>
          </div>
          ${e.description ? `<div class="entry-desc">${escapeHtml(e.description)}</div>` : ""}
          ${dateStr ? `<div class="entry-date">${escapeHtml(dateStr)}</div>` : ""}
          ${voidAudit}
        </div>
      `;
    })
    .join("");
}

function showMainView() {
  App.view = "main";
  el.ledgerView.classList.remove("show");
  el.mainView.classList.add("show");
  // Refresh data when returning to main.
  refreshAll();
}

// ---- Toast (success / error) ---------------------------------------------

function showSuccess(te, en) {
  el.toast.classList.add("show", "toast-success");
  el.toast.classList.remove("toast-error");
  el.toastIcon.textContent = "✓";
  el.toastTitle.textContent = te || t.success;
  el.toastEn.textContent = en || t.successEn;
  setState("success");
  setTimeout(() => {
    el.toast.classList.remove("show");
    setState("idle");
  }, 3000);
}

function showError(te, en) {
  el.toast.classList.add("show", "toast-error");
  el.toast.classList.remove("toast-success");
  el.toastIcon.textContent = "!";
  el.toastTitle.textContent = te;
  el.toastEn.textContent = en || "";
  setState("error");
  setTimeout(() => {
    el.toast.classList.remove("show");
    if (App.state === "error") setState("idle");
  }, 4000);
}

function hideToast() {
  el.toast.classList.remove("show");
}

function showTranscript(text) {
  el.transcriptBox.classList.add("show");
  el.transcriptText.textContent = text;
}

function hideTranscript() {
  el.transcriptBox.classList.remove("show");
  el.transcriptText.textContent = "";
}

// ---- Error handling ------------------------------------------------------

function handleApiError(err, fallbackTe, fallbackEn) {
  const msg = err && err.message;
  if (msg === "NETWORK_ERROR") {
    showError(t.networkError, t.networkErrorEn);
  } else {
    showError(fallbackTe || t.serverError, fallbackEn || t.serverErrorEn);
  }
  // Structured backend detail stays on the error object for debugging; never render it raw.
  if (err?.debugDetail) console.debug("Backend request detail:", err.debugDetail);
  setState("idle");
}

// ---- Refresh all data ----------------------------------------------------

function openReminderForm(reminder) {
  if (!el.reminderForm) return;
  App.editingReminderId = reminder ? reminder.id : null;
  if (el.remItemInput) el.remItemInput.value = reminder ? reminder.item_name || "" : "";
  if (el.remQtyInput) el.remQtyInput.value = reminder && reminder.quantity ? String(reminder.quantity) : "";
  if (el.remUnitInput) el.remUnitInput.value = reminder ? reminder.unit || "" : "";
  if (el.remDateInput) el.remDateInput.value = reminder ? reminder.reminder_date || "" : "";
  if (el.remNotesInput) el.remNotesInput.value = reminder ? reminder.notes || "" : "";
  if (el.remFormError) {
    el.remFormError.textContent = "";
    el.remFormError.classList.remove("show");
  }
  el.reminderForm.hidden = false;
}

function closeReminderForm() {
  App.editingReminderId = null;
  if (el.reminderForm) el.reminderForm.hidden = true;
  if (el.remFormError) {
    el.remFormError.textContent = "";
    el.remFormError.classList.remove("show");
  }
  if (el.remDuplicateBox) {
    el.remDuplicateBox.hidden = true;
    el.remDuplicateBox.innerHTML = "";
  }
}

async function loadReminders() {
  if (!el.reminderList) return;
  const status = el.remFilterStatus?.value || App.remFilterStatus || "pending";
  const reminderDate = el.remFilterDate?.value || App.remFilterDate || "";
  App.remFilterStatus = status;
  App.remFilterDate = reminderDate;
  try {
    const items = await getReminders({ status, reminderDate });
    App.reminders = items;
    renderReminders(items);
    if (el.remindersError) el.remindersError.classList.remove("show");
  } catch {
    if (el.remindersError) el.remindersError.classList.add("show");
  }
}

function renderReminders(items) {
  if (!el.reminderList) return;
  if (el.remindersCount) el.remindersCount.textContent = String(items.length);
  if (items.length === 0) {
    el.reminderList.innerHTML = `<p class="empty-state">${escapeHtml(L(t.purchaseEmpty, t.purchaseEmptyEn))}</p>`;
    return;
  }
  el.reminderList.innerHTML = items
    .map((rem) => {
      const qtyUnit = [rem.quantity, rem.unit].filter(Boolean).join(" ");
      const metaParts = [];
      if (qtyUnit) metaParts.push(qtyUnit);
      if (rem.reminder_date) metaParts.push(rem.reminder_date);
      if (rem.notes) metaParts.push(rem.notes);
      const badgeHtml =
        rem.status === "completed"
          ? `<span class="reminder-status-badge reminder-status-completed">${escapeHtml(L("కొన్నది", t.purchaseStatusCompleted))}</span>`
          : rem.status === "cancelled"
            ? `<span class="reminder-status-badge reminder-status-cancelled">${escapeHtml(L("రద్దు", t.purchaseStatusCancelled))}</span>`
            : "";
      const pendingActions =
        rem.status === "pending"
          ? `
            <button class="reminder-done-btn" type="button" data-reminder-id="${escapeHtml(rem.id)}">
              ✓ ${escapeHtml(L("కొన్నాను", t.purchaseDoneBtnEn))}
            </button>
            <button class="reminder-cancel-btn" type="button" data-reminder-id="${escapeHtml(rem.id)}">
              ✕ ${escapeHtml(L("రద్దు", t.purchaseCancelBtnEn))}
            </button>
          `
          : "";
      return `
        <div class="reminder-card" data-reminder-id="${escapeHtml(rem.id)}">
          <div class="reminder-main">
            <div class="reminder-title">${escapeHtml(rem.item_name)}${badgeHtml}</div>
            ${metaParts.length ? `<div class="reminder-meta">${escapeHtml(metaParts.join(" · "))}</div>` : ""}
          </div>
          <div class="reminder-actions">
            ${pendingActions}
            <button class="reminder-edit-btn" type="button" data-reminder-id="${escapeHtml(rem.id)}">
              ✎ ${escapeHtml(L("సవరించు", t.purchaseEditBtnEn))}
            </button>
          </div>
        </div>
      `;
    })
    .join("");

  el.reminderList.querySelectorAll(".reminder-done-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.reminderId;
      if (!id) return;
      btn.disabled = true;
      try {
        await updateReminder(id, { status: "completed" });
        showSuccess(t.purchaseMarkedPurchased, t.purchaseMarkedPurchasedEn);
        await loadReminders();
      } catch (err) {
        btn.disabled = false;
        handleApiError(err);
      }
    });
  });

  el.reminderList.querySelectorAll(".reminder-cancel-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.reminderId;
      if (!id) return;
      btn.disabled = true;
      try {
        await updateReminder(id, { status: "cancelled" });
        showSuccess(t.purchaseMarkedCancelled, t.purchaseMarkedCancelledEn);
        await loadReminders();
      } catch (err) {
        btn.disabled = false;
        handleApiError(err);
      }
    });
  });

  el.reminderList.querySelectorAll(".reminder-edit-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.reminderId;
      const found = (App.reminders || []).find((item) => String(item.id) === String(id));
      if (found) openReminderForm(found);
    });
  });
}

async function onSaveReminder() {
  const itemName = (el.remItemInput?.value || "").trim();
  if (!itemName) {
    if (el.remFormError) {
      el.remFormError.textContent = `${t.purchaseItemRequired} ${t.purchaseItemRequiredEn}`;
      el.remFormError.classList.add("show");
    }
    return;
  }
  if (el.remFormError) {
    el.remFormError.textContent = "";
    el.remFormError.classList.remove("show");
  }
  if (el.btnSaveReminder) el.btnSaveReminder.disabled = true;
  const qtyVal = (el.remQtyInput?.value || "").trim();
  const unitVal = (el.remUnitInput?.value || "").trim();
  const dateVal = (el.remDateInput?.value || "").trim();
  const notesVal = (el.remNotesInput?.value || "").trim();
  try {
    if (App.editingReminderId !== null) {
      await updateReminder(App.editingReminderId, {
        item_name: itemName,
        quantity: qtyVal || null,
        unit: unitVal || null,
        reminder_date: dateVal || null,
        notes: notesVal || null,
      });
      closeReminderForm();
      showSuccess(t.purchaseItemUpdated, t.purchaseItemUpdatedEn);
    } else {
      await createReminder({
        itemName,
        quantity: qtyVal,
        unit: unitVal,
        reminderDate: dateVal,
        notes: notesVal,
      });
      if (el.remItemInput) el.remItemInput.value = "";
      if (el.remQtyInput) el.remQtyInput.value = "";
      if (el.remUnitInput) el.remUnitInput.value = "";
      if (el.remDateInput) el.remDateInput.value = "";
      if (el.remNotesInput) el.remNotesInput.value = "";
      closeReminderForm();
      showSuccess(t.purchaseItemSaved, t.purchaseItemSavedEn);
    }
    await loadReminders();
  } catch (err) {
    const detail = err?.responseData?.detail;
    if (err.status === 409 && detail?.status === "duplicate_purchase_item" && el.remDuplicateBox) {
      const existing = (detail.duplicates && detail.duplicates[0]) || null;
      const existingMeta = existing
        ? [existing.item_name, [existing.quantity, existing.unit].filter(Boolean).join(" "), existing.reminder_date].filter(Boolean).join(" · ")
        : itemName;
      el.remDuplicateBox.innerHTML = `
        <p>${escapeHtml(detail.message_en || t.purchaseDuplicateTitleEn)}: <strong>${escapeHtml(existingMeta)}</strong></p>
        <div class="similar-actions">
          ${existing ? `<button id="btn-rem-dup-update" class="btn-confirm btn-sm" type="button">${escapeHtml(t.purchaseUpdateExistingEn)}</button>` : ""}
          <button id="btn-rem-dup-add" class="btn-secondary btn-sm" type="button">${escapeHtml(t.purchaseAddAnotherEn)}</button>
        </div>
      `;
      el.remDuplicateBox.hidden = false;
      const dupUpdateBtn = el.remDuplicateBox.querySelector("#btn-rem-dup-update");
      const dupAddBtn = el.remDuplicateBox.querySelector("#btn-rem-dup-add");
      if (dupUpdateBtn && existing) {
        dupUpdateBtn.addEventListener("click", async () => {
          dupUpdateBtn.disabled = true;
          try {
            await updateReminder(existing.id, {
              item_name: itemName,
              quantity: qtyVal || null,
              unit: unitVal || null,
              reminder_date: dateVal || null,
              notes: notesVal || null,
            });
            closeReminderForm();
            showSuccess(t.purchaseItemUpdated, t.purchaseItemUpdatedEn);
            await loadReminders();
          } catch (e) {
            dupUpdateBtn.disabled = false;
            handleApiError(e);
          }
        });
      }
      if (dupAddBtn) {
        dupAddBtn.addEventListener("click", async () => {
          dupAddBtn.disabled = true;
          try {
            await createReminder({
              itemName,
              quantity: qtyVal,
              unit: unitVal,
              reminderDate: dateVal,
              notes: notesVal,
              confirmDuplicate: true,
            });
            closeReminderForm();
            showSuccess(t.purchaseItemSaved, t.purchaseItemSavedEn);
            await loadReminders();
          } catch (e) {
            dupAddBtn.disabled = false;
            handleApiError(e);
          }
        });
      }
      return;
    }
    if (el.remFormError) {
      el.remFormError.textContent = err.message || "Error";
      el.remFormError.classList.add("show");
    }
    handleApiError(err);
  } finally {
    if (el.btnSaveReminder) el.btnSaveReminder.disabled = false;
  }
}

const ORDER_NEXT_STATUSES = {
  draft: ["pending", "packed", "ready", "delivered"],
  pending: ["packed", "ready", "delivered"],
  packed: ["ready", "delivered"],
  ready: ["delivered"],
  delivered: [],
  cancelled: [],
};

function openOrderForm(existingOrder = null) {
  if (!el.orderForm) return;
  App.editingOrderId = existingOrder ? existingOrder.id : null;
  if (el.ordCustomerSelect) {
    const active = (App.customers || []).filter((c) => c.isActive !== false && c.is_active !== false);
    const options = [
      `<option value="">నమోదు కాని కస్టమర్ · Unregistered / Walk-in</option>`,
      ...active.map(
        (c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`,
      ),
    ];
    if (existingOrder && existingOrder.customer_id && !active.some((c) => String(c.id) === String(existingOrder.customer_id))) {
      options.push(
        `<option value="${escapeHtml(existingOrder.customer_id)}">${escapeHtml(existingOrder.customer_name || "-")}</option>`,
      );
    }
    el.ordCustomerSelect.innerHTML = options.join("");
    if (existingOrder) {
      el.ordCustomerSelect.value = existingOrder.customer_id ? String(existingOrder.customer_id) : "";
    }
    el.ordCustomerSelect.disabled = Boolean(existingOrder);
  }
  if (el.ordGuestFields) {
    el.ordGuestFields.hidden = Boolean(existingOrder || el.ordCustomerSelect?.value);
  }
  if (el.ordGuestNameInput) el.ordGuestNameInput.value = "";
  if (el.ordGuestPhoneInput) el.ordGuestPhoneInput.value = "";
  if (el.ordOrderDateInput) el.ordOrderDateInput.value = existingOrder ? existingOrder.order_date || "" : "";
  if (el.ordDateInput) el.ordDateInput.value = existingOrder ? existingOrder.required_date || "" : "";
  if (el.ordNotesInput) el.ordNotesInput.value = existingOrder ? existingOrder.notes || "" : "";
  if (el.ordInstructionsInput) el.ordInstructionsInput.value = existingOrder ? existingOrder.special_instructions || "" : "";
  if (el.ordFormError) {
    el.ordFormError.textContent = "";
    el.ordFormError.classList.remove("show");
  }
  App.orderDraftRows = existingOrder && Array.isArray(existingOrder.items) && existingOrder.items.length
    ? existingOrder.items.map((it) => ({
        item_name: it.item_name || "",
        quantity: it.quantity !== undefined && it.quantity !== null ? String(it.quantity) : "",
        unit: it.unit || "",
        unit_price: it.unit_price !== undefined && it.unit_price !== null ? String(it.unit_price) : "",
      }))
    : [{ item_name: "", quantity: "", unit: "", unit_price: "" }];
  renderOrderDraftRows();
  el.orderForm.hidden = false;
}

function closeOrderForm() {
  App.editingOrderId = null;
  if (el.ordCustomerSelect) el.ordCustomerSelect.disabled = false;
  if (el.orderForm) el.orderForm.hidden = true;
  if (el.ordFormError) {
    el.ordFormError.textContent = "";
    el.ordFormError.classList.remove("show");
  }
}

function syncOrderDraftRowsFromDom() {
  if (!el.ordItemsContainer) return;
  const rows = el.ordItemsContainer.querySelectorAll(".ord-item-row");
  if (!rows || !rows.length) return;
  App.orderDraftRows = Array.from(rows).map((row) => ({
    item_name: row.querySelector(".ord-item-name")?.value || "",
    quantity: row.querySelector(".ord-item-qty")?.value || "",
    unit: row.querySelector(".ord-item-unit")?.value || "",
    unit_price: row.querySelector(".ord-item-price")?.value || "",
  }));
}

function renderOrderDraftRows() {
  if (!el.ordItemsContainer) return;
  const draft = App.orderDraftRows.length
    ? App.orderDraftRows
    : [{ item_name: "", quantity: "", unit: "", unit_price: "" }];
  el.ordItemsContainer.innerHTML = draft
    .map(
      (item, idx) => `
      <div class="ord-item-row" data-row-index="${idx}">
        <input class="text-input ord-item-name" type="text" placeholder="వస్తువు · Item *" value="${escapeHtml(item.item_name)}" autocomplete="off" />
        <input class="text-input ord-item-qty" type="text" inputmode="decimal" placeholder="పరిమాణం · Qty *" value="${escapeHtml(item.quantity)}" autocomplete="off" />
        <input class="text-input ord-item-unit" type="text" placeholder="యూనిట్ · Unit" value="${escapeHtml(item.unit)}" autocomplete="off" />
        <input class="text-input ord-item-price" type="text" inputmode="decimal" placeholder="ధర (₹) · Price" value="${escapeHtml(item.unit_price)}" autocomplete="off" />
        ${draft.length > 1 ? `<button class="ord-remove-item-btn" type="button" data-row-index="${idx}" aria-label="Remove item">✕</button>` : ""}
      </div>
    `,
    )
    .join("");

  el.ordItemsContainer.querySelectorAll(".ord-remove-item-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncOrderDraftRowsFromDom();
      const idx = Number(btn.dataset.rowIndex);
      if (App.orderDraftRows.length > 1 && Number.isInteger(idx)) {
        App.orderDraftRows.splice(idx, 1);
        renderOrderDraftRows();
      }
    });
  });
}

async function openOrderDetailModal(orderId) {
  if (!el.orderDetailModal || !el.ordDetailBody) return;
  try {
    const ord = await getOrder(orderId);
    if (!ord) return;
    if (el.ordDetailTitle) el.ordDetailTitle.textContent = `${ord.order_number} — ${ord.customer_name}`;
    if (el.ordDetailSubtitle) el.ordDetailSubtitle.textContent = `Status: ${ord.status} · Billing: ${ord.billing_status}`;
    const itemLines = (ord.items || [])
      .map((it) => `<li>${escapeHtml(it.quantity)}${it.unit ? ` ${escapeHtml(it.unit)}` : ""} ${escapeHtml(it.item_name)}${it.line_total !== null && it.line_total !== undefined ? ` — ${formatRupees(it.line_total)}` : ""}</li>`)
      .join("");
    el.ordDetailBody.innerHTML = `
      ${ord.customer_phone ? `<div class="confirm-row"><span class="confirm-label">Phone</span><span class="confirm-value">${escapeHtml(ord.customer_phone)}</span></div>` : ""}
      ${ord.order_date ? `<div class="confirm-row"><span class="confirm-label">Order Date</span><span class="confirm-value">${escapeHtml(ord.order_date)}</span></div>` : ""}
      ${ord.required_date ? `<div class="confirm-row"><span class="confirm-label">Due Date</span><span class="confirm-value">${escapeHtml(ord.required_date)}</span></div>` : ""}
      ${ord.notes ? `<div class="confirm-row"><span class="confirm-label">Notes</span><span class="confirm-value">${escapeHtml(ord.notes)}</span></div>` : ""}
      ${ord.special_instructions ? `<div class="confirm-row"><span class="confirm-label">Special</span><span class="confirm-value">${escapeHtml(ord.special_instructions)}</span></div>` : ""}
      <div class="confirm-row"><span class="confirm-label">Items</span><ul class="confirm-value">${itemLines}</ul></div>
      ${ord.total_amount !== null && ord.total_amount !== undefined ? `<div class="confirm-row"><span class="confirm-label">Total</span><span class="confirm-value amount-big">${formatRupees(ord.total_amount)}</span></div>` : ""}
    `;
    el.orderDetailModal.classList.add("show");
  } catch (err) {
    handleApiError(err);
  }
}

async function loadOrders() {
  if (!el.orderList) return;
  const scope = el.ordFilterScope?.value || App.ordFilterScope || "all";
  const status = el.ordFilterStatus?.value || App.ordFilterStatus || "all";
  const requiredDate = el.ordFilterDate?.value || App.ordFilterDate || "";
  const q = el.ordSearch ? (el.ordSearch.value || "").trim() : App.ordSearchQuery || "";
  App.ordFilterScope = scope;
  App.ordFilterStatus = status;
  App.ordFilterDate = requiredDate;
  App.ordSearchQuery = q;
  try {
    const list = await getOrders({ scope, status, requiredDate, q });
    App.orders = list;
    renderOrders(list);
    if (el.ordersError) el.ordersError.classList.remove("show");
  } catch {
    if (el.ordersError) el.ordersError.classList.add("show");
  }
}

function updateOrdClearSelectedBtn() {
  if (!el.btnOrdClearSelected) return;
  const count = App.selectedOrderIds.size;
  el.btnOrdClearSelected.disabled = count === 0;
  const baseLabel = L("🗑 ఎంచుకున్నవి తొలగించు", "🗑 Delete Selected");
  el.btnOrdClearSelected.textContent = count > 0 ? `${baseLabel} (${count})` : baseLabel;
}

async function onClearSelectedOrders() {
  const ids = Array.from(App.selectedOrderIds);
  if (ids.length === 0) return;
  if (el.btnOrdClearSelected) el.btnOrdClearSelected.disabled = true;
  try {
    await Promise.all(ids.map((id) => deleteOrder(id)));
    App.selectedOrderIds.clear();
    updateOrdClearSelectedBtn();
    showSuccess(L("ఆర్డర్ తొలగించబడింది", "Selected orders deleted"), "Deleted from database");
    await Promise.allSettled([loadOrders(), loadDashboard(), loadOperationsReport()]);
  } catch (err) {
    if (err?.status === 409) {
      showError("బిల్లు అయిన ఆర్డర్‌ను తొలగించలేము", "Billed orders cannot be deleted");
    } else {
      handleApiError(err);
    }
  } finally {
    updateOrdClearSelectedBtn();
  }
}

function renderOrders(list) {
  if (!el.orderList) return;
  if (el.ordersCount) el.ordersCount.textContent = String(list.length);
  const validIds = new Set(list.map((o) => String(o.id)));
  for (const id of Array.from(App.selectedOrderIds)) {
    if (!validIds.has(id)) App.selectedOrderIds.delete(id);
  }
  updateOrdClearSelectedBtn();
  if (list.length === 0) {
    el.orderList.innerHTML = `<p class="empty-state">${escapeHtml(L(t.ordersEmpty, t.ordersEmptyEn))}</p>`;
    return;
  }
  const statusLabel = (s) => {
    const map = {
      pending: L("పెండింగ్", "Pending"),
      packed: L("ప్యాక్", "Packed"),
      ready: L("సిద్ధం", "Ready"),
      delivered: L("డెలివరీ", "Delivered"),
      cancelled: L("రద్దు", "Cancelled"),
      draft: L("డ్రాఫ్ట్", "Draft"),
    };
    return map[s] || s;
  };
  el.orderList.innerHTML = list
    .map((ord) => {
      const itemsText = (ord.items || [])
        .map((it) => `${it.quantity}${it.unit ? ` ${it.unit}` : ""} ${it.item_name}`)
        .join(", ");
      const customerHeader = ord.customer_phone
        ? `${ord.customer_name || "-"} (${ord.customer_phone})`
        : (ord.customer_name || "-");
      const statusBadge = `<span class="ord-status-badge ord-status-${escapeHtml(ord.status)}">${escapeHtml(statusLabel(ord.status))}</span>`;
      const metaParts = [ord.order_number];
      if (ord.order_date) metaParts.push(`${L("ఆర్డర్", "Order")}: ${ord.order_date}`);
      if (ord.required_date) metaParts.push(`${L("తేదీ", "Due")}: ${ord.required_date}`);
      if (ord.notes) metaParts.push(ord.notes);
      if (ord.special_instructions) metaParts.push(`★ ${ord.special_instructions}`);
      if (ord.total_amount !== null && ord.total_amount !== undefined) {
        metaParts.push(formatRupees(ord.total_amount));
      }
      const nextStatuses = ORDER_NEXT_STATUSES[ord.status] || [];
      const statusSelect = nextStatuses.length
        ? `<select class="ord-status-select" data-order-id="${escapeHtml(ord.id)}" aria-label="Change order status">
            <option value="">${escapeHtml(statusLabel(ord.status))} ▾</option>
            ${nextStatuses.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(statusLabel(s))}</option>`).join("")}
          </select>`
        : "";
      const cancelBtn = ord.status !== "cancelled"
        ? `<button class="reminder-cancel-btn ord-cancel-btn" type="button" data-order-id="${escapeHtml(ord.id)}">✕ ${escapeHtml(L("రద్దు", t.orderCancelBtnEn))}</button>`
        : "";
      const editBtn = ord.status !== "cancelled"
        ? `<button class="reminder-edit-btn ord-edit-btn" type="button" data-order-id="${escapeHtml(ord.id)}">✎ ${escapeHtml(L("సవరించు", t.orderEditBtnEn))}</button>`
        : "";
      const deleteBtn = `<button class="reminder-cancel-btn ord-delete-btn" type="button" data-order-id="${escapeHtml(ord.id)}">🗑 ${escapeHtml(L("తొలగించు", "Delete"))}</button>`;
      const selectCheckbox = `<input type="checkbox" class="ord-select-checkbox" data-order-id="${escapeHtml(ord.id)}" aria-label="Select order ${escapeHtml(ord.order_number)}" ${App.selectedOrderIds.has(String(ord.id)) ? "checked" : ""} />`;
      return `
        <div class="reminder-card order-card" data-order-id="${escapeHtml(ord.id)}">
          <div class="order-card-top">
            ${selectCheckbox}
            <div class="reminder-main">
              <div class="order-card-header">
                <span class="reminder-title">${escapeHtml(customerHeader)}</span>
                ${statusBadge}
              </div>
              <div class="order-card-items">${escapeHtml(itemsText || "-")}</div>
              <div class="reminder-meta">${escapeHtml(metaParts.join(" · "))}</div>
            </div>
          </div>
          <div class="reminder-actions order-card-actions">
            <button class="reminder-edit-btn ord-detail-btn" type="button" data-order-id="${escapeHtml(ord.id)}">${escapeHtml(L("వివరాలు", t.orderDetailsBtnEn))}</button>
            ${statusSelect}
            ${editBtn}
            ${cancelBtn}
            ${deleteBtn}
          </div>
        </div>
      `;
    })
    .join("");

  el.orderList.querySelectorAll(".ord-select-checkbox").forEach((cb) => {
    cb.addEventListener("change", () => {
      const id = String(cb.dataset.orderId);
      if (cb.checked) App.selectedOrderIds.add(id);
      else App.selectedOrderIds.delete(id);
      updateOrdClearSelectedBtn();
    });
  });
  el.orderList.querySelectorAll(".ord-delete-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await deleteOrder(btn.dataset.orderId);
        App.selectedOrderIds.delete(String(btn.dataset.orderId));
        showSuccess(L("ఆర్డర్ తొలగించబడింది", "Order deleted"), "Deleted from database");
        await Promise.allSettled([loadOrders(), loadDashboard(), loadOperationsReport()]);
      } catch (err) {
        if (err?.status === 409) {
          showError("బిల్లు అయిన ఆర్డర్‌ను తొలగించలేము", "Billed orders cannot be deleted");
        } else {
          handleApiError(err);
        }
      }
    });
  });
  el.orderList.querySelectorAll(".ord-detail-btn").forEach((btn) => {
    btn.addEventListener("click", () => openOrderDetailModal(btn.dataset.orderId));
  });
  el.orderList.querySelectorAll(".ord-edit-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ord = (App.orders || []).find((o) => String(o.id) === String(btn.dataset.orderId));
      if (ord) openOrderForm(ord);
    });
  });
  el.orderList.querySelectorAll(".ord-status-select").forEach((sel) => {
    sel.addEventListener("change", async () => {
      const nextStatus = sel.value;
      const orderId = sel.dataset.orderId;
      if (!nextStatus || !orderId) return;
      sel.disabled = true;
      try {
        await updateOrder(orderId, { status: nextStatus });
        showSuccess(t.orderUpdated, t.orderUpdatedEn);
        await loadOrders();
      } catch (err) {
        sel.value = "";
        sel.disabled = false;
        handleApiError(err);
      }
    });
  });
  el.orderList.querySelectorAll(".ord-cancel-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const orderId = btn.dataset.orderId;
      if (!orderId) return;
      btn.disabled = true;
      try {
        await cancelOrder(orderId);
        showSuccess(t.orderCancelled, t.orderCancelledEn);
        await loadOrders();
      } catch (err) {
        btn.disabled = false;
        handleApiError(err);
      }
    });
  });
}

async function onSaveOrder() {
  syncOrderDraftRowsFromDom();
  const customerId = el.ordCustomerSelect?.value || "";
  const guestName = (el.ordGuestNameInput?.value || "").trim();
  const guestPhone = (el.ordGuestPhoneInput?.value || "").trim();
  if (!customerId && !guestName && App.editingOrderId === null) {
    if (el.ordFormError) {
      el.ordFormError.textContent = `${t.orderCustomerRequired} ${t.orderCustomerRequiredEn}`;
      el.ordFormError.classList.add("show");
    }
    return;
  }
  const items = (App.orderDraftRows || []).filter(
    (r) => String(r.item_name || "").trim() && String(r.quantity || "").trim(),
  );
  if (items.length === 0) {
    if (el.ordFormError) {
      el.ordFormError.textContent = `${t.orderItemRequired} ${t.orderItemRequiredEn}`;
      el.ordFormError.classList.add("show");
    }
    return;
  }
  if (el.btnSaveOrder) el.btnSaveOrder.disabled = true;
  const orderDateVal = el.ordOrderDateInput?.value || "";
  const reqDateVal = el.ordDateInput?.value || "";
  const notesVal = (el.ordNotesInput?.value || "").trim();
  const instrVal = (el.ordInstructionsInput?.value || "").trim();
  try {
    if (App.editingOrderId !== null) {
      const normalizedItems = items.map((item) => {
        const out = {
          item_name: String(item.item_name).trim(),
          quantity: String(item.quantity).trim(),
        };
        if (item.unit && String(item.unit).trim()) out.unit = String(item.unit).trim();
        if (item.unit_price && String(item.unit_price).trim()) out.unit_price = String(item.unit_price).trim();
        return out;
      });
      await updateOrder(App.editingOrderId, {
        items: normalizedItems,
        order_date: orderDateVal || null,
        required_date: reqDateVal || null,
        notes: notesVal || null,
        special_instructions: instrVal || null,
      });
      closeOrderForm();
      showSuccess(t.orderUpdated, t.orderUpdatedEn);
    } else {
      await createOrder({
        customerId: customerId || null,
        customerName: guestName || null,
        customerPhone: guestPhone || null,
        items,
        orderDate: orderDateVal,
        requiredDate: reqDateVal,
        notes: notesVal,
        specialInstructions: instrVal,
        confirm: true,
      });
      closeOrderForm();
      showSuccess(t.orderSaved, t.orderSavedEn);
    }
    await loadOrders();
  } catch (err) {
    if (el.ordFormError) {
      el.ordFormError.textContent = err.message || "Error";
      el.ordFormError.classList.add("show");
    }
    handleApiError(err);
  } finally {
    if (el.btnSaveOrder) el.btnSaveOrder.disabled = false;
  }
}

async function loadDashboard() {
  if (!el.dashOutstandingTotal && !el.dashActivityList) return;
  try {
    const query =
      App.dashPreset === "custom"
        ? {
            preset: "custom",
            startDate: App.dashStartDate,
            endDate: App.dashEndDate,
          }
        : App.dashPreset && App.dashPreset !== "today"
          ? { preset: App.dashPreset }
          : undefined;
    const data = await getDashboard(query);
    if (!data || !data.outstanding) return;
    if (el.dashPeriodSummary) {
      if (data.period) {
        const p = data.period;
        el.dashPeriodSummary.textContent = `${p.start_date} – ${p.end_date} · Credit ${formatRupees(p.total_credits ?? 0)} · Payments ${formatRupees(p.total_payments ?? 0)} · ${p.transaction_count ?? 0} tx`;
        el.dashPeriodSummary.hidden = false;
      } else {
        el.dashPeriodSummary.hidden = true;
      }
    }
    if (el.dashOutstandingTotal) {
      el.dashOutstandingTotal.textContent = formatRupees(data.outstanding.total_outstanding ?? 0);
    }
    if (el.dashPendingPurchases) {
      el.dashPendingPurchases.textContent = String(data.purchase_items?.pending_count ?? 0);
    }
    if (el.dashOrdersToday) {
      el.dashOrdersToday.textContent = String(data.orders?.due_today_count ?? 0);
    }
    if (el.dashOrdersUpcoming) {
      el.dashOrdersUpcoming.textContent = String(data.orders?.upcoming_count ?? 0);
    }
    if (el.dashActivityList) {
      const recent = data.period?.recent_transactions || data.today?.recent_transactions || [];
      const topDues = data.outstanding?.top_customers || [];
      const recentHtml = recent
        .map(
          (tx) =>
            `<div class="dash-activity-row"><span>${escapeHtml(tx.customer_name)} (${escapeHtml(tx.transaction_type)})</span><strong>${formatRupees(tx.amount)}</strong></div>`,
        )
        .join("");
      const duesHtml = topDues
        .map(
          (c) =>
            `<div class="dash-activity-row"><span>${escapeHtml(c.customer_name)} · Due</span><strong>${formatRupees(c.balance)}</strong></div>`,
        )
        .join("");
      el.dashActivityList.innerHTML =
        recentHtml || duesHtml
          ? `${recentHtml}${duesHtml}`
          : `<p class="empty-state">ఈరోజు కార్యకలాపాలు లేవు · No activity recorded yet</p>`;
    }
  } catch {
    // Keep dashboard non-fatal if optional endpoint fails while summary still renders.
  }
}

function renderFinRows(container, rows, emptyText, formatter) {
  if (!container) return;
  container.innerHTML =
    rows && rows.length
      ? rows.map(formatter).join("")
      : `<p class="empty-state">${emptyText}</p>`;
}

async function loadFinancialReport() {
  if (
    !el.finCreditList &&
    !el.finPaymentList &&
    !el.finBalanceList &&
    !el.finActivityList
  ) {
    return;
  }
  try {
    const query =
      App.dashPreset === "custom"
        ? {
            preset: "custom",
            startDate: App.dashStartDate,
            endDate: App.dashEndDate,
            transactionType: App.finTxType,
          }
        : {
            preset: App.dashPreset || "today",
            transactionType: App.finTxType,
          };
    const data = await getFinancialReport(query);
    if (!data || !data.summary) return;
    if (el.finSummaryLine) {
      const s = data.summary;
      el.finSummaryLine.textContent = `Credit ${formatRupees(s.total_credits ?? 0)} (${s.credit_count ?? 0}) · Payments ${formatRupees(s.total_payments ?? 0)} (${s.payment_count ?? 0}) · Outstanding ${formatRupees(s.total_outstanding ?? 0)}`;
    }
    const txRow = (tx) =>
      `<div class="dash-activity-row"><span>${escapeHtml(tx.customer_name)}${tx.description ? ` · ${escapeHtml(tx.description)}` : ""}</span><strong>${formatRupees(tx.amount)}</strong></div>`;
    renderFinRows(
      el.finCreditList,
      data.credit_transactions,
      "అప్పు లావాదేవీలు లేవు · No credit transactions",
      txRow,
    );
    renderFinRows(
      el.finPaymentList,
      data.payment_transactions,
      "చెల్లింపులు లేవు · No payment transactions",
      txRow,
    );
    renderFinRows(
      el.finBalanceList,
      data.customer_balances,
      "బాకీలు లేవు · No outstanding balances",
      (c) =>
        `<div class="dash-activity-row"><span>${escapeHtml(c.customer_name)}</span><strong>${formatRupees(c.outstanding_balance)}</strong></div>`,
    );
    renderFinRows(
      el.finActivityList,
      data.ledger_activity,
      "లావాదేవీలు లేవు · No ledger activity",
      (tx) =>
        `<div class="dash-activity-row"><span>${escapeHtml(tx.customer_name)} (${escapeHtml(tx.transaction_type)})</span><strong>${formatRupees(tx.amount)}</strong></div>`,
    );
  } catch {
    // Keep financial report panel non-fatal if optional endpoint fails.
  }
}

async function loadOperationsReport() {
  if (
    !el.opsPendingPurchases &&
    !el.opsCompletedPurchases &&
    !el.opsOrdersToday &&
    !el.opsOrdersTomorrow &&
    !el.opsOrdersOverdue &&
    !el.opsOrdersCompleted
  ) {
    return;
  }
  try {
    const query =
      App.dashPreset === "custom"
        ? {
            preset: "custom",
            startDate: App.dashStartDate,
            endDate: App.dashEndDate,
          }
        : { preset: App.dashPreset || "today" };
    const data = await getOperationsReport(query);
    if (!data || !data.purchases || !data.orders) return;

    const purRow = (r) =>
      `<div class="dash-activity-row"><span>${escapeHtml(r.item_name)}</span><strong>${escapeHtml(r.quantity ? `${r.quantity}${r.unit ? ` ${r.unit}` : ""}` : r.status)}</strong></div>`;
    const ordRow = (o) =>
      `<div class="dash-activity-row"><span>${escapeHtml(o.customer_name || o.guest_customer_name || o.order_number)}</span><strong>${escapeHtml(o.required_date || o.status)}</strong></div>`;

    renderFinRows(
      el.opsPendingPurchases,
      data.purchases.pending,
      "పెండింగ్ కొనుగోళ్లు లేవు · None",
      purRow,
    );
    renderFinRows(
      el.opsCompletedPurchases,
      data.purchases.completed,
      "పూర్తయిన కొనుగోళ్లు లేవు · None",
      purRow,
    );
    renderFinRows(
      el.opsOrdersToday,
      data.orders.due_today,
      "ఈరోజు ఆర్డర్లు లేవు · None",
      ordRow,
    );
    renderFinRows(
      el.opsOrdersTomorrow,
      data.orders.due_tomorrow,
      "రేపటి ఆర్డర్లు లేవు · None",
      ordRow,
    );
    renderFinRows(
      el.opsOrdersOverdue,
      data.orders.overdue,
      "ఆలస్యమైన ఆర్డర్లు లేవు · None",
      ordRow,
    );
    renderFinRows(
      el.opsOrdersCompleted,
      data.orders.completed,
      "పూర్తయిన ఆర్డర్లు లేవు · None",
      ordRow,
    );
  } catch {
    // Keep operations report panel non-fatal if optional endpoint fails.
  }
}

async function refreshAll() {
  await Promise.allSettled([
    loadSummary(),
    loadDashboard(),
    loadFinancialReport(),
    loadOperationsReport(),
    loadCustomers(),
    loadReminders(),
    loadOrders(),
  ]);
}

// ---- Utility -------------------------------------------------------------

function escapeHtml(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
