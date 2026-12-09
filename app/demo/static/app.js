"use strict";

/*
 * F&B AI POS — 매장 운영 콘솔 (vanilla HTML/CSS/JS, no build step).
 *
 * Guided runs use the same API results and order controls as the interactive console.
 */

const STAGES = ["SESSION", "RULE", "CONTEXT", "LLM", "FALLBACK"];
const MODE_LABELS = {
  fast_path: "빠른 경로",
  tool_agent: "도구 에이전트",
  legacy_classifier: "LLM 분류",
  fallback: "폴백",
};
const WEEKEND_REQUEST = "주말 대비 추천해줘";
const PATCH_REQUEST = "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘";
const COMPOUND_REQUEST = "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘";
const HQ_REQUEST = "전체 점포 매출 비교해줘";
const OWNER_NOTE = "발주는 점포 화면에서 진행합니다";
const ORDER_STATES = ["DRAFT", "RISK_CHECKED", "CONFIRMED"];
const STATUS_KR = { DRAFT: "초안", RISK_CHECKED: "위험점검", CONFIRMED: "확정" };
const VIEW_META = {
  orders: { title: "재고·발주", page: "orders", role: "store_owner" },
  sales: { title: "매출 요약", page: "sales", role: "store_owner" },
  hq: { title: "본사 HQ", page: "", role: "hq_admin" },
  trace: { title: "API 트레이스", page: "", role: "store_owner" },
};
const FLAG_LABELS = {
  PROMO_PERIOD: "프로모션 기간",
  STOCKOUT_ON_REFERENCE: "기준일 품절",
  ABOVE_AVERAGE: "평균 초과",
  BELOW_AVERAGE: "평균 미달",
};
const LLM_REPLIES = {
  broken: '{"intent": "TREND"',
  intent: '{"intent": "DROP_ALL_ORDERS", "params": {}}',
  params: '{"intent": "ORDER", "params": {"sql": "DROP TABLE orders", "confirm": true}}',
  array: '[{"intent": "ORDER"}]',
};
const SUGGESTIONS = {
  orders: [
    "추천 주문 보여줘",
    "지난주 화요일처럼 주문해줘",
    "재고 부족한 품목 알려줘",
    "수량 좀 줄여줘",
    WEEKEND_REQUEST,
    PATCH_REQUEST,
  ],
  sales: [
    "전월 대비 배달 주문 건수 비교해줘",
    "주문 건수 추이 알려줘",
    "매출 순위 알려줘",
    "오늘 매출 어때?",
    "전주 대비 폐기량 알려줘",
    "제일 안 팔리는 메뉴 알려줘",
    "잘 나가는 빵 뭐야?",
  ],
  hq: [
    HQ_REQUEST,
    "전월 대비 배달 주문 건수 비교해줘",
    "추천 주문 보여줘",
    "재고 부족한 품목 알려줘",
  ],
  trace: [
    "추천 주문 보여줘",
    "전월 대비 배달 주문 건수 비교해줘",
    "요즘 손님 반응 어때?",
  ],
};
const UNRULED_QUESTION = "요즘 손님 반응 어때?";
const MAX_ORDER_QUANTITY = 10000;
const GUARD_EXPIRED_TEXT =
  "중복 방지 창이 해제되었습니다. 같은 내용의 새 초안 발주가 가능합니다 (확정된 초안은 다시 확정할 수 없습니다).";
const SVG_NS = "http://www.w3.org/2000/svg";

const query = new URLSearchParams(location.search);
const STEP_DELAY = Number(query.get("delay")) || 1200;

const state = {
  view: "orders",
  stores: [],
  storeId: "S001",
  inventory: null,
  alerts: [],
  recentOrders: [],
  workspace: "loading", // loading | ready | error — of the store's inventory, options, alerts, orders
  salesLoading: false,
  options: null,
  previewOptionId: "option_last_week",
  draft: null,
  outcome: null, // { kind: CONFIRMED | DUPLICATE | ERROR, text }
  guard: null, // { fingerprint, expiresAt }
  salesSummary: null,
  salesOverview: null,
  hqSummary: null,
  hqStores: null,
  pipeline: null,
  health: { llm_mode: "mock", database: "sqlite", demo_tools: true },
  ttlSeconds: 30,
  sessions: {},
  calls: [],
  callSeq: 0,
  selectedCallId: null,
  running: false,
  pending: 0,
  activeDuplicateToast: null, // { node, textNode, barNode, expiresAt }
};

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const num = (value) => Number(value || 0).toLocaleString("ko-KR");
const won = (value) => `${num(value)}원`;
const shortId = (id) => (id ? String(id).slice(0, 8) : "-");
const pad = (value) => String(value).padStart(2, "0");
const clock = (date = new Date()) =>
  `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
const dateTime = (isoStr) => {
  if (!isoStr) return "-";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return String(isoStr);
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};
const shortDateTime = (isoStr) => {
  if (!isoStr) return "-";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return String(isoStr);
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};
const shortDate = (isoStr) => {
  if (!isoStr) return "-";
  const parts = String(isoStr).split("-");
  return parts.length === 3 ? `${parts[1]}/${parts[2]}` : String(isoStr);
};
const signed = (value) =>
  value === null || value === undefined
    ? "-"
    : `${value > 0 ? "+" : ""}${Number(value).toFixed(1)}%`;
const compactMan = (value) => {
  if (value >= 10000) return `${Math.round(value / 10000).toLocaleString("ko-KR")}만`;
  return num(value);
};

/** Create a DOM element safely (all strings added as text nodes, never HTML). */
function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else if (key === "value" && (tag === "input" || tag === "select")) node.value = String(value);
    else node.setAttribute(key, value === true ? "" : String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function svgEl(tag, attrs = {}, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

const badge = (text, kind = "") => h("span", { class: `badge ${kind}`.trim() }, text);

function currentStore() {
  return state.stores.find((s) => s.id === state.storeId) || null;
}

function errorText(result) {
  const detail = result.data && result.data.detail;
  if (detail && detail.code) return `${result.status} ${detail.code} — ${detail.message}`;
  if (typeof detail === "string") return `${result.status} — ${detail}`;
  return `${result.status || "연결 실패"} — 요청을 처리하지 못했습니다.`;
}

// ── API client & Trace log ───────────────────────────────────────────────

async function api(method, path, { body, role = "store_owner", headers = {} } = {}) {
  state.pending += 1;
  document.body.dataset.pending = String(state.pending);
  const reqHeaders = {
    "X-User-Role": role,
    "X-User-Id": role === "hq_admin" ? "demo-hq" : "demo-owner",
    ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    ...headers,
  };
  const started = performance.now();
  let status = 0;
  let data = null;
  try {
    const response = await fetch(path, {
      method,
      headers: reqHeaders,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    status = response.status;
    data = await response.json().catch(() => null);
  } catch (error) {
    data = { detail: { code: "network_error", message: String(error) } };
  } finally {
    state.pending = Math.max(0, state.pending - 1);
    document.body.dataset.pending = String(state.pending);
  }
  const ms = Math.round(performance.now() - started);
  const call = recordCall({
    method,
    path,
    status,
    ms,
    requestHeaders: reqHeaders,
    requestBody: body === undefined ? null : body,
    responseBody: data,
  });
  return { ok: status >= 200 && status < 300, status, data, call };
}

function recordCall(entry) {
  state.callSeq += 1;
  const call = { id: state.callSeq, time: clock(), ...entry };
  state.calls.unshift(call);
  if (state.calls.length > 100) state.calls.pop();
  if (!state.selectedCallId) state.selectedCallId = call.id;
  $("trace-count").textContent = String(state.calls.length);
  if (state.view === "trace") renderCallsList();
  return call;
}

// ── Toasts & Live countdown ──────────────────────────────────────────────

function clearToasts() {
  state.activeDuplicateToast = null;
  $("toasts").replaceChildren();
}

function dismissToast(node) {
  if (state.activeDuplicateToast && state.activeDuplicateToast.node === node) {
    state.activeDuplicateToast = null;
  }
  node.remove();
}

function showToast(kind, title, message, { duration = 4500, duplicateExpiresAt = null } = {}) {
  const box = $("toasts");
  state.activeDuplicateToast = null;
  box.replaceChildren();
  const closeBtn = h("button", {
    type: "button",
    class: "toast-close",
    "aria-label": "알림 닫기",
  }, "×");
  const node = h(
    "div",
    { class: `toast ${kind}`, role: kind === "ERROR" || kind === "DUPLICATE" ? "alert" : "status" },
    h("div", { class: "toast-head" }, h("span", { class: "toast-title" }, title), closeBtn),
    h("div", {}, message),
  );
  closeBtn.addEventListener("click", () => dismissToast(node));

  box.append(node);
  if (duplicateExpiresAt) {
    const textNode = h("div", { class: "toast-countdown" }, "");
    const barNode = h("span", {});
    node.append(textNode, h("div", { class: "toast-bar" }, barNode));
    state.activeDuplicateToast = { node, textNode, barNode, expiresAt: duplicateExpiresAt };
    updateCountdowns();
  } else if (duration > 0) {
    setTimeout(() => {
      if (node.isConnected) node.remove();
    }, duration);
  }
  return node;
}

function updateCountdowns() {
  const now = performance.now();
  if (state.activeDuplicateToast) {
    const { node, textNode, barNode, expiresAt } = state.activeDuplicateToast;
    if (!node.isConnected) {
      state.activeDuplicateToast = null;
    } else {
      const rem = Math.max((expiresAt - now) / 1000, 0);
      if (rem > 0) {
        textNode.textContent = `중복 방지 해제까지 ${rem.toFixed(1)}초 / ${state.ttlSeconds}초`;
        barNode.style.width = `${Math.min((rem / state.ttlSeconds) * 100, 100)}%`;
      } else {
        textNode.textContent = GUARD_EXPIRED_TEXT;
        barNode.style.width = "0%";
      }
    }
  }
  const outcomeCountdown = $("outcome-countdown");
  if (outcomeCountdown && state.outcome && state.outcome.expiresAt) {
    const rem = Math.max((state.outcome.expiresAt - now) / 1000, 0);
    outcomeCountdown.textContent =
      rem > 0 ? `중복 방지 해제까지 ${rem.toFixed(1)}초` : GUARD_EXPIRED_TEXT;
  }
  const inlineGuard = $("guard-inline");
  if (inlineGuard && state.draft) {
    const fp = state.draft.workflow.duplicate_guard.fingerprint;
    const guard = state.guard && state.guard.fingerprint === fp ? state.guard : null;
    const rem = guard ? Math.max((guard.expiresAt - now) / 1000, 0) : 0;
    inlineGuard.textContent =
      rem > 0 ? `중복 방지 창 · ${rem.toFixed(1)}초 남음` : "";
    inlineGuard.hidden = rem <= 0;
  }
}

// ── Topbar & Navigation ──────────────────────────────────────────────────

function renderTopbar() {
  const meta = VIEW_META[state.view] || VIEW_META.orders;
  $("view-title").textContent = meta.title;
  const store = currentStore();
  if (state.view === "hq") {
    $("view-sub").textContent = "전체 점포 매출·발주·알림 읽기 전용 요약";
  } else if (state.view === "trace") {
    $("view-sub").textContent = "분류 파이프라인 정의 및 실시간 HTTP 요청·응답 로그";
  } else if (store) {
    const biz =
      state.view === "sales" && state.salesSummary
        ? ` · 최근 영업일 ${state.salesSummary.biz_date}`
        : state.options
          ? ` · 발주 대상일 ${state.options.target_date}`
          : "";
    $("view-sub").textContent = `${store.name} (${store.region})${biz}`;
  } else {
    $("view-sub").textContent = "";
  }

  const isHq = state.view === "hq";
  $("who").replaceChildren(
    h("span", {}, isHq ? "본사 관리자" : "점주"),
    h("span", { class: `role-pill ${isHq ? "hq" : ""}`.trim() }, meta.role),
  );
}

function renderChatContext() {
  const meta = VIEW_META[state.view] || VIEW_META.orders;
  const draftId = activeDraftId();
  $("chat-context").replaceChildren(
    h("span", {}, `역할 ${meta.role}`),
    h("span", {}, `context.current_page = ${meta.page ? JSON.stringify(meta.page) : "(없음)"}`),
  );
  const pill = $("chat-draft");
  pill.hidden = !draftId;
  pill.textContent = draftId ? `draft=${shortId(draftId)}` : "";
  pill.title = draftId ? `context.active_draft_id = ${draftId}` : "";
  const chips = SUGGESTIONS[state.view] || SUGGESTIONS.orders;
  $("suggestions").replaceChildren(
    ...chips.map((text) =>
      h(
        "button",
        {
          type: "button",
          onclick: () => {
            if (!state.running) sendChat(text);
          },
        },
        text,
      ),
    ),
  );
}

async function showView(name, { refresh = true } = {}) {
  if (!VIEW_META[name]) return;
  state.view = name;
  document.body.dataset.view = name;
  for (const key of Object.keys(VIEW_META)) {
    const section = $(`view-${key}`);
    if (section) section.hidden = key !== name;
  }
  for (const btn of document.querySelectorAll(".nav button[data-view]")) {
    if (btn.dataset.view === name) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  }
  renderTopbar();
  renderChatContext();
  for (const control of $("messages").querySelectorAll("[data-write-role]")) {
    updateWriteControl(control);
  }
  // The orders view is never shown on data that was not loaded for this store.
  if (refresh || (name === "orders" && state.workspace !== "ready")) {
    if (name === "orders") await loadStoreWorkspace();
    else if (name === "sales") await loadSales();
    else if (name === "hq") await loadHq();
    else if (name === "trace") {
      if (state.calls.length) state.selectedCallId = state.calls[0].id;
      renderTraceView();
    }
  } else if (name === "trace") {
    renderTraceView();
  }
}

// ── Orders & Inventory view ──────────────────────────────────────────────

function inventoryByProduct() {
  const items = (state.inventory && state.inventory.items) || [];
  return Object.fromEntries(items.map((item) => [item.product_id, item]));
}

// The draft a chat message may refer to: one of this store that can still be edited.
function activeDraftId() {
  const draft = state.draft;
  if (!draft || draft.store_id !== state.storeId || draft.status === "CONFIRMED") return null;
  return draft.draft_order_id;
}

// What an empty list means right now: still loading, failed, or really empty.
function emptyText(whenEmpty) {
  if (state.workspace === "loading") return "불러오는 중입니다.";
  if (state.workspace === "error") return "불러오지 못했습니다. 잠시 후 다시 시도해 주세요.";
  return whenEmpty;
}

// A draft typed in without a recommendation: its baseline is the first input, not demand.
function isManualDraft(draft) {
  return Boolean(draft && draft.baseline_source === "manual");
}

function activePreviewOption() {
  if (!state.options || !state.options.options.length) return null;
  return (
    state.options.options.find((o) => o.option_id === state.previewOptionId) ||
    state.options.options[0]
  );
}

async function loadStoreWorkspace() {
  const id = state.storeId;
  const [inv, opts, alts, recent] = await Promise.all([
    api("GET", `/api/v1/stores/${id}/inventory`),
    api("GET", `/api/v1/orders/${id}/options`),
    api("GET", `/api/v1/stores/${id}/alerts`),
    api("GET", `/api/v1/orders/${id}`),
  ]);
  if (id !== state.storeId) return;
  if (inv.ok) state.inventory = inv.data;
  if (opts.ok) state.options = opts.data;
  if (alts.ok) state.alerts = alts.data.alerts || [];
  if (recent.ok) state.recentOrders = recent.data.orders || [];
  const failed = [inv, opts, alts, recent].find((result) => !result.ok);
  state.workspace = failed ? "error" : "ready";
  if (failed) showToast("ERROR", "점포 데이터 조회 실패", errorText(failed));
  renderOrdersView();
  renderTopbar();
}

async function refreshRecentOrders() {
  const id = state.storeId;
  const res = await api("GET", `/api/v1/orders/${id}`);
  if (res.ok && id === state.storeId) {
    state.recentOrders = res.data.orders || [];
    renderRecentOrders();
  }
}

async function loadOptions() {
  const result = await api("GET", `/api/v1/orders/${state.storeId}/options`);
  if (!result.ok) {
    showToast("ERROR", "추천안 조회 실패", errorText(result));
    return result;
  }
  state.options = result.data;
  renderOrdersView();
  renderTopbar();
  return result;
}

function adoptDraft(order) {
  state.draft = order;
  const listed = ((state.options && state.options.options) || []).some(
    (option) => option.option_id === order.option_id,
  );
  if (listed) state.previewOptionId = order.option_id;
  const guard = order.workflow && order.workflow.duplicate_guard;
  if (guard) {
    if (guard.active) {
      state.guard = {
        fingerprint: guard.fingerprint,
        expiresAt: performance.now() + guard.remaining_seconds * 1000,
      };
    } else if (state.guard && state.guard.fingerprint === guard.fingerprint) {
      state.guard = null;
    }
  }
  renderOrdersView();
  renderChatContext();
  updateCountdowns();
}

async function createDraft({ optionId, referenceDate, quantities } = {}) {
  const body = { store_id: state.storeId };
  if (referenceDate) body.reference_date = referenceDate;
  else if (optionId) body.option_id = optionId;
  if (quantities) body.quantities = quantities;
  const result = await api("POST", "/api/v1/orders/draft", { body });
  if (state.storeId !== body.store_id) return result;
  if (!result.ok) {
    state.outcome = { kind: "ERROR", text: errorText(result) };
    showToast("ERROR", "초안 생성 실패", errorText(result));
    renderOrdersView();
    return result;
  }
  state.outcome = null;
  adoptDraft(result.data);
  refreshRecentOrders();
  return result;
}

async function editQuantities(quantities, expectedVersion) {
  if (!state.draft) {
    const preview = activePreviewOption();
    if (!preview) return null;
    const merged = Object.fromEntries(preview.items.map((item) => [item.product_id, item.quantity]));
    Object.assign(merged, quantities);
    return createDraft({ optionId: preview.option_id, quantities: merged });
  }
  const id = state.draft.draft_order_id;
  const body = { quantities, expected_version: expectedVersion };
  const result = await api("PATCH", `/api/v1/orders/draft/${id}`, { body });
  if (id !== activeDraftId() || isVersionConflict(result)) return result;
  if (!result.ok) {
    state.outcome = { kind: "ERROR", text: errorText(result) };
    showToast("ERROR", "수량 수정 실패", errorText(result));
    renderOrdersView();
    return result;
  }
  state.outcome = null;
  adoptDraft(result.data);
  await refreshRecentOrders();
  return result;
}

async function checkRisk() {
  if (!state.draft) return null;
  const id = state.draft.draft_order_id;
  const result = await api("POST", `/api/v1/orders/draft/${id}/risk`);
  if (!result.ok) {
    state.outcome = { kind: "ERROR", text: errorText(result) };
    showToast("ERROR", "위험 재계산 실패", errorText(result));
    renderOrdersView();
    return result;
  }
  state.outcome = null;
  adoptDraft(result.data);
  refreshRecentOrders();
  return result;
}

async function confirmDraft({ fault = false } = {}) {
  if (!state.draft) return null;
  const id = state.draft.draft_order_id;
  const result = await api("POST", "/api/v1/orders/confirm", {
    body: { draft_order_id: id },
    headers: fault ? { "X-Demo-Fault": "save_error" } : {},
  });
  if (!result.ok) {
    const current = await api("GET", `/api/v1/orders/draft/${id}`);
    if (current.ok) adoptDraft(current.data);
    const msg = `${errorText(result)} · 현재 상태 ${state.draft ? state.draft.status : "-"}`;
    state.outcome = { kind: "ERROR", text: msg };
    showToast("ERROR", `확정 거부 (${result.status})`, msg, { duration: 5000 });
    renderOrdersView();
    return result;
  }
  const data = result.data;
  adoptDraft(data.order);
  if (data.result === "DUPLICATE") {
    const original = data.original_order_id ? shortId(data.original_order_id) : "처리 중";
    const expiresAt = performance.now() + Number(data.retry_after_seconds || 0) * 1000;
    const guardFp = data.order.workflow.duplicate_guard.fingerprint;
    state.guard = { fingerprint: guardFp, expiresAt };
    const msg = `같은 주문안이 이미 확정되어 있습니다 (원 주문 ${original}). 이 요청은 저장하지 않았습니다.`;
    state.outcome = { kind: "DUPLICATE", text: `DUPLICATE — ${msg}`, expiresAt };
    showToast("DUPLICATE", "중복 확정 차단 (DUPLICATE)", msg, { duplicateExpiresAt: expiresAt });
  } else {
    const msg = `주문 ${shortId(id)} 확정 저장 완료. ${state.ttlSeconds}초 동안 동일 주문안 재확정은 DUPLICATE로 차단됩니다.`;
    state.outcome = { kind: "CONFIRMED", text: `CONFIRMED — ${msg}` };
    showToast("CONFIRMED", "발주 확정 완료", msg, { duration: 4000 });
  }
  renderOrdersView();
  refreshRecentOrders();
  return result;
}

function renderOrdersView() {
  renderOrderKpis();
  renderOrderHeaderAndProgress();
  renderOptions();
  renderOrderTable();
  renderOrderFooter();
  renderAlerts();
  renderRecentOrders();
  updateCountdowns();
}

function renderOrderKpis() {
  const invItems = (state.inventory && state.inventory.items) || [];
  const atRiskCount = invItems.filter((item) => item.at_risk).length;
  const leadTime = state.inventory ? state.inventory.lead_time_hours : null;
  const openAlerts = state.alerts.filter((a) => a.status === "OPEN").length;
  const preview = activePreviewOption();
  const planQty = state.draft
    ? state.draft.total_quantity
    : preview
      ? preview.total_quantity
      : 0;
  const planAmt = state.draft ? state.draft.total_amount : preview ? preview.total_amount : 0;
  const planSub = state.draft
    ? `${won(planAmt)} · ${STATUS_KR[state.draft.status] || state.draft.status}`
    : preview
      ? `${won(planAmt)} · 미리보기`
      : "추천안 없음";

  const cards = [
    {
      label: "품절 위험 품목",
      value: `${num(atRiskCount)}개`,
      valueClass: atRiskCount > 0 ? "danger" : "teal",
      sub: leadTime !== null ? `소진 예상 ${leadTime}시간 미만` : "재고 조회 중",
    },
    {
      label: "발주 수량 합계",
      value: `${num(planQty)}개`,
      valueClass: "",
      sub: planSub,
    },
    {
      label: "미확인 알림",
      value: `${num(openAlerts)}건`,
      valueClass: openAlerts > 0 ? "danger" : "teal",
      sub: `전체 알림 ${num(state.alerts.length)}건`,
    },
    {
      label: "발주 마감",
      value: state.options ? state.options.deadline : "-",
      valueClass: "",
      sub: state.options
        ? `4주 평균 ${num(Math.round(state.options.four_week_avg_quantity))}개`
        : "추천안 대기",
    },
  ];
  $("order-kpis").replaceChildren(
    ...cards.map((c) =>
      h(
        "div",
        { class: "kpi" },
        h("span", { class: "kpi-label" }, c.label),
        h("strong", { class: `kpi-value ${c.valueClass}`.trim() }, c.value),
        h("span", { class: "kpi-sub" }, c.sub),
      ),
    ),
  );
}

function renderOrderHeaderAndProgress() {
  const draft = state.draft;
  if (draft) {
    $("order-title").textContent = `발주 초안 · ${shortId(draft.draft_order_id)}`;
    $("order-sub").textContent = isManualDraft(draft)
      ? "직접 입력한 발주안 · 기준 수량은 처음 입력한 값(수요 추정 아님)"
      : `기준: ${draft.option_label || "추천안"} · 수정 시 DRAFT 복귀`;
  } else {
    $("order-title").textContent = "발주안";
    const preview = activePreviewOption();
    $("order-sub").textContent = preview
      ? `${preview.label}(${preview.reference_date}) · 선택 시 초안 생성`
      : "추천안을 불러오는 중입니다.";
  }

  const reached = draft ? ORDER_STATES.indexOf(draft.status) : -1;
  const nodes = [];
  ORDER_STATES.forEach((st, idx) => {
    if (idx > 0) nodes.push(h("li", { class: "progress-sep", "aria-hidden": "true" }, "→"));
    let cls = "";
    if (draft) {
      if (draft.status === "CONFIRMED" && idx === reached) cls = "confirmed";
      else if (idx === reached) cls = "current";
      else if (idx < reached) cls = "done";
    }
    nodes.push(h("li", { class: cls }, st));
  });
  $("order-progress").replaceChildren(...nodes);
}

function renderOptions() {
  const box = $("options");
  box.replaceChildren();
  if (!state.options || !state.options.options.length) {
    box.append(h("div", { class: "empty-cell" }, emptyText("표시할 추천안이 없습니다.")));
    return;
  }
  const activeId = state.draft ? state.draft.option_id : state.previewOptionId;
  for (const option of state.options.options) {
    const dev = option.deviation_from_avg_pct;
    const far = dev !== null && Math.abs(dev) >= 15;
    const checked = option.option_id === activeId;
    const extraFlags = (option.flags || []).filter(
      (flag) => flag !== "ABOVE_AVERAGE" && flag !== "BELOW_AVERAGE",
    );
    box.append(
      h(
        "button",
        {
          type: "button",
          class: "option-btn",
          role: "radio",
          "aria-checked": String(checked),
          "data-option": option.option_id,
          onclick: () => {
            if (state.running) return;
            state.previewOptionId = option.option_id;
            createDraft({ optionId: option.option_id });
          },
        },
        h(
          "div",
          { class: "option-top" },
          h("span", { class: "option-title" }, option.label),
          h("span", { class: "option-date" }, option.reference_date),
        ),
        h(
          "div",
          { class: "option-nums" },
          h("span", { class: "option-qty" }, `${num(option.total_quantity)}개`),
          h("span", { class: "option-amt" }, won(option.total_amount)),
        ),
        h(
          "div",
          { class: "option-flags" },
          badge(`평균 대비 ${signed(dev)}`, far ? "warn" : "accent"),
          ...extraFlags.map((flag) => badge(FLAG_LABELS[flag] || flag, "warn")),
        ),
      ),
    );
  }
}

function renderOrderTable() {
  const manual = isManualDraft(state.draft);
  $("th-baseline").textContent = manual ? "처음 입력" : "추천";
  $("th-ratio").textContent = manual ? "처음 대비" : "추천 대비";
  const tbody = $("order-table").querySelector("tbody");
  const invMap = inventoryByProduct();
  const draft = state.draft;
  const preview = activePreviewOption();
  const items = draft
    ? draft.items
    : preview
      ? preview.items.map((it) => ({
          product_id: it.product_id,
          product_name: it.product_name,
          quantity: it.quantity,
          baseline_quantity: it.quantity,
          unit_price: it.unit_price,
        }))
      : [];

  if (!items.length) {
    tbody.replaceChildren(
      h("tr", {}, h("td", { colspan: "8", class: "empty-cell" }, emptyText("표시할 품목이 없습니다."))),
    );
    return;
  }

  const risks = Object.fromEntries(
    ((draft && draft.risk && draft.risk.items) || []).map((item) => [item.product_id, item]),
  );
  const locked = Boolean(draft && draft.status === "CONFIRMED");

  tbody.replaceChildren(
    ...items.map((item) => {
      const inv = invMap[item.product_id];
      const risk = risks[item.product_id];
      const ratio = item.baseline_quantity
        ? Math.round((item.quantity / item.baseline_quantity) * 100)
        : 0;

      let riskNode;
      if (draft && draft.risk) {
        if (risk && risk.risk_type === "SHORTAGE") {
          riskNode = badge("품절 위험", "danger");
          riskNode.title = risk.message;
        } else if (risk && risk.risk_type === "WASTE") {
          riskNode = badge("폐기 위험", "warn");
          riskNode.title = risk.message;
        } else {
          riskNode = badge("정상", "teal");
        }
      } else if (draft) {
        riskNode = badge("미점검", "muted");
      } else if (inv && inv.at_risk) {
        riskNode = badge("재고 부족", "danger");
      } else {
        riskNode = h("span", { class: "muted" }, "—");
      }

      const qtyInput = h("input", {
        type: "number",
        min: "0",
        value: String(item.quantity),
        disabled: locked,
        "aria-label": `${item.product_name} 발주 수량`,
        "data-product": item.product_id,
        max: String(MAX_ORDER_QUANTITY),
        onchange: (event) => {
          const typed = Math.floor(Number(event.target.value) || 0);
          const val = Math.min(MAX_ORDER_QUANTITY, Math.max(0, typed));
          editQuantities({ [item.product_id]: val });
        },
      });
      const decBtn = h(
        "button",
        {
          type: "button",
          disabled: locked || item.quantity <= 0,
          "aria-label": `${item.product_name} 수량 감소`,
          "data-step-dec": item.product_id,
          onclick: () => editQuantities({ [item.product_id]: Math.max(0, item.quantity - 1) }),
        },
        "−",
      );
      const incBtn = h(
        "button",
        {
          type: "button",
          disabled: locked || item.quantity >= MAX_ORDER_QUANTITY,
          "aria-label": `${item.product_name} 수량 증가`,
          "data-step-inc": item.product_id,
          onclick: () => editQuantities({ [item.product_id]: item.quantity + 1 }),
        },
        "+",
      );

      return h(
        "tr",
        { class: risk ? `risk-${risk.risk_type}` : "" },
        h(
          "td",
          {},
          h(
            "span",
            { class: "item-name-cell" },
            inv && inv.at_risk ? h("span", { class: "item-dot", title: "현재고 리드타임 미만" }) : null,
            item.product_name,
          ),
        ),
        h("td", { class: `num ${inv && inv.at_risk ? "stock-low" : ""}`.trim() }, inv ? num(inv.on_hand_qty) : "-"),
        h("td", { class: "num" }, inv ? num(inv.safety_stock_qty) : "-"),
        h(
          "td",
          { class: `num col-cover ${inv && inv.at_risk ? "stock-low" : ""}`.trim() },
          inv && inv.hours_of_cover !== null ? `${inv.hours_of_cover}시간` : "-",
        ),
        h("td", { class: "num" }, num(item.baseline_quantity)),
        h("td", { class: "num" }, h("div", { class: "stepper" }, decBtn, qtyInput, incBtn)),
        h("td", { class: "num" }, `${ratio}%`),
        h("td", {}, riskNode),
      );
    }),
  );
}

function riskBadge(level, prefix = "") {
  const kind = { HIGH: "danger", MEDIUM: "warn", LOW: "teal" }[level] || "muted";
  return badge(prefix + level, kind);
}

function renderOrderFooter() {
  const foot = $("order-foot");
  foot.replaceChildren();
  const draft = state.draft;
  const preview = activePreviewOption();
  const totalQty = draft ? draft.total_quantity : preview ? preview.total_quantity : 0;
  const totalAmt = draft ? draft.total_amount : preview ? preview.total_amount : 0;

  if (draft && draft.risk) {
    foot.append(
      h(
        "div",
        { class: `order-banner ${draft.risk.level}` },
        riskBadge(draft.risk.level, "위험 "),
        h("span", {}, draft.risk.summary),
        h("span", { class: "guard-inline", id: "guard-inline", hidden: true }),
      ),
    );
  } else if (draft) {
    foot.append(
      h(
        "div",
        { class: "order-banner" },
        badge("위험 재계산 전", "muted"),
        h(
          "span",
          {},
          isManualDraft(draft)
            ? "직접 입력한 발주안은 처음 입력한 수량의 80% 미만·130% 초과만 표시합니다. 수요 추정에 근거한 판정이 아닙니다."
            : "추천 대비 80% 미만은 품절 위험, 130% 초과는 폐기 위험으로 서버가 판정합니다.",
        ),
        h("span", { class: "guard-inline", id: "guard-inline", hidden: true }),
      ),
    );
  }

  if (state.outcome) {
    foot.append(
      h(
        "div",
        { class: `order-banner ${state.outcome.kind}` },
        h("span", {}, state.outcome.text),
        state.outcome.expiresAt
          ? h("span", { class: "outcome-countdown", id: "outcome-countdown" })
          : null,
      ),
    );
  }

  const actions = [];
  if (!draft) {
    actions.push(
      h(
        "button",
        {
          type: "button",
          id: "create-default-draft",
          class: "primary",
          disabled: !preview,
          onclick: () => preview && createDraft({ optionId: preview.option_id }),
        },
        "추천안으로 초안 생성",
      ),
    );
  } else {
    const allowed = (draft.workflow && draft.workflow.allowed_actions) || [];
    actions.push(
      h(
        "button",
        {
          type: "button",
          id: "check-risk",
          disabled: !allowed.includes("check_risk"),
          onclick: () => checkRisk(),
        },
        "위험 재계산",
      ),
      h(
        "button",
        {
          type: "button",
          id: "confirm",
          class: allowed.includes("confirm") ? "primary" : "",
          title: "확정 가능 여부와 30초 중복 방지는 서버가 판정합니다.",
          onclick: () => confirmDraft({ fault: Boolean($("fault") && $("fault").checked) }),
        },
        "발주 확정",
      ),
    );
  }

  foot.append(
    h(
      "div",
      { class: "order-foot-row" },
      h(
        "div",
        { class: "order-totals" },
        h("span", {}, "합계"),
        h("strong", {}, `${num(totalQty)}개`),
        h("span", {}, won(totalAmt)),
      ),
      h("div", { class: "order-actions" }, ...actions),
    ),
  );
}

function renderAlerts() {
  const list = $("alerts");
  if (!state.alerts.length) {
    list.replaceChildren(
      h("li", { class: "empty-cell" }, emptyText("현재 품절 위험 알림이 없습니다.")),
    );
    return;
  }
  list.replaceChildren(
    ...state.alerts.map((alert) => {
      const open = alert.status === "OPEN";
      const sevKind = alert.severity === "HIGH" ? "danger" : "warn";
      return h(
        "li",
        {},
        h(
          "div",
          { class: "alert-body" },
          h(
            "div",
            { class: "alert-head" },
            badge(alert.severity, sevKind),
            h("span", { class: "alert-title" }, alert.title),
          ),
          h("p", { class: "alert-msg" }, alert.message),
        ),
        open
          ? h(
              "button",
              {
                type: "button",
                class: "ghost small",
                onclick: () => ackAlert(alert.id),
              },
              "확인",
            )
          : badge("확인됨", "muted"),
      );
    }),
  );
}

async function ackAlert(alertId) {
  const res = await api("POST", `/api/v1/alerts/${alertId}/ack`);
  if (!res.ok) {
    showToast("ERROR", "알림 확인 실패", errorText(res));
    return;
  }
  const listRes = await api("GET", `/api/v1/stores/${state.storeId}/alerts`);
  if (listRes.ok) {
    state.alerts = listRes.data.alerts || [];
    renderOrderKpis();
    renderAlerts();
  }
}

async function scanAlerts() {
  const res = await api("POST", `/api/v1/stores/${state.storeId}/alerts/scan`);
  if (!res.ok) {
    showToast("ERROR", "품절 위험 점검 실패", errorText(res));
    return;
  }
  const created = (res.data && res.data.created) || [];
  const listRes = await api("GET", `/api/v1/stores/${state.storeId}/alerts`);
  if (listRes.ok) {
    state.alerts = listRes.data.alerts || [];
    renderOrderKpis();
    renderAlerts();
  }
  showToast(
    "CONFIRMED",
    "재고 점검 완료",
    created.length ? `새 품절 위험 알림 ${created.length}건이 열렸습니다.` : "추가로 열린 알림이 없습니다.",
    { duration: 3000 },
  );
}

function renderRecentOrders() {
  const tbody = $("recent-orders").querySelector("tbody");
  if (!state.recentOrders.length) {
    tbody.replaceChildren(
      h(
        "tr",
        {},
        h("td", { colspan: "5", class: "empty-cell" }, emptyText("최근 발주 내역이 없습니다.")),
      ),
    );
    return;
  }
  tbody.replaceChildren(
    ...state.recentOrders.slice(0, 8).map((order) => {
      const kind =
        order.status === "CONFIRMED"
          ? "teal"
          : order.status === "RISK_CHECKED"
            ? "accent"
            : "muted";
      const when =
        order.status === "CONFIRMED"
          ? { label: "확정", at: order.confirmed_at }
          : order.status === "RISK_CHECKED"
            ? { label: "위험 점검", at: order.risk_checked_at }
            : { label: "초안 생성", at: order.created_at };
      return h(
        "tr",
        {
          class: "clickable",
          title: "눌러서 발주안 불러오기",
          onclick: async () => {
            const res = await api("GET", `/api/v1/orders/draft/${order.draft_order_id}`);
            if (res.ok) {
              state.outcome = null;
              adoptDraft(res.data);
            }
          },
        },
        h("td", { class: "mono" }, shortId(order.draft_order_id)),
        h("td", { title: order.status }, badge(STATUS_KR[order.status] || order.status, kind)),
        h("td", { class: "num" }, `${num(order.total_quantity)}개`),
        h("td", { class: "num" }, won(order.total_amount)),
        h("td", { class: "mono", title: `${when.label} ${dateTime(when.at)}` }, shortDateTime(when.at)),
      );
    }),
  );
}

// ── Sales Summary view ───────────────────────────────────────────────────

async function loadSales() {
  const id = state.storeId;
  state.salesLoading = true;
  const [summary, overview] = await Promise.all([
    api("GET", `/api/v1/stores/${id}/sales/summary`),
    api("GET", `/api/v1/stores/${id}/sales/overview?days=14`),
  ]);
  if (id !== state.storeId) return;
  state.salesLoading = false;
  if (summary.ok) state.salesSummary = summary.data;
  if (overview.ok) state.salesOverview = overview.data;
  renderSalesView();
  renderTopbar();
}

function renderSalesView() {
  const s = state.salesSummary;
  const ov = state.salesOverview;
  const kpiBox = $("sales-kpis");
  if (!s || !ov) {
    kpiBox.replaceChildren(
      h(
        "div",
        { class: "empty-cell" },
        state.salesLoading ? "매출 데이터를 불러오는 중입니다." : "매출 데이터가 없습니다.",
      ),
    );
    $("sales-chart-sub").textContent = "";
    $("sales-chart").replaceChildren();
    for (const id of ["sales-table", "channel-table", "top-table"]) {
      $(id).querySelector("tbody").replaceChildren();
    }
    return;
  }

  const dailyAvg = ov.series.length ? Math.round(ov.sales_amount / ov.series.length) : 0;
  const salesDelta = s.sales_change_vs_last_week_pct;
  const orderDelta = s.order_count_change_vs_last_week_pct;
  const cards = [
    {
      label: "최근 영업일 매출",
      value: won(s.sales_amount),
      delta: salesDelta,
      prefix: `${shortDate(s.biz_date)} · 전주 `,
    },
    {
      label: "최근 영업일 고객 주문",
      value: `${num(s.order_count)}건`,
      delta: orderDelta,
      prefix: "전주 대비 ",
    },
    {
      label: `최근 ${ov.series.length}일 매출 합계`,
      value: won(ov.sales_amount),
      sub: `${shortDate(ov.start_date)} ~ ${shortDate(ov.end_date)}`,
    },
    {
      label: `최근 ${ov.series.length}일 고객 주문`,
      value: `${num(ov.order_count)}건`,
      sub: `일평균 ${won(dailyAvg)}`,
    },
  ];
  kpiBox.replaceChildren(
    ...cards.map((c) => {
      let subNode;
      if (c.delta !== undefined) {
        const cls = c.delta > 0 ? "up" : c.delta < 0 ? "down" : "";
        subNode = h("span", { class: "kpi-sub" }, c.prefix, h("span", { class: cls }, signed(c.delta)));
      } else {
        subNode = h("span", { class: "kpi-sub" }, c.sub);
      }
      return h(
        "div",
        { class: "kpi" },
        h("span", { class: "kpi-label" }, c.label),
        h("strong", { class: "kpi-value" }, c.value),
        subNode,
      );
    }),
  );

  const promoNames = (ov.promotions || []).map((p) => `${p.name} (${p.start_date}~${p.end_date})`);
  $("sales-chart-sub").textContent = promoNames.length
    ? `${ov.start_date} ~ ${ov.end_date} · 프로모션: ${promoNames.join(", ")}`
    : `${ov.start_date} ~ ${ov.end_date}`;

  renderSalesChart(ov);

  $("sales-table").querySelector("tbody").replaceChildren(
    ...ov.series.map((day) =>
      h(
        "tr",
        {},
        h("td", { class: "mono" }, day.date),
        h("td", { class: "num" }, won(day.sales_amount)),
        h("td", { class: "num" }, `${num(day.order_count)}건`),
      ),
    ),
  );

  $("channel-table").querySelector("tbody").replaceChildren(
    ...ov.channels.map((ch) =>
      h(
        "tr",
        {},
        h("td", {}, ch.label),
        h("td", { class: "num" }, `${num(ch.order_count)}건`),
        h(
          "td",
          {},
          h(
            "span",
            { class: "share-bar" },
            h("span", { class: "share-track" }, h("span", { class: "share-fill", style: `width:${ch.share_pct}%` })),
            `${Number(ch.share_pct).toFixed(1)}%`,
          ),
        ),
        h("td", { class: "num" }, won(ch.sales_amount)),
      ),
    ),
  );

  $("top-table").querySelector("tbody").replaceChildren(
    ...ov.top_products.map((prod) =>
      h(
        "tr",
        {},
        h("td", {}, prod.name),
        h("td", { class: "num" }, `${num(prod.quantity)}개`),
        h("td", { class: "num" }, won(prod.sales_amount)),
      ),
    ),
  );
}

/**
 * Single-series, single-axis daily sales bar chart.
 * Rules: no legend, single Y-axis, bar width <= 24px, top-only 4px radius,
 * fill #2563EB, 1px light-gray grid/axes, labels only for max & latest in body text color,
 * hover/focus tooltip, and promotion period band.
 */
function renderSalesChart(overview) {
  const container = $("sales-chart");
  container.replaceChildren();
  const series = overview.series || [];
  if (!series.length) {
    container.append(h("p", { class: "empty-cell" }, "일별 매출 데이터가 없습니다."));
    return;
  }

  const W = 640;
  const H = 224;
  const padL = 48;
  const padR = 14;
  const padT = 26;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const baseY = padT + plotH;

  const maxVal = Math.max(...series.map((d) => d.sales_amount), 1);
  const niceStep = (() => {
    const raw = maxVal / 4;
    const pow = Math.pow(10, Math.floor(Math.log10(raw)));
    const scaled = raw / pow;
    const nice = scaled <= 1 ? 1 : scaled <= 2 ? 2 : scaled <= 5 ? 5 : 10;
    return nice * pow;
  })();
  const yMax = Math.ceil(maxVal / niceStep) * niceStep;

  const slotW = plotW / series.length;
  const barW = Math.min(20, Math.max(10, Math.floor(slotW * 0.54)));

  const svg = svgEl("svg", {
    viewBox: `0 0 ${W} ${H}`,
    role: "img",
    "aria-label": `최근 ${series.length}일 일별 매출 막대 차트`,
  });

  // Promotion bands behind gridlines and bars
  for (const promo of overview.promotions || []) {
    const idxs = [];
    series.forEach((d, idx) => {
      if (d.date >= promo.start_date && d.date <= promo.end_date) idxs.push(idx);
    });
    if (!idxs.length) continue;
    const x1 = padL + idxs[0] * slotW + 2;
    const x2 = padL + (idxs[idxs.length - 1] + 1) * slotW - 2;
    svg.append(
      svgEl("rect", {
        x: x1,
        y: padT - 4,
        width: Math.max(x2 - x1, 8),
        height: plotH + 4,
        rx: 4,
        fill: "#f0fdfa",
        stroke: "#ccfbf1",
        "stroke-width": 1,
      }),
      svgEl(
        "text",
        {
          x: x1 + 6,
          y: padT + 9,
          fill: "#0f766e",
          "font-size": 10.5,
          "font-weight": 600,
        },
        promo.name,
      ),
    );
  }

  // Horizontal 1px gridlines and single Y-axis ticks
  for (let v = 0; v <= yMax; v += niceStep) {
    const y = baseY - (v / yMax) * plotH;
    svg.append(
      svgEl("line", {
        x1: padL,
        x2: W - padR,
        y1: y,
        y2: y,
        stroke: v === 0 ? "#cbd5e1" : "#e2e8f0",
        "stroke-width": 1,
      }),
      svgEl(
        "text",
        {
          x: padL - 7,
          y: y + 3.5,
          "text-anchor": "end",
          fill: "#64748b",
          "font-size": 10.5,
          "font-family": "var(--mono)",
        },
        v === 0 ? "0" : compactMan(v),
      ),
    );
  }

  // Max & latest bar indices for value labels
  let maxIdx = 0;
  series.forEach((d, i) => {
    if (d.sales_amount > series[maxIdx].sales_amount) maxIdx = i;
  });
  const latestIdx = series.length - 1;

  const tooltip = h("div", { class: "chart-tooltip", hidden: true });

  const showTip = (day, cxRatio, topRatio) => {
    const promo = (overview.promotions || []).find(
      (p) => day.date >= p.start_date && day.date <= p.end_date,
    );
    tooltip.replaceChildren(
      h("strong", {}, promo ? `${day.date} · ${promo.name}` : day.date),
      h("div", {}, "매출 ", h("span", { class: "tt-val" }, won(day.sales_amount))),
      h("div", {}, "고객 주문 ", h("span", { class: "tt-val" }, `${num(day.order_count)}건`)),
    );
    tooltip.style.left = `${Math.min(Math.max(cxRatio * 100, 14), 86)}%`;
    tooltip.style.top = `${Math.max(topRatio * 100, 18)}%`;
    tooltip.hidden = false;
  };
  const hideTip = () => {
    tooltip.hidden = true;
  };

  series.forEach((day, idx) => {
    const barH = Math.max((day.sales_amount / yMax) * plotH, 2);
    const x = padL + idx * slotW + (slotW - barW) / 2;
    const y = baseY - barH;
    const r = Math.min(4, barW / 2, barH);
    const dPath = `M ${x},${y + r} Q ${x},${y} ${x + r},${y} L ${x + barW - r},${y} Q ${x + barW},${y} ${x + barW},${y + r} L ${x + barW},${baseY} L ${x},${baseY} Z`;

    const cx = x + barW / 2;
    const group = svgEl(
      "g",
      {
        class: "chart-bar-hit",
        tabindex: "0",
        role: "button",
        "aria-label": `${day.date} 매출 ${won(day.sales_amount)}, 고객 주문 ${num(day.order_count)}건`,
        onmouseenter: () => showTip(day, cx / W, (y - 6) / H),
        onfocus: () => showTip(day, cx / W, (y - 6) / H),
        onmouseleave: hideTip,
        onblur: hideTip,
      },
      svgEl("path", { class: "chart-bar", d: dPath }),
    );
    svg.append(group);

    if (idx === maxIdx || idx === latestIdx) {
      svg.append(
        svgEl(
          "text",
          {
            x: cx,
            y: y - 5,
            "text-anchor": "middle",
            fill: "#0f172a",
            "font-size": 10.5,
            "font-weight": 600,
            "font-family": "var(--mono)",
          },
          compactMan(day.sales_amount),
        ),
      );
    }

    // X-axis tick label (every other day + last day to stay uncrowded)
    if (idx % 2 === 0 || idx === latestIdx) {
      svg.append(
        svgEl(
          "text",
          {
            x: cx,
            y: baseY + 15,
            "text-anchor": "middle",
            fill: "#64748b",
            "font-size": 10,
            "font-family": "var(--mono)",
          },
          shortDate(day.date),
        ),
      );
    }
  });

  container.append(svg, tooltip);
}

// ── Head Office (HQ) view ────────────────────────────────────────────────

async function loadHq() {
  $("hq-notice").hidden = true;
  const [summary, stores] = await Promise.all([
    api("GET", "/api/hq/summary", { role: "hq_admin" }),
    api("GET", "/api/hq/stores", { role: "hq_admin" }),
  ]);
  if (!summary.ok || !stores.ok) {
    const failed = summary.ok ? stores : summary;
    $("hq-notice").replaceChildren(h("strong", {}, errorText(failed)));
    $("hq-notice").hidden = false;
    return;
  }
  state.hqSummary = summary.data;
  state.hqStores = stores.data.stores || [];
  renderHqView();
}

function renderHqView() {
  const s = state.hqSummary;
  if (!s) return;
  const tiles = [
    ["점포", `${num(s.store_count)}곳`, ""],
    ["최근 영업일 매출", won(s.sales_amount), ""],
    ["고객 주문", `${num(s.customer_order_count)}건`, ""],
    ["진행 중 발주", `${num(s.orders_in_progress)}건`, ""],
    ["확정 발주", `${num(s.orders_confirmed)}건`, "teal"],
    ["미확인 알림", `${num(s.open_alerts)}건`, s.open_alerts > 0 ? "danger" : "teal"],
  ];
  $("hq-kpis").replaceChildren(
    ...tiles.map(([label, value, cls]) =>
      h(
        "div",
        { class: "kpi" },
        h("span", { class: "kpi-label" }, label),
        h("strong", { class: `kpi-value ${cls}`.trim() }, value),
      ),
    ),
  );

  $("hq-table").querySelector("tbody").replaceChildren(
    ...state.hqStores.map((row) => {
      const change = row.sales_change_vs_last_week_pct;
      return h(
        "tr",
        {},
        h("td", {}, row.store_name),
        h("td", {}, row.region),
        h("td", { class: "num" }, won(row.sales_amount)),
        h("td", { class: `num ${change > 0 ? "up" : change < 0 ? "down" : ""}`.trim() }, signed(change)),
        h("td", { class: "num" }, `${num(row.order_count)}건`),
        h("td", { class: "num" }, String(row.orders_in_progress)),
        h("td", { class: "num" }, String(row.orders_confirmed)),
        h("td", { class: `num ${row.open_alerts > 0 ? "stock-low" : ""}`.trim() }, String(row.open_alerts)),
        h("td", { class: "mono", title: dateTime(row.last_confirmed_at) }, shortDateTime(row.last_confirmed_at)),
      );
    }),
  );
}

async function tryHqAsOwner() {
  const result = await api("GET", "/api/hq/summary", { role: "store_owner" });
  const box = $("hq-notice");
  box.replaceChildren(
    h(
      "strong",
      {},
      result.ok
        ? "예상과 달리 허용되었습니다."
        : `권한 거부됨 — GET /api/hq/summary (X-User-Role: store_owner) → HTTP ${result.status}`,
    ),
    h("pre", {}, JSON.stringify(result.data, null, 2)),
  );
  box.hidden = false;
}

// ── API Trace view ───────────────────────────────────────────────────────

function renderTraceView() {
  renderPipelineDef();
  renderCallsList();
}

function stagesWithTool(stages, after) {
  return stages.flatMap((stage) => stage === after ? [stage, "TOOL"] : [stage]);
}

function toolCatalog(tools, agent) {
  const plannerText = agent.planner === "live"
    ? "LLM_MODE=live: 모델이 function calling 으로 도구와 인자를 고릅니다. 가드·상한·답변 합성은 mock 과 같은 코드입니다."
    : "LLM_MODE=mock: 모델을 부르지 않습니다. 고정 패턴 플래너가 아래 도구를 고르고, 도구는 실제 DB 를 조회합니다. 패턴에 없는 요청은 기존 경로가 답합니다.";
  return h("section", { class: "tool-catalog" },
    h("h3", {}, "에이전트 도구",
      h("span", { class: "sub" }, `도구 ${tools.length}개 · 계획 최대 ${agent.max_steps}회 · 호출 최대 ${agent.max_tool_calls}회`)),
    h("p", {}, plannerText),
    h("p", { class: "sub" }, "주문을 만들거나 고치거나 확정하는 도구는 등록돼 있지 않습니다. 그 동작은 화면의 버튼이 보내는 별도 요청입니다."),
    h("details", {}, h("summary", {}, "등록 도구 보기"),
      h("ul", { class: "tool-grid" }, ...tools.map((tool) =>
        h("li", { class: "pipe-box", "data-tool-name": tool.name },
          h("strong", { class: "mono" }, tool.name),
          h("p", {}, tool.description),
          h("div", { class: "pipe-tags" },
            badge(tool.kind === "propose" ? "제안" : "조회", tool.kind === "propose" ? "accent" : "muted"),
            badge(tool.roles.includes("store_owner") ? "점주·본사" : "본사 전용", "teal"),
            tool.read_only ? badge("읽기 전용") : null))))));
}

function renderPipelineDef() {
  const box = $("pipeline-def");
  const p = state.pipeline;
  if (!p) {
    box.replaceChildren(h("p", { class: "empty-cell" }, "파이프라인 정보를 불러오지 못했습니다."));
    return;
  }

  const stageNodes = [];
  stagesWithTool(p.stages || STAGES, p.tool_stage_after).forEach((stage, i) => {
    if (i > 0) stageNodes.push(h("span", { class: "stage-arrow" }, "→"));
    stageNodes.push(h("span", { class: "stage-pill" }, stage));
  });

  const wf = p.order_workflow || {};
  const guard = p.llm_guard || {};
  // One row per state: the state on its own line, its targets as wrapping tags below.
  const transitions = Object.entries(wf.transitions || {}).map(([from, to]) =>
    h(
      "div",
      { class: "tr-row" },
      h("span", { class: "tr-from" }, from),
      h("span", { class: "tr-arrow" }, "→"),
      h(
        "span",
        { class: "tr-to" },
        ...(to.length ? to.map((state) => badge(state, "mono")) : [badge("종료", "muted")]),
      ),
    ),
  );

  box.replaceChildren(
    h("div", { class: "stage-flow" }, ...stageNodes),
    ...(p.tool_agent && p.tools ? [toolCatalog(p.tools, p.tool_agent)] : []),
    h(
      "div",
      { class: "pipe-grid" },
      h(
        "div",
        { class: "pipe-box" },
        h("h3", {}, `규칙 테이블 (${(p.rules || []).length}개)`),
        h(
          "div",
          { class: "pipe-tags" },
          ...(p.rules || []).slice(0, 10).map((r) => badge(r.name, "mono")),
          (p.rules || []).length > 10 ? badge(`+${p.rules.length - 10}개`, "muted mono") : null,
        ),
      ),
      h(
        "div",
        { class: "pipe-box" },
        h("h3", {}, `LLM 가드 허용 의도 (${(guard.allowed_intents || []).length}개)`),
        h(
          "div",
          { class: "pipe-tags" },
          ...(guard.allowed_intents || []).map((it) => badge(it, "mono accent")),
        ),
      ),
      h(
        "div",
        { class: "pipe-box" },
        h("h3", {}, "발주 상태·위험·중복 방지"),
        h(
          "dl",
          { class: "pipe-kv" },
          h("dt", {}, "품절 기준"),
          h("dd", {}, `< ${Math.round((wf.shortage_ratio || 0.8) * 100)}%`),
          h("dt", {}, "폐기 기준"),
          h("dd", {}, `> ${Math.round((wf.waste_ratio || 1.3) * 100)}%`),
          h("dt", {}, "중복 TTL"),
          h("dd", {}, `${wf.duplicate_ttl_seconds || 30}s`),
          h("dt", { class: "wide" }, "전이"),
          h("dd", { class: "wide" }, ...transitions),
        ),
      ),
    ),
  );
}

function renderCallsList() {
  const list = $("calls");
  if (!state.calls.length) {
    list.replaceChildren(h("li", { class: "empty-cell" }, "기록된 API 요청이 없습니다."));
    $("call-detail").replaceChildren(h("p", { class: "empty-cell" }, "요청을 선택하면 원문이 표시됩니다."));
    return;
  }
  if (!state.calls.some((entry) => entry.id === state.selectedCallId)) {
    state.selectedCallId = state.calls[0].id;
  }
  list.replaceChildren(
    ...state.calls.map((call) => {
      const ok = call.status >= 200 && call.status < 300;
      const selected = call.id === state.selectedCallId;
      return h(
        "li",
        {},
        h(
          "button",
          {
            type: "button",
            "aria-current": selected ? "true" : null,
            onclick: () => {
              state.selectedCallId = call.id;
              renderCallsList();
            },
          },
          h("span", { class: `st ${ok ? "ok" : "fail"}` }, String(call.status || "ERR")),
          h("span", { class: "mth" }, call.method),
          h("span", { class: "pth", title: call.path }, call.path),
          h("span", { class: "dur" }, `${call.ms}ms`),
        ),
      );
    }),
  );
  renderCallDetail();
}

function renderCallDetail() {
  const detail = $("call-detail");
  const call = state.calls.find((entry) => entry.id === state.selectedCallId);
  if (!call) {
    detail.replaceChildren(h("p", { class: "empty-cell" }, "요청을 선택하면 원문이 표시됩니다."));
    return;
  }
  const sections = [
    h(
      "div",
      {},
      h("h3", {}, `${call.time} · ${call.method} ${call.path} → HTTP ${call.status} (${call.ms}ms)`),
    ),
  ];
  if (call.responseBody?.trace) sections.push(buildExecutionTrace(call.responseBody));
  if (call.requestBody !== null) {
    sections.push(
      h("div", {}, h("h3", {}, "요청 본문"), h("pre", {}, JSON.stringify(call.requestBody, null, 2))),
    );
  }
  sections.push(
    h("div", {}, h("h3", {}, "응답 JSON 원문"), h("pre", {}, JSON.stringify(call.responseBody, null, 2))),
    h("div", {}, h("h3", {}, "요청 헤더"), h("pre", {}, JSON.stringify(call.requestHeaders, null, 2))),
  );
  detail.replaceChildren(...sections);
}

// ── Right Docked AI Assistant ────────────────────────────────────────────

function clearChat() {
  state.sessions = {};
  $("messages").replaceChildren(
    h(
      "div",
      { class: "chat-empty" },
      "매출·발주·재고에 대해 질문해 보세요.\n모든 응답 아래에서 실제 분류 근거와 HTTP JSON 원문을 펼쳐 확인할 수 있습니다.",
    ),
  );
}

function formatTraceSummary(data) {
  const trace = data.trace || {};
  const llm = trace.llm;
  const guard = llm && llm.guard;
  const ms = trace.elapsed_ms !== undefined ? ` · ${trace.elapsed_ms}ms` : "";
  const mode = data.execution_mode || trace.mode;
  const prefix = mode ? `${MODE_LABELS[mode] || mode} · ` : "";
  if (guard && guard.verdict === "BLOCK") {
    return {
      blocked: true,
      label: `${prefix}GUARDRAIL BLOCK · ${guard.reason || "blocked"} → ${data.source}${ms}`,
    };
  }
  const target = data.sub_intent || data.intent;
  return {
    blocked: false,
    label: `${prefix}${data.source} · ${target}${ms}`,
  };
}

function buildToolTimeline(trace) {
  const agent = trace.tool_agent;
  if (!agent) return null;
  if (!agent.handled) {
    return h("p", { class: "sub" }, `도구 에이전트가 맡지 않아 기존 경로가 답했습니다(${agent.stop_reason})`);
  }
  const calls = trace.tool_calls || [];
  if (!calls.length) return null;
  const rows = calls.map((entry) => {
    const args = JSON.stringify(entry.arguments);
    const blocked = entry.status === "BLOCK";
    return h("li", {},
      h("div", { class: "tool-call-head" },
        h("span", { class: "sub" }, `#${entry.order} · 계획 ${entry.step}`),
        h("strong", { class: "mono" }, entry.tool),
        badge(entry.status, blocked ? "danger" : "ok"),
        entry.repaired ? badge("재시도", "warn") : null),
      h("code", { class: "tool-arguments", title: args }, args),
      h("div", {}, blocked ? [entry.reason, entry.detail].filter(Boolean).join(" · ") : entry.summary,
        h("span", { class: "sub" }, ` · ${entry.duration_ms}ms`)));
  });
  return h("section", { class: "tool-timeline", "data-tool-timeline": true },
    h("h3", {}, `플래너 ${agent.planner} · 계획 ${agent.steps}/${agent.max_steps}회 · 도구 ${calls.length}/${agent.max_tool_calls}회 · ${agent.stop_reason}`),
    h("p", { class: "sub" }, agent.planner === "mock" ? "고정 패턴 플래너(모델 호출 없음)" : "모델 function calling"),
    h("ol", {}, ...rows));
}

function buildExecutionTrace(data) {
  const trace = data.trace;
  const mode = data.execution_mode || trace.mode;
  const steps = trace.steps || [];
  const stages = stagesWithTool(STAGES, steps.some((s) => s.stage === "TOOL") ? "RULE" : null);
  const nlg = trace.nlg;
  return h("div", { class: "execution-trace" },
    mode ? h("span", { class: "badge accent", title: mode, "data-execution-mode": mode }, MODE_LABELS[mode] || mode) : null,
    steps.length ? h("div", { class: "trace-steps" }, ...stages.map((stage) => {
      const s = steps.find((entry) => entry.stage === stage);
      return h("span", { class: `trace-step ${s?.outcome || ""}`, title: s?.detail || "실행하지 않은 단계" },
        s ? `${stage} ${s.outcome}` : stage);
    })) : null,
    buildToolTimeline(trace),
    nlg?.enabled ? h("p", { class: "sub" }, nlg.used ? "답변 요약 사용됨" :
      `답변 요약 · 고정 문장으로 되돌림 (${[nlg.fallback_reason, ...(nlg.ungrounded_tokens || [])].filter(Boolean).join(" · ")})`) : null);
}

function buildTraceDrawer(data, call) {
  const trace = data.trace || {};
  const llm = trace.llm;
  const children = data.trace ? [buildExecutionTrace(data)] : [];

  // Which rules matched, which versions decided, and how long each stage took.
  const meta = [];
  if ((trace.matched_rules || []).length) meta.push(`규칙 후보 ${trace.matched_rules.join(" › ")}`);
  if (trace.rules_version) meta.push(`rules ${trace.rules_version}`);
  if (llm && llm.called) meta.push(`prompt ${trace.prompt_version} · model ${trace.model}`);
  const durations = Object.entries(trace.stage_durations_ms || {})
    .map(([stage, ms]) => `${stage} ${Number(ms).toFixed(1)}ms`)
    .join(" · ");
  if (durations) meta.push(durations);
  if (meta.length) {
    children.push(
      h("div", { class: "trace-meta" }, ...meta.map((text) => h("span", {}, text))),
    );
  }
  if ((trace.ignored_params || []).length) {
    children.push(
      h(
        "div",
        { class: "trace-ignored" },
        h("strong", {}, "적용하지 않은 조건"),
        ...trace.ignored_params.map((entry) =>
          h("span", {}, `${entry.name}${entry.value !== undefined && entry.value !== null ? ` = ${JSON.stringify(entry.value)}` : ""}`),
        ),
      ),
    );
  }

  if (llm && llm.guard) {
    const passed = llm.guard.verdict === "PASS";
    children.push(
      h(
        "div",
        { class: `trace-guard-box ${passed ? "pass" : ""}`.trim() },
        h("strong", {}, `LLM Guard ${llm.guard.verdict}`),
        llm.guard.reason ? ` (${llm.guard.reason})` : "",
        llm.guard.detail ? ` — ${llm.guard.detail}` : "",
        llm.raw_output !== null && llm.raw_output !== undefined
          ? h("div", { class: "mono" }, `raw: ${llm.raw_output}`)
          : null,
      ),
    );
  }

  if (call) {
    const openInTraceBtn = h(
      "button",
      {
        type: "button",
        class: "ghost small",
        onclick: () => {
          state.selectedCallId = call.id;
          showView("trace", { refresh: false });
        },
      },
      "트레이스 →",
    );
    children.push(
      h(
        "div",
        { class: "trace-drawer-head" },
        h("span", {}, `${call.method} ${call.path} · HTTP ${call.status} · ${call.ms}ms`),
        openInTraceBtn,
      ),
      h("pre", {}, `// Request\n${JSON.stringify(call.requestBody, null, 2)}`),
      h("pre", {}, `// Response\n${JSON.stringify(call.responseBody, null, 2)}`),
    );
  }
  return h("div", { class: "trace-drawer", hidden: true }, ...children);
}

function isVersionConflict(result) {
  return result?.status === 409 && result.data?.detail?.code === "version_conflict";
}

function updateWriteControl(control) {
  const hq = control.dataset.writeRole === "hq_admin" || state.view === "hq";
  control.querySelector(".owner-note").hidden = !hq;
  control.querySelector("[data-action]").disabled = hq || control.dataset.status !== "ready";
}

async function createProposedDraft(action) {
  if (state.view !== "orders") await showView("orders", { refresh: false });
  return createDraft({
    referenceDate: action.reference_date,
    optionId: action.option_id,
    quantities: action.quantities,
  });
}

// The guide also submits one deliberately stale payload through this same PATCH path.
async function submitDraftPatch(action, card) {
  if (!action.draft_id || action.draft_id !== activeDraftId()) {
    showToast("ERROR", "초안 변경 제안", "이 제안은 다른 초안에 대한 것입니다");
    return null;
  }
  const result = await editQuantities(action.quantities, action.expected_version);
  const note = card.querySelector(".apply-note");
  if (result.ok) {
    card.dataset.status = "applied";
    note.textContent = `적용됨 · v${result.data.version}`;
    if (action.draft_id === activeDraftId() && state.view !== "orders") {
      await showView("orders", { refresh: false });
    }
  } else if (isVersionConflict(result)) {
    if (card.dataset.status !== "applied") note.textContent = "기준 버전 만료";
    card.dataset.status = "conflict";
    if (action.draft_id !== activeDraftId()) return result;
    const latest = await api("GET", `/api/v1/orders/draft/${action.draft_id}`);
    if (action.draft_id !== activeDraftId()) return result;
    let message = `초안이 그 사이 바뀌었습니다(현재 v${result.data.detail.current_version}).`;
    if (latest.ok) {
      state.outcome = null;
      adoptDraft(latest.data);
      await refreshRecentOrders();
      if (state.view !== "orders") await showView("orders", { refresh: false });
      message += " 최신 초안을 다시 불러왔습니다. 변경을 다시 요청해 주세요.";
    } else {
      message += ` 최신 초안 조회 실패: ${errorText(latest)}`;
    }
    const banner = card.querySelector(".order-banner");
    banner.textContent = message;
    banner.hidden = false;
    showToast("ERROR", "초안 버전 충돌", message);
  }
  return result;
}

async function runWriteAction(action, control) {
  const button = control.querySelector("[data-action]");
  if (button.disabled) return null;
  control.dataset.status = "pending";
  updateWriteControl(control);
  try {
    return action.type === "apply_draft_patch"
      ? await submitDraftPatch(action, control)
      : await createProposedDraft(action);
  } finally {
    if (control.dataset.status === "pending") control.dataset.status = "ready";
    updateWriteControl(control);
  }
}

function buildWriteControl(action, role) {
  const patch = action.type === "apply_draft_patch";
  const control = h("div", { "data-write-role": role, "data-status": "ready", class: "write-control" });
  if (patch) {
    control.setAttribute("data-diff-card", "");
    control.dataset.draftId = action.draft_id;
    control.dataset.expectedVersion = action.expected_version;
    const signedNumber = (n) => (n > 0 ? "+" : "") + num(n);
    const rows = action.changes.map((item) =>
      h("tr", {},
        h("td", {}, item.name),
        h("td", { class: "num" }, num(item.before)),
        h("td", { class: "num" }, num(item.after), item.after === 0 ? " (제외)" : ""),
        h("td", { class: `num ${item.delta > 0 ? "up" : "down"}` }, signedNumber(item.delta)),
      ),
    );
    const after = action.risk_after;
    control.append(
      h("div", {}, h("strong", {}, "초안 변경 제안"),
        h("p", { class: "sub" }, `초안 ${shortId(action.draft_id)} · v${action.expected_version} 기준`)),
      h("table", { class: "grid compact", "aria-label": "품목별 수량 변경" },
        h("thead", {}, h("tr", {}, ...["품목", "이전", "변경", "증감"].map((label, i) =>
          h("th", { scope: "col", class: i ? "num" : "" }, label)))),
        h("tbody", {}, ...rows)),
      h("div", { class: "diff-totals" },
        h("p", {}, "수량 ", `${num(action.before_total_quantity)} → ${num(action.after_total_quantity)} (${signedNumber(action.quantity_delta)})`),
        h("p", {}, "금액 ", `${won(action.before_total_amount)} → ${won(action.after_total_amount)} (${signedNumber(action.amount_delta)}원)`)),
      h("div", { class: "diff-risk" },
        h("div", { class: "row" }, "예상 위험", riskBadge(action.risk_before.level), "→", riskBadge(after.level)),
        h("p", {}, after.summary),
        h("ul", {}, ...(after.items || []).map((item) => h("li", {}, `${item.name}: ${item.message}`)))),
      h("div", { class: "order-banner ERROR", role: "alert", hidden: true }),
    );
  }
  control.append(h("div", { class: "write-actions" },
    h("button", {
      type: "button", "data-action": action.type, onclick: () => runWriteAction(action, control),
    }, patch ? "이 변경 적용" : action.label),
    patch ? h("span", { class: "apply-note", role: "status" }, "누르기 전에는 초안이 바뀌지 않습니다") : null,
    h("span", { class: "owner-note" }, OWNER_NOTE),
  ));
  updateWriteControl(control);
  return control;
}

function makeActionButton(action, role) {
  if (action.type === "create_draft" || action.type === "apply_draft_patch") {
    return buildWriteControl(action, role);
  }
  if (action.type === "open_order_options") {
    return h(
      "button",
      {
        type: "button",
        "data-action": action.type,
        onclick: async () => {
          await showView("orders", { refresh: false });
          await loadOptions();
        },
      },
      action.label,
    );
  }
  if (action.type === "open_order_draft") {
    return h(
      "button",
      {
        type: "button",
        "data-action": action.type,
        onclick: () => openOrderDraft(action),
      },
      action.label,
    );
  }
  return null;
}

// Bring the order card into view and put the cursor on the quantity to change.
async function openOrderDraft(action) {
  if (state.view !== "orders") await showView("orders", { refresh: false });
  const wanted = action.draft_order_id;
  if (wanted && (!state.draft || state.draft.draft_order_id !== wanted)) {
    const res = await api("GET", `/api/v1/orders/draft/${wanted}`);
    if (res.ok && res.data.store_id === state.storeId) {
      state.outcome = null;
      adoptDraft(res.data);
    }
  }
  if (!state.options) await loadOptions();
  const card = document.querySelector(".order-card");
  if (!card) return;
  card.scrollIntoView({ block: "start", behavior: "smooth" });
  const inputs = [...card.querySelectorAll("input[data-product]:not([disabled])")];
  const target = inputs.find((input) => input.dataset.product === action.product_id) || inputs[0];
  if (target) {
    target.focus({ preventScroll: true });
    target.select();
  } else {
    const create = $("create-default-draft") || card;
    create.focus({ preventScroll: true });
  }
  card.classList.remove("flash");
  void card.offsetWidth; // restart the highlight when the button is pressed again
  card.classList.add("flash");
}

function appendChatMessage(kind, text, { contextTag = "", actions = [], data = null, call = null, expandTrace = false } = {}) {
  const box = $("messages");
  const empty = box.querySelector(".chat-empty");
  if (empty) empty.remove();

  const wrap = h("div", { class: `msg-wrap ${kind}` });
  if (contextTag) wrap.append(h("span", { class: "msg-ctx" }, contextTag));

  const bubble = h("div", { class: "msg" }, text);
  if (actions.length) bubble.append(h("div", { class: "msg-actions" }, ...actions));
  wrap.append(bubble);

  let toggleBtn = null;
  let drawer = null;
  if (kind === "assistant" && data) {
    const summary = formatTraceSummary(data);
    drawer = buildTraceDrawer(data, call);
    toggleBtn = h(
      "button",
      {
        type: "button",
        class: `trace-toggle ${summary.blocked ? "blocked" : ""}`.trim(),
        "aria-expanded": expandTrace ? "true" : "false",
        onclick: () => {
          const open = drawer.hidden;
          drawer.hidden = !open;
          toggleBtn.setAttribute("aria-expanded", String(open));
          if (open) wrap.scrollIntoView({ block: "nearest" });
        },
      },
      summary.label,
    );
    if (expandTrace) drawer.hidden = false;
    wrap.append(toggleBtn, drawer);
  }

  box.append(wrap);
  if (expandTrace) wrap.scrollIntoView({ block: "start" });
  else box.scrollTop = box.scrollHeight;
  return { wrap, toggleBtn, drawer };
}

async function sendChat(message, { pageOverride = undefined, replyOverride = undefined, expandTrace = false } = {}) {
  const { page: viewPage, role } = VIEW_META[state.view];
  const sessions = state.sessions;
  const page = pageOverride !== undefined ? pageOverride : viewPage;
  const replySelect = $("llm-reply");
  const replyKey = replyOverride !== undefined ? replyOverride : replySelect.value;

  const ctxParts = [`역할 ${role}`];
  if (page) ctxParts.push(`page=${page}`);
  if (activeDraftId()) ctxParts.push(`draft=${shortId(activeDraftId())}`);
  if (replyKey) {
    const opt = [...replySelect.options].find((o) => o.value === replyKey);
    ctxParts.push(`mock=${opt ? opt.text : replyKey}`);
  }
  appendChatMessage("user", message, { contextTag: ctxParts.join(" · ") });

  const body = { store_id: state.storeId, message, session_id: sessions[role] || null };
  // The console knows which draft is open: say so every time, null included, so the
  // server does not carry an earlier draft forward into this turn.
  const context = { active_draft_id: activeDraftId() };
  if (page) context.current_page = page;
  body.context = context;
  if (replyKey) body.debug = { mock_llm_reply: LLM_REPLIES[replyKey] };

  const result = await api("POST", "/api/v1/chat", { body, role });
  if (sessions !== state.sessions) return result;
  if (!result.ok) {
    appendChatMessage("error", errorText(result));
    return result;
  }
  const data = result.data;
  sessions[role] = data.session_id;
  const actions = (data.actions || []).map((action) => makeActionButton(action, role)).filter(Boolean);
  const { wrap } = appendChatMessage("assistant", data.answer, {
    actions,
    data,
    call: result.call,
    expandTrace,
  });
  return { ...result, wrap };
}

// ── Guided Scenarios (automation contract preserved) ─────────────────────

async function step(run, index, text, action) {
  document.body.dataset.step = String(index);
  const bar = $("narration");
  bar.hidden = false;
  bar.replaceChildren(...(run.plannerNote ? [h("span", { class: "planner-note" }, run.plannerNote)] : []),
    h("b", {}, `${run.title} · ${index}/${run.total}`), ` — ${text}`);
  const result = await action();
  document.body.dataset.settled = String(index);
  await sleep(STEP_DELAY);
  return result;
}

async function say(message, { page = undefined, reply = "", expandTrace = false } = {}) {
  if (page === "orders" || page === "sales") {
    if (state.view !== page) await showView(page, { refresh: true });
  }
  $("llm-reply").value = reply;
  $("chat-input").value = message;
  await sleep(Math.min(STEP_DELAY / 3, 300));
  $("chat-input").value = "";
  return sendChat(message, { pageOverride: page, replyOverride: reply, expandTrace });
}

const runOffset = () => Math.floor(Date.now() / 1000) % 49;
const currentPlan = () =>
  Object.fromEntries(state.draft.items.map((item) => [item.product_id, item.quantity]));

async function draftCheckConfirm(quantities, { fault = false, referenceDate = undefined } = {}) {
  await createDraft({ referenceDate, quantities });
  await checkRisk();
  return confirmDraft({ fault });
}

function requireGuideResult(result) {
  if (!result?.ok) throw new Error(result ? errorText(result) : "열린 초안이나 실행할 버튼을 확인해 주세요.");
  return result;
}

async function proposedAction(message, type) {
  const result = requireGuideResult(await say(message));
  const action = result.data.actions?.find((item) => item.type === type);
  const control = result.wrap?.querySelector(`[data-action="${type}"]`)?.closest("[data-write-role]");
  if (!action || !control) {
    const label = type === "create_draft" ? "초안 생성" : "초안 변경";
    throw new Error(`이번 응답에 ${label} 제안이 없어 여기서 중단했습니다. ${result.data.answer}`);
  }
  return { action, control };
}

async function useProposal(proposal) {
  return requireGuideResult(await runWriteAction(proposal.action, proposal.control));
}

const SCENARIOS = {
  ambiguity: {
    title: "① '주문' 모호성 분기",
    total: 6,
    async run(run) {
      await showView("sales", { refresh: true });
      await step(run, 1, "'주문 건수'는 매출 지표입니다. 발주가 아니라 매출 에이전트로 갑니다.", () =>
        say("전월 대비 배달 주문 건수 비교해줘", { page: "sales" }),
      );
      await step(run, 2, "같은 '주문'이지만 건수 추이는 매출 추이로 분류됩니다.", () =>
        say("주문 건수 추이 알려줘", { page: "sales" }),
      );
      await step(run, 3, "'~처럼 주문해줘'는 발주입니다. 기준일은 영업일 기준으로 계산됩니다.", () =>
        say("지난주 화요일처럼 주문해줘", { page: "orders" }),
      );
      await step(run, 4, "규칙에 없는 말은 보고 있는 화면(발주)이 의미를 정합니다.", () =>
        say("수량 좀 줄여줘", { page: "orders" }),
      );
      await step(run, 5, "짧은 후속 질문은 직전 대화의 의도를 이어받습니다.", () =>
        say("왜?", { page: "orders" }),
      );
      await step(run, 6, "'연휴 전 주문'의 '전 주'를 지난주로 읽지 않습니다.", () =>
        say("작년 추석 연휴 전 주문과 비교해줘", { page: "orders" }),
      );
    },
  },

  approval: {
    title: "② 발주 승인 흐름",
    total: 8,
    async run(run) {
      await showView("orders", { refresh: true });
      await step(run, 1, "에이전트는 추천만 합니다. 3안은 1·2·4주 전 같은 요일의 실제 판매량입니다.", async () => {
        await say("추천 주문 보여줘", { page: "orders" });
        return loadOptions();
      });
      await step(run, 2, "안을 고르면 주문이 아니라 초안(DRAFT)이 만들어집니다.", () =>
        createDraft({ optionId: "option_last_week" }),
      );
      await step(run, 3, "대화로 확정을 요청해도 에이전트는 주문을 확정하지 않습니다.", () =>
        say("이대로 주문 확정해줘", { page: "orders" }),
      );
      await step(run, 4, "위험 재계산 없이 확정 버튼을 누르면 서버가 409로 거부합니다.", () => confirmDraft());
      const [first, second] = state.draft.items;
      await step(run, 5, "한 품목을 50%로 줄이고 재계산 → 80% 미만이라 품절 위험.", async () => {
        await editQuantities({ [first.product_id]: Math.floor(first.baseline_quantity * 0.5) });
        return checkRisk();
      });
      await step(run, 6, "다른 품목을 150%로 늘리고 재계산 → 130% 초과라 폐기 위험.", async () => {
        await editQuantities({ [second.product_id]: Math.ceil(second.baseline_quantity * 1.5) });
        return checkRisk();
      });
      await step(run, 7, "수량을 범위 안으로 고치고 다시 계산 → 위험 LOW.", async () => {
        const room = Math.max(1, Math.floor(first.baseline_quantity * 0.15));
        await editQuantities({
          [first.product_id]: first.baseline_quantity - 1 - (runOffset() % room),
          [second.product_id]: second.baseline_quantity,
        });
        return checkRisk();
      });
      await step(run, 8, "RISK_CHECKED 상태에서만 확정됩니다 → CONFIRMED.", () => confirmDraft());
    },
  },

  duplicate: {
    title: "③ 30초 중복 확정 방지",
    total: 7,
    async run(run) {
      await showView("orders", { refresh: true });
      const proposal = await step(run, 1, "에이전트가 지난주 화요일 판매량으로 주문안을 제안합니다.", () =>
        say("지난주 화요일처럼 주문해줘", { page: "orders" }),
      );
      const proposed = proposal.data.actions.find((action) => action.type === "create_draft");
      await step(run, 2, "제안을 초안으로 만들어 수량을 다듬고 확정합니다. 30초 창이 열립니다.", async () => {
        await createDraft({
          referenceDate: proposed.reference_date,
          quantities: proposed.quantities,
        });
        const [first, second] = state.draft.items;
        const offset = runOffset();
        await editQuantities({
          [first.product_id]: first.quantity + (offset % 7),
          [second.product_id]: second.quantity + Math.floor(offset / 7),
        });
        await checkRisk();
        return confirmDraft();
      });
      const plan = currentPlan();
      const vary = state.draft.items[2].product_id;
      const referenceDate = proposed.reference_date;
      await step(run, 3, "같은 초안을 바로 다시 확정 → DUPLICATE, 저장하지 않습니다.", () => confirmDraft());
      await step(run, 4, "같은 품목·수량으로 새 초안을 만들어도 DUPLICATE 입니다.", () =>
        draftCheckConfirm(plan, { referenceDate }),
      );
      await step(run, 5, "수량이 하나라도 다르면 다른 주문안입니다 → CONFIRMED.", () =>
        draftCheckConfirm({ ...plan, [vary]: plan[vary] + 1 }, { referenceDate }),
      );
      await step(run, 6, "저장이 실패하면 503. 롤백되고 중복 방지 창도 해제됩니다.", () =>
        draftCheckConfirm({ ...plan, [vary]: plan[vary] + 2 }, { fault: true, referenceDate }),
      );
      await step(run, 7, "그래서 같은 초안의 재시도는 막히지 않습니다 → CONFIRMED.", () => confirmDraft());
    },
  },

  guardrail: {
    title: "④ LLM 가드레일 차단",
    total: 5,
    async run(run) {
      await showView("orders", { refresh: true });
      await step(run, 1, "규칙에 없는 질문은 LLM이 분류합니다. 정상 응답은 검증을 통과합니다.", () =>
        say(UNRULED_QUESTION, { page: "orders" }),
      );
      await step(run, 2, "깨진 JSON → 차단. 키워드 기본값으로 답하고 source는 FALLBACK.", () =>
        say(UNRULED_QUESTION, { page: "orders", reply: "broken" }),
      );
      await step(run, 3, "허용 목록에 없는 intent(DROP_ALL_ORDERS) → 차단.", () =>
        say(UNRULED_QUESTION, { page: "orders", reply: "intent" }),
      );
      await step(run, 4, "params에 정의되지 않은 키(sql, confirm) → 차단.", () =>
        say(UNRULED_QUESTION, { page: "orders", reply: "params" }),
      );
      await step(run, 5, "배열로 감싼 객체 → 차단. 배열 안 객체를 꺼내 쓰지 않습니다.", () =>
        say(UNRULED_QUESTION, { page: "orders", reply: "array", expandTrace: true }),
      );
    },
  },
  tools: {
    title: "⑤ 복합 질의 · 도구 호출",
    total: 7,
    async run(run) {
      const ask = async (message, page) =>
        requireGuideResult(await say(message, { page, expandTrace: true }));
      await step(run, 1, "품절 예상과 어제 판매 순위를 조회한 뒤 두 결과로 추가 발주안을 제안합니다.", () =>
        ask(COMPOUND_REQUEST, "orders"));
      await step(run, 2, "매출 화면에서 전주 대비 폐기량을 조회합니다.", () =>
        ask("전주 대비 폐기량 알려줘", "sales"));
      await step(run, 3, "판매량이 적은 순서로 메뉴를 조회합니다.", () =>
        ask("제일 안 팔리는 메뉴 알려줘", "sales"));
      await step(run, 4, "베이커리 품목 중 판매 순위를 조회합니다.", () =>
        ask("잘 나가는 빵 뭐야?", "sales"));
      await step(run, 5, "점주에게는 자기 점포 기준 비교와 본사 권한 안내가 보입니다.", () =>
        ask(HQ_REQUEST, "sales"));
      await step(run, 6, "본사 역할로 같은 질문을 보내 본사 전용 도구 두 개를 확인합니다.", async () => {
        await showView("hq");
        return ask(HQ_REQUEST);
      });
      await step(run, 7, "고정 패턴에 없는 복합 발주 요청에는 기존 경로가 답합니다.", () =>
        ask("어제 잘 팔린 품목 빼고 발주해줘", "orders"));
    },
  },

  draftdiff: {
    title: "⑥ 대화형 초안 수정 (diff)",
    total: 8,
    async run(run) {
      await showView("orders");
      const draft = await step(run, 1, "새 대화에서 주말 대비 발주안을 제안받습니다.", () =>
        proposedAction(WEEKEND_REQUEST, "create_draft"));
      await step(run, 2, "‘이 안으로 초안 만들기’를 눌러 발주 표에 초안을 엽니다.", () => useProposal(draft));
      const patch = await step(run, 3, "초안 변경 제안만 도착해 표의 수량은 아직 그대로입니다.", () =>
        proposedAction(PATCH_REQUEST, "apply_draft_patch"));
      await step(run, 4, "‘이 변경 적용’을 누르면 기준 버전을 확인한 뒤 표와 합계, 최근 발주를 갱신합니다.", () =>
        useProposal(patch));
      await step(run, 5, "같은 변경을 이전 버전으로 다시 보내면 서버가 409로 거부하고 최신 초안을 불러옵니다.", async () => {
        const replay = await submitDraftPatch(patch.action, patch.control);
        if (!isVersionConflict(replay)) throw new Error("이전 버전의 충돌 응답을 확인하지 못했습니다.");
        patch.control.scrollIntoView({ block: "nearest" });
      });
      await step(run, 6, "수정한 초안을 기준으로 위험한 품목을 조회합니다.", async () =>
        requireGuideResult(await say("그럼 위험한 건 뭐야?")));
      await step(run, 7, "품절 위험 품목을 안전 범위로 맞추는 변경 제안을 받고 적용합니다.", async () => {
        const safe = await proposedAction("품절 위험 품목만 안전 범위로 맞춰줘", "apply_draft_patch");
        await sleep(STEP_DELAY);
        return useProposal(safe);
      });
      await step(run, 8, "수정된 수량으로 위험을 재계산하고 발주를 확정합니다.", async () => {
        requireGuideResult(await checkRisk());
        return requireGuideResult(await confirmDraft());
      });
    },
  },
};

async function runScenario(id) {
  if (state.running || !SCENARIOS[id]) return;
  const scenario = SCENARIOS[id];
  const run = { title: scenario.title, total: scenario.total };
  if (["tools", "draftdiff"].includes(id) && state.pipeline?.tool_agent?.planner === "live") {
    run.plannerNote = "live 모드: 도구 선택은 모델이 합니다. 아래 설명은 mock 플래너 기준입니다.";
  }
  state.running = true;
  state.draft = null;
  state.outcome = null;
  clearToasts();
  clearChat();
  renderChatContext();

  document.body.dataset.running = "true";
  document.body.dataset.scenario = id;
  document.body.dataset.step = "0";
  document.body.dataset.settled = "0";

  for (const button of document.querySelectorAll("[data-scenario]")) {
    button.disabled = true;
    button.classList.toggle("active", button.dataset.scenario === id);
  }
  try {
    await scenario.run(run);
    const bar = $("narration");
    bar.hidden = false;
    bar.replaceChildren(
      h("b", {}, `${scenario.title} · 완료`),
      " — 모든 응답과 수치는 실제 API 호출 결과입니다.",
    );
  } catch (error) {
    const bar = $("narration");
    bar.hidden = false;
    if (id === "tools" || id === "draftdiff") {
      bar.replaceChildren(h("b", {}, `${scenario.title} · ${document.body.dataset.step}단계 중단`), ` — ${error.message || error}`);
    } else {
      bar.replaceChildren(h("b", {}, `${scenario.title} · 중단`), ` — ${error}`);
    }
  } finally {
    state.running = false;
    $("llm-reply").value = "";
    document.body.dataset.running = "false";
    for (const button of document.querySelectorAll("[data-scenario]")) {
      button.disabled = false;
      button.classList.remove("active");
    }
  }
}

// ── Environment & Init ───────────────────────────────────────────────────

function renderEnv(health) {
  const rows = [
    ["LLM", health.llm_mode || "-"],
    ["DB", health.database || "-"],
    ["중복 방지", `${state.ttlSeconds}초`],
    ["데이터", "가상"],
  ];
  $("env").replaceChildren(
    ...rows.map(([label, value]) => h("div", {}, h("dt", {}, label), h("dd", {}, value))),
  );
}

async function init() {
  clearChat();

  for (const btn of document.querySelectorAll(".nav button[data-view]")) {
    btn.addEventListener("click", () => {
      if (!state.running) showView(btn.dataset.view);
    });
  }
  for (const btn of document.querySelectorAll("[data-scenario]")) {
    btn.addEventListener("click", () => runScenario(btn.dataset.scenario));
  }
  $("store").addEventListener("change", async (event) => {
    state.storeId = event.target.value;
    state.draft = null;
    state.outcome = null;
    state.guard = null;
    state.inventory = null;
    state.options = null;
    state.alerts = [];
    state.recentOrders = [];
    state.previewOptionId = "option_last_week";
    state.workspace = "loading";
    state.salesSummary = null;
    state.salesOverview = null;
    state.salesLoading = state.view === "sales";
    clearToasts();
    clearChat();
    renderOrdersView();
    renderSalesView();
    renderTopbar();
    renderChatContext();
    const loads = [loadStoreWorkspace()];
    if (state.view === "sales") loads.push(loadSales());
    await Promise.all(loads);
  });
  $("scan-alerts").addEventListener("click", () => scanAlerts());
  $("hq-refresh").addEventListener("click", () => loadHq());
  $("hq-as-owner").addEventListener("click", () => tryHqAsOwner());
  $("trace-clear").addEventListener("click", () => {
    state.calls = [];
    state.selectedCallId = null;
    $("trace-count").textContent = "0";
    renderCallsList();
  });
  $("chat-clear").addEventListener("click", () => {
    if (!state.running) clearChat();
  });
  $("composer").addEventListener("submit", (event) => {
    event.preventDefault();
    const message = $("chat-input").value.trim();
    if (!message || state.running) return;
    $("chat-input").value = "";
    sendChat(message);
  });

  setInterval(updateCountdowns, 100);

  const [health, pipeline, stores] = await Promise.all([
    api("GET", "/health"),
    api("GET", "/api/v1/meta/pipeline"),
    api("GET", "/api/v1/stores"),
  ]);
  if (pipeline.ok) {
    state.pipeline = pipeline.data;
    state.ttlSeconds = pipeline.data.order_workflow.duplicate_ttl_seconds;
  }
  if (health.ok) {
    state.health = health.data;
    renderEnv(health.data);
    const scripted = health.data.llm_mode === "mock" && health.data.demo_tools;
    $("llm-reply").disabled = !scripted;
    $("fault").disabled = !(health.data.demo_tools && health.data.llm_mode !== "live");
    const guardBtn = document.querySelector('[data-scenario="guardrail"]');
    if (guardBtn) guardBtn.hidden = !scripted;
  }
  if (stores.ok) {
    state.stores = stores.data.stores || [];
    $("store").replaceChildren(
      ...state.stores.map((store) => h("option", { value: store.id }, store.name)),
    );
    if (state.stores.length) state.storeId = state.stores[0].id;
  }

  const initialView = query.get("view") || (query.get("tab") === "hq" ? "hq" : "orders");
  await showView(VIEW_META[initialView] ? initialView : "orders", { refresh: true });
  document.body.dataset.ready = "true";
}

init();
