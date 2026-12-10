import type {
  AlertItem,
  AlertStatus,
  ChannelBreakdownOutput,
  ChatResponse,
  ConfirmOrderResponse,
  InventoryResponse,
  OrderDetail,
  OrderOptionsResponse,
  Product,
  ProductRankingOutput,
  RelativePeriod,
  ReportEnvelope,
  SalesEventItem,
  SalesOverview,
  SalesSummary,
  SalesTrendOutput,
  StoreSummary,
  WasteSummaryOutput,
} from "@/mobile/types";

const ROLE_HEADER = "store_owner";
const USER_ID_HEADER = "demo-owner";

export interface ApiErrorDetail {
  code?: string;
  message?: string;
  current_version?: number;
  [key: string]: unknown;
}

export class ApiError extends Error {
  status: number;
  code: string;
  detail: ApiErrorDetail;

  constructor(status: number, code: string, message: string, detail: ApiErrorDetail = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
  }
}

export function isHttpError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

export function formatApiError(error: unknown): string {
  if (isHttpError(error)) {
    if (error.status === 403) {
      return `403 (${error.code}) — ${error.message}`;
    }
    if (error.status === 409) {
      return error.message;
    }
    if (error.status === 404 || error.status === 422) {
      return `${error.message} (${error.code})`;
    }
    return error.message;
  }
  if (error instanceof Error) return error.message;
  return "요청을 처리하지 못했습니다.";
}

async function request<T>(
  method: "GET" | "POST" | "PATCH",
  path: string,
  body?: unknown,
): Promise<T> {
  const headers: Record<string, string> = {
    "X-User-Role": ROLE_HEADER,
    "X-User-Id": USER_ID_HEADER,
  };
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "network_error", "서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.");
  }

  const json = await response.json().catch(() => null);
  if (!response.ok) {
    const rawDetail =
      json && typeof json === "object" && "detail" in json
        ? (json as { detail?: unknown }).detail
        : null;
    if (rawDetail && typeof rawDetail === "object") {
      const detail = rawDetail as ApiErrorDetail;
      const code = typeof detail.code === "string" ? detail.code : `http_${response.status}`;
      const message =
        typeof detail.message === "string"
          ? detail.message
          : "요청을 처리하지 못했습니다.";
      throw new ApiError(response.status, code, message, detail);
    }
    const msg =
      typeof rawDetail === "string"
        ? rawDetail
        : `요청을 처리하지 못했습니다 (HTTP ${response.status}).`;
    throw new ApiError(response.status, `http_${response.status}`, msg);
  }
  return json as T;
}

// ── Stores / Catalog / Inventory / Alerts / Sales ────────────────────────

export async function listStores(): Promise<StoreSummary[]> {
  const res = await request<{ stores: StoreSummary[] }>("GET", "/api/v1/stores");
  return res.stores;
}

export async function getStore(storeId: string): Promise<StoreSummary> {
  return request<StoreSummary>("GET", `/api/v1/stores/${encodeURIComponent(storeId)}`);
}

export async function listProducts(storeId: string, category?: string): Promise<Product[]> {
  const qs = category ? `?category=${encodeURIComponent(category)}` : "";
  const res = await request<{ products: Product[] }>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/products${qs}`,
  );
  return res.products;
}

export async function getInventory(storeId: string): Promise<InventoryResponse> {
  return request<InventoryResponse>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/inventory`,
  );
}

export async function listAlerts(storeId: string, status?: AlertStatus): Promise<AlertItem[]> {
  const qs = status ? `?status=${encodeURIComponent(status)}` : "";
  const res = await request<{ store_id: string; alerts: AlertItem[] }>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/alerts${qs}`,
  );
  return res.alerts;
}

export async function scanAlerts(storeId: string): Promise<AlertItem[]> {
  const res = await request<{ store_id: string; created: AlertItem[] }>(
    "POST",
    `/api/v1/stores/${encodeURIComponent(storeId)}/alerts/scan`,
  );
  return res.created;
}

export async function ackAlert(alertId: number): Promise<AlertItem> {
  return request<AlertItem>("POST", `/api/v1/alerts/${alertId}/ack`);
}

export async function getSalesSummary(storeId: string): Promise<SalesSummary> {
  return request<SalesSummary>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/sales/summary`,
  );
}

export async function getSalesOverview(storeId: string, days = 7): Promise<SalesOverview> {
  return request<SalesOverview>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/sales/overview?days=${days}`,
  );
}

export async function listEvents(from?: string, to?: string): Promise<SalesEventItem[]> {
  const params = new URLSearchParams();
  if (from) params.set("from", from);
  if (to) params.set("to", to);
  const qs = params.toString() ? `?${params.toString()}` : "";
  const res = await request<{ events: SalesEventItem[] }>("GET", `/api/v1/events${qs}`);
  return res.events;
}

// ── Orders ───────────────────────────────────────────────────────────────

export async function getOrderOptions(storeId: string): Promise<OrderOptionsResponse> {
  return request<OrderOptionsResponse>(
    "GET",
    `/api/v1/orders/${encodeURIComponent(storeId)}/options`,
  );
}

export interface CreateDraftBody {
  store_id: string;
  option_id?: string | null;
  reference_date?: string | null;
  quantities?: Record<string, number> | null;
}

export async function createOrderDraft(body: CreateDraftBody): Promise<OrderDetail> {
  const payload: Record<string, unknown> = { store_id: body.store_id };
  if (body.reference_date) {
    payload.reference_date = body.reference_date;
  } else if (body.option_id) {
    payload.option_id = body.option_id;
  }
  if (body.quantities && Object.keys(body.quantities).length > 0) {
    payload.quantities = body.quantities;
  }
  return request<OrderDetail>("POST", "/api/v1/orders/draft", payload);
}

export async function getOrderDraft(draftId: string): Promise<OrderDetail> {
  return request<OrderDetail>(
    "GET",
    `/api/v1/orders/draft/${encodeURIComponent(draftId)}`,
  );
}

export async function patchOrderDraft(
  draftId: string,
  quantities: Record<string, number>,
  expectedVersion?: number,
): Promise<OrderDetail> {
  const payload: Record<string, unknown> = { quantities };
  if (expectedVersion !== undefined) {
    payload.expected_version = expectedVersion;
  }
  return request<OrderDetail>(
    "PATCH",
    `/api/v1/orders/draft/${encodeURIComponent(draftId)}`,
    payload,
  );
}

export async function checkOrderRisk(
  draftId: string,
  quantities?: Record<string, number>,
): Promise<OrderDetail> {
  return request<OrderDetail>(
    "POST",
    `/api/v1/orders/draft/${encodeURIComponent(draftId)}/risk`,
    quantities ? { quantities } : undefined,
  );
}

export async function confirmOrder(draftOrderId: string): Promise<ConfirmOrderResponse> {
  return request<ConfirmOrderResponse>("POST", "/api/v1/orders/confirm", {
    draft_order_id: draftOrderId,
  });
}

export async function listRecentOrders(storeId: string): Promise<OrderDetail[]> {
  const res = await request<{ store_id: string; orders: OrderDetail[] }>(
    "GET",
    `/api/v1/orders/${encodeURIComponent(storeId)}`,
  );
  return res.orders;
}

// ── Chat ─────────────────────────────────────────────────────────────────

export interface SendChatBody {
  store_id: string;
  message: string;
  session_id?: string | null;
  context?: {
    current_page?: string;
    active_draft_id?: string;
  };
}

export async function sendChat(body: SendChatBody): Promise<ChatResponse> {
  const payload: Record<string, unknown> = {
    store_id: body.store_id,
    message: body.message,
  };
  if (body.session_id) payload.session_id = body.session_id;
  if (body.context && (body.context.current_page || body.context.active_draft_id)) {
    payload.context = body.context;
  }
  return request<ChatResponse>("POST", "/api/v1/chat", payload);
}

// ── Reports (Analysis) ───────────────────────────────────────────────────

export async function getSalesTrendReport(
  storeId: string,
  relativePeriod: RelativePeriod,
): Promise<SalesTrendOutput> {
  const res = await request<ReportEnvelope<SalesTrendOutput>>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/reports/sales-trend?relative_period=${encodeURIComponent(relativePeriod)}`,
  );
  return res.data;
}

export async function getProductRankingReport(
  storeId: string,
  relativePeriod: RelativePeriod,
  order: "top" | "bottom",
  limit = 5,
): Promise<ProductRankingOutput> {
  const params = new URLSearchParams({
    relative_period: relativePeriod,
    order,
    limit: String(limit),
  });
  const res = await request<ReportEnvelope<ProductRankingOutput>>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/reports/product-ranking?${params.toString()}`,
  );
  return res.data;
}

export async function getChannelReport(
  storeId: string,
  relativePeriod: RelativePeriod,
): Promise<ChannelBreakdownOutput> {
  const res = await request<ReportEnvelope<ChannelBreakdownOutput>>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/reports/channels?relative_period=${encodeURIComponent(relativePeriod)}`,
  );
  return res.data;
}

export async function getWasteReport(
  storeId: string,
  relativePeriod: RelativePeriod,
  limit = 5,
): Promise<WasteSummaryOutput> {
  const params = new URLSearchParams({
    relative_period: relativePeriod,
    limit: String(limit),
  });
  const res = await request<ReportEnvelope<WasteSummaryOutput>>(
    "GET",
    `/api/v1/stores/${encodeURIComponent(storeId)}/reports/waste?${params.toString()}`,
  );
  return res.data;
}

// ── Formatting helpers ───────────────────────────────────────────────────

export function formatKRW(value: number): string {
  return `₩${Math.round(value).toLocaleString("ko-KR")}`;
}

export function formatWon(value: number): string {
  return `${Math.round(value).toLocaleString("ko-KR")}원`;
}

export function formatSignedPct(value: number | null | undefined): string {
  if (value === null || value === undefined) return "-";
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(1)}%`;
}

export function formatShortDate(isoDate: string): string {
  const parts = isoDate.split("-");
  if (parts.length === 3) return `${parts[1]}/${parts[2]}`;
  return isoDate;
}

export function formatDateTime(isoStr: string | null | undefined): string {
  if (!isoStr) return "-";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

export function shortOrderId(id: string): string {
  return id ? id.slice(0, 8) : "-";
}
