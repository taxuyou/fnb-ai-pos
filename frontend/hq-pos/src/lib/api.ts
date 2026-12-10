import type {
  AlertItem,
  ApiErrorDetail,
  ChatRequest,
  ChatResponse,
  HqAlertsResponse,
  HqOrdersResponse,
  HqReportResponse,
  HqStoreRankingData,
  HqStoresResponse,
  HqSummary,
  OrderView,
  SalesEventsResponse,
  StoreAlertsResponse,
  StoreInventory,
  StoreOrdersResponse,
  StoreSalesOverview,
  StoreSalesSummary,
} from "../types/api";

const HQ_HEADERS: Record<string, string> = {
  "X-User-Role": "hq_admin",
  "X-User-Id": "demo-hq",
};

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly currentVersion?: number;

  constructor(status: number, code: string, message: string, currentVersion?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.currentVersion = currentVersion;
  }
}

function parseErrorPayload(status: number, payload: unknown): ApiError {
  if (payload && typeof payload === "object" && "detail" in payload) {
    const detail = (payload as { detail: unknown }).detail;
    if (detail && typeof detail === "object") {
      const obj = detail as ApiErrorDetail;
      const code = typeof obj.code === "string" ? obj.code : `http_${status}`;
      const message =
        typeof obj.message === "string"
          ? obj.message
          : `요청을 처리하지 못했습니다 (HTTP ${status}).`;
      return new ApiError(status, code, message, obj.current_version);
    }
    if (typeof detail === "string") {
      return new ApiError(status, `http_${status}`, detail);
    }
  }
  return new ApiError(status, `http_${status}`, `요청을 처리하지 못했습니다 (HTTP ${status}).`);
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {
    ...HQ_HEADERS,
    ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
  };

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (err) {
    throw new ApiError(0, "network_error", `네트워크 연결에 실패했습니다: ${String(err)}`);
  }

  const payload: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    throw parseErrorPayload(response.status, payload);
  }
  return payload as T;
}

export function formatApiError(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.status === 403) {
      return `권한이 없습니다 (${err.status} ${err.code}): ${err.message}`;
    }
    if (err.status === 404) {
      return `대상을 찾을 수 없습니다 (${err.status} ${err.code}): ${err.message}`;
    }
    if (err.status === 409) {
      return `상태 충돌이 발생했습니다 (${err.status} ${err.code}): ${err.message}`;
    }
    if (err.status === 422) {
      return `입력값이 올바르지 않습니다 (${err.status} ${err.code}): ${err.message}`;
    }
    return `${err.message} (${err.status || err.code})`;
  }
  return err instanceof Error ? err.message : "알 수 없는 오류가 발생했습니다.";
}

// ── HQ endpoints ─────────────────────────────────────────────────────────

export function getHqSummary(): Promise<HqSummary> {
  return request<HqSummary>("GET", "/api/hq/summary");
}

export function getHqStores(): Promise<HqStoresResponse> {
  return request<HqStoresResponse>("GET", "/api/hq/stores");
}

export function getHqStoreRanking(params?: {
  metric?: "sales_amount" | "order_count" | "sales_change_pct" | "open_alerts";
  order?: "top" | "bottom";
  limit?: number;
}): Promise<HqReportResponse<HqStoreRankingData>> {
  const search = new URLSearchParams();
  if (params?.metric) search.set("metric", params.metric);
  if (params?.order) search.set("order", params.order);
  if (params?.limit) search.set("limit", String(params.limit));
  const qs = search.toString();
  return request<HqReportResponse<HqStoreRankingData>>(
    "GET",
    `/api/hq/reports/store-ranking${qs ? `?${qs}` : ""}`,
  );
}

export function getHqAlerts(params?: {
  status?: "open" | "acknowledged" | "all";
  limit?: number;
}): Promise<HqAlertsResponse> {
  const search = new URLSearchParams();
  if (params?.status) search.set("status", params.status);
  if (params?.limit) search.set("limit", String(params.limit));
  const qs = search.toString();
  return request<HqAlertsResponse>("GET", `/api/hq/alerts${qs ? `?${qs}` : ""}`);
}

export function getHqOrders(params?: {
  status?: "DRAFT" | "RISK_CHECKED" | "CONFIRMED";
  limit?: number;
}): Promise<HqOrdersResponse> {
  const search = new URLSearchParams();
  if (params?.status) search.set("status", params.status);
  if (params?.limit) search.set("limit", String(params.limit));
  const qs = search.toString();
  return request<HqOrdersResponse>("GET", `/api/hq/orders${qs ? `?${qs}` : ""}`);
}

// ── Store read endpoints ─────────────────────────────────────────────────

export function getStoreSalesSummary(storeId: string): Promise<StoreSalesSummary> {
  return request<StoreSalesSummary>("GET", `/api/v1/stores/${encodeURIComponent(storeId)}/sales/summary`);
}

export function getStoreSalesOverview(storeId: string, days = 14): Promise<StoreSalesOverview> {
  return request<StoreSalesOverview>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/sales/overview?days=${days}`,
  );
}

export function getStoreInventory(storeId: string): Promise<StoreInventory> {
  return request<StoreInventory>("GET", `/api/v1/stores/${encodeURIComponent(storeId)}/inventory`);
}

export function getStoreAlerts(storeId: string): Promise<StoreAlertsResponse> {
  return request<StoreAlertsResponse>("GET", `/api/v1/stores/${encodeURIComponent(storeId)}/alerts`);
}

export function getStoreOrders(storeId: string): Promise<StoreOrdersResponse> {
  return request<StoreOrdersResponse>("GET", `/api/v1/orders/${encodeURIComponent(storeId)}`);
}

export function getEvents(params?: { from?: string; to?: string }): Promise<SalesEventsResponse> {
  const search = new URLSearchParams();
  if (params?.from) search.set("from", params.from);
  if (params?.to) search.set("to", params.to);
  const qs = search.toString();
  return request<SalesEventsResponse>("GET", `/api/v1/events${qs ? `?${qs}` : ""}`);
}

// ── Chat & write boundary endpoints ──────────────────────────────────────

export function postChat(body: ChatRequest): Promise<ChatResponse> {
  return request<ChatResponse>("POST", "/api/v1/chat", body);
}

export function acknowledgeAlert(alertId: number): Promise<AlertItem> {
  return request<AlertItem>("POST", `/api/v1/alerts/${alertId}/ack`);
}

export function createOrderDraft(body: {
  store_id: string;
  reference_date?: string | null;
  option_id?: string | null;
  quantities?: Record<string, number> | null;
}): Promise<OrderView> {
  return request<OrderView>("POST", "/api/v1/orders/draft", body);
}

export function patchOrderDraft(
  draftId: string,
  body: { quantities: Record<string, number>; expected_version: number },
): Promise<OrderView> {
  return request<OrderView>("PATCH", `/api/v1/orders/draft/${encodeURIComponent(draftId)}`, body);
}

export function getOrderDraft(draftId: string): Promise<OrderView> {
  return request<OrderView>("GET", `/api/v1/orders/draft/${encodeURIComponent(draftId)}`);
}
