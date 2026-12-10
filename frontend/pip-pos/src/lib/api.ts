import type {
  Alert,
  Confirm,
  Draft,
  Inventory,
  Options,
  Overview,
  Page,
  PeriodEvent,
  Pipeline,
  Product,
  Quantities,
  Reply,
  Reports,
  Store,
  Summary,
} from "../types";
import { registerProductCategories } from "./productImages";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public currentVersion?: number,
  ) {
    super(message);
  }
}

async function request<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const response = await fetch("/api/v1" + path, {
    method,
    headers: {
      "X-User-Role": "store_owner",
      "X-User-Id": "demo-owner",
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const json = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = json?.detail;
    const labels: Record<number, string> = {
      403: "접근 권한이 없습니다.",
      404: "요청한 데이터를 찾을 수 없습니다.",
      409: "상태가 변경되었습니다.",
      422: "입력값을 확인해 주세요.",
    };
    throw new ApiError(
      response.status,
      detail?.code ?? "http_error",
      detail?.message ??
        labels[response.status] ??
        "요청을 처리하지 못했습니다.",
      detail?.current_version,
    );
  }
  return json as T;
}
const id = encodeURIComponent;
const storePath = (store: string) => "/stores/" + id(store);
export const api = {
  stores: async () => (await request<{ stores: Store[] }>("/stores")).stores,
  async dashboard(store: string) {
    const path = storePath(store);
    const [summary, overview, inventory, products] = await Promise.all([
      request<Summary>(path + "/sales/summary"),
      request<Overview>(path + "/sales/overview?days=14"),
      request<Inventory>(path + "/inventory"),
      request<{ products: Product[] }>(path + "/products"),
    ]);
    registerProductCategories(products.products);
    return { summary, overview, inventory, products: products.products };
  },
  alerts: async (store: string) =>
    (await request<{ alerts: Alert[] }>(storePath(store) + "/alerts")).alerts,
  orders: async (store: string) =>
    (await request<{ orders: Draft[] }>("/orders/" + id(store))).orders,
  options: (store: string) =>
    request<Options>("/orders/" + id(store) + "/options"),
  draft: (draft: string) => request<Draft>("/orders/draft/" + id(draft)),
  create: (
    store: string,
    plan: {
      reference_date?: string;
      option_id?: string;
      quantities?: Quantities;
    },
  ) => request<Draft>("/orders/draft", "POST", { store_id: store, ...plan }),
  patch: (draft: string, quantities: Quantities, version: number) =>
    request<Draft>("/orders/draft/" + id(draft), "PATCH", {
      quantities,
      expected_version: version,
    }),
  risk: (draft: string) =>
    request<Draft>("/orders/draft/" + id(draft) + "/risk", "POST"),
  confirm: (draft: string) =>
    request<Confirm>("/orders/confirm", "POST", { draft_order_id: draft }),
  scan: (store: string) =>
    request<{ created: Alert[] }>(storePath(store) + "/alerts/scan", "POST"),
  ack: (alert: number) => request<Alert>("/alerts/" + alert + "/ack", "POST"),
  events: async () =>
    (
      await request<{ events: (PeriodEvent & { id: number; kind: string })[] }>(
        "/events",
      )
    ).events,
  meta: () => request<Pipeline>("/meta/pipeline"),
  async report<K extends keyof Reports>(
    store: string,
    key: K,
    params: Record<string, string> = {},
  ): Promise<Reports[K]> {
    return (
      await request<{ data: Reports[K] }>(
        storePath(store) +
          "/reports/" +
          key +
          "?" +
          new URLSearchParams(params),
      )
    ).data;
  },
  chat: (
    store: string,
    message: string,
    session: string | undefined,
    current_page: Page,
    active_draft_id?: string,
  ) =>
    request<Reply>("/chat", "POST", {
      store_id: store,
      message,
      session_id: session,
      context: { current_page, active_draft_id },
    }),
};
export type Dashboard = Awaited<ReturnType<typeof api.dashboard>> & {
  alerts: Alert[];
  orders: Draft[];
};
