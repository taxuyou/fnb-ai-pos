export interface ApiErrorDetail {
  code?: string;
  message?: string;
  current_version?: number;
}

export interface HqStoreRow {
  store_id: string;
  store_name: string;
  region: string;
  biz_date: string | null;
  sales_amount: number;
  order_count: number;
  sales_change_vs_last_week_pct: number | null;
  orders_in_progress: number;
  orders_confirmed: number;
  last_confirmed_at: string | null;
  open_alerts: number;
}

export interface HqStoresResponse {
  stores: HqStoreRow[];
}

export interface HqSummary {
  store_count: number;
  sales_amount: number;
  customer_order_count: number;
  orders_in_progress: number;
  orders_confirmed: number;
  open_alerts: number;
  stores_with_alerts: number;
  top_store: string | null;
}

export interface HqRankingRow {
  rank: number;
  store_id: string;
  store_name: string;
  region: string;
  biz_date: string | null;
  sales_amount: number;
  order_count: number;
  sales_change_vs_last_week_pct: number | null;
  orders_in_progress: number;
  orders_confirmed: number;
  open_alerts: number;
}

export interface HqStoreRankingData {
  metric: string;
  order: "top" | "bottom";
  rows: HqRankingRow[];
}

export interface HqReportResponse<T> {
  report: string;
  tool: string;
  data: T;
}

export interface StoreSalesSummary {
  store_id: string;
  biz_date: string;
  sales_amount: number;
  order_count: number;
  sales_change_vs_last_week_pct: number | null;
  order_count_change_vs_last_week_pct: number | null;
}

export interface DailySeriesPoint {
  date: string;
  sales_amount: number;
  order_count: number;
}

export interface ChannelBreakdownItem {
  channel: "in_store" | "takeout" | "delivery" | string;
  label: string;
  order_count: number;
  sales_amount: number;
  share_pct: number;
}

export interface TopProductItem {
  name: string;
  quantity: number;
  sales_amount: number;
}

export interface PromotionPeriod {
  name: string;
  start_date: string;
  end_date: string;
}

export interface StoreSalesOverview {
  store_id: string;
  start_date: string;
  end_date: string;
  sales_amount: number;
  order_count: number;
  series: DailySeriesPoint[];
  channels: ChannelBreakdownItem[];
  top_products: TopProductItem[];
  promotions: PromotionPeriod[];
}

export interface StoreInventoryItem {
  product_id: string;
  product_name: string;
  category: string;
  on_hand_qty: number;
  hourly_pace: number;
  hours_of_cover: number | null;
  safety_stock_qty: number;
  at_risk: boolean;
  updated_at: string | null;
}

export interface StoreInventory {
  store_id: string;
  lead_time_hours: number;
  items: StoreInventoryItem[];
}

export interface AlertItem {
  id: number;
  store_id: string;
  alert_type: string;
  severity: "HIGH" | "MEDIUM" | "LOW" | string;
  product_id: string | null;
  title: string;
  message: string;
  status: "OPEN" | "ACKNOWLEDGED" | string;
  created_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
}

export interface HqAlertItem extends AlertItem {
  store_name: string;
}

export interface StoreAlertsResponse {
  store_id: string;
  alerts: AlertItem[];
}

export interface HqAlertsResponse {
  alerts: HqAlertItem[];
}

export interface OrderItemView {
  product_id: string;
  product_name: string;
  quantity: number;
  baseline_quantity: number;
  unit_price: number;
}

export interface OrderRiskItemView {
  product_id: string;
  product_name: string;
  quantity: number;
  expected_quantity: number;
  risk_type: "SHORTAGE" | "WASTE" | string;
  message: string;
}

export interface OrderRiskView {
  level: "LOW" | "MEDIUM" | "HIGH" | string;
  summary: string;
  items: OrderRiskItemView[];
}

export interface OrderView {
  draft_order_id: string;
  store_id: string;
  option_id: string | null;
  option_label: string | null;
  baseline_source: string | null;
  version: number;
  status: "DRAFT" | "RISK_CHECKED" | "CONFIRMED" | string;
  total_quantity: number;
  total_amount: number;
  items: OrderItemView[];
  risk: OrderRiskView | null;
  created_by: string | null;
  created_at: string | null;
  risk_checked_at: string | null;
  confirmed_by: string | null;
  confirmed_at: string | null;
}

export interface HqOrderView extends OrderView {
  store_name: string;
}

export interface StoreOrdersResponse {
  store_id: string;
  orders: OrderView[];
}

export interface HqOrdersResponse {
  orders: HqOrderView[];
}

export interface SalesEventItem {
  id: number;
  kind: "promotion" | "holiday" | string;
  name: string;
  start_date: string;
  end_date: string;
}

export interface SalesEventsResponse {
  events: SalesEventItem[];
}

export type ExecutionMode = "fast_path" | "tool_agent" | "legacy_classifier" | "fallback";

export interface ToolCallTrace {
  step: number;
  order: number;
  tool: string;
  status: "PASS" | "BLOCK" | string;
  reason?: string | null;
  detail?: string | null;
  arguments: Record<string, unknown>;
  summary?: string | null;
  duration_ms: number;
  repaired?: boolean;
}

export interface ToolAgentTrace {
  planner: "mock" | "live" | string;
  steps: number;
  max_steps: number;
  max_tool_calls: number;
  stop_reason: string;
  handled: boolean;
}

export interface ChatTrace {
  mode?: ExecutionMode | string;
  elapsed_ms?: number;
  tool_agent?: ToolAgentTrace | null;
  tool_calls?: ToolCallTrace[];
}

export interface CreateDraftAction {
  type: "create_draft";
  label: string;
  reference_date?: string | null;
  option_id?: string | null;
  quantities?: Record<string, number> | null;
}

export interface PatchChangeItem {
  product_id: string;
  name: string;
  before: number;
  after: number;
  delta: number;
}

export interface PatchRiskItem {
  product_id: string;
  name: string;
  quantity: number;
  expected_quantity: number;
  risk_type: string;
  message: string;
}

export interface PatchRiskSummary {
  level: "LOW" | "MEDIUM" | "HIGH" | string;
  summary: string;
  items?: PatchRiskItem[];
}

export interface ApplyDraftPatchAction {
  type: "apply_draft_patch";
  label: string;
  draft_id: string;
  expected_version: number;
  quantities: Record<string, number>;
  changes: PatchChangeItem[];
  before_total_quantity: number;
  after_total_quantity: number;
  quantity_delta: number;
  before_total_amount: number;
  after_total_amount: number;
  amount_delta: number;
  risk_before: PatchRiskSummary;
  risk_after: PatchRiskSummary;
}

export interface NavigationChatAction {
  type: "open_order_options" | "open_order_draft";
  label: string;
  draft_order_id?: string;
  product_id?: string;
}

export type ChatAction = CreateDraftAction | ApplyDraftPatchAction | NavigationChatAction;

export interface ChatRequest {
  store_id: string;
  message: string;
  session_id?: string | null;
  context?: {
    current_page?: string | null;
    active_draft_id?: string | null;
  };
}

export interface ChatResponse {
  session_id: string;
  answer: string;
  intent: string;
  sub_intent?: string | null;
  source: string;
  execution_mode?: ExecutionMode | string;
  data?: Record<string, unknown> | null;
  actions?: ChatAction[];
  trace?: ChatTrace;
}
