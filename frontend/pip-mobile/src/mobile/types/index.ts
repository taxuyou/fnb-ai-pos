export type ScreenKey =
  | "store"
  | "orders"
  | "home"
  | "chat"
  | "analysis"
  | "more"
  | "notifications"
  | "todos";

export interface StoreSummary {
  id: string;
  name: string;
  region: string;
}

export interface Product {
  id: string;
  name: string;
  category: string;
  unit_price: number;
  is_orderable: boolean;
}

export interface InventoryItem {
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

export interface InventoryResponse {
  store_id: string;
  lead_time_hours: number;
  items: InventoryItem[];
}

export type AlertStatus = "OPEN" | "ACKNOWLEDGED";

export interface AlertItem {
  id: number;
  store_id: string;
  alert_type: string;
  severity: string;
  product_id: string | null;
  title: string;
  message: string;
  status: AlertStatus;
  created_at: string | null;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
}

export interface SalesSummary {
  store_id: string;
  biz_date: string;
  sales_amount: number;
  order_count: number;
  sales_change_vs_last_week_pct: number | null;
  order_count_change_vs_last_week_pct: number | null;
}

export interface SalesOverviewDay {
  date: string;
  sales_amount: number;
  order_count: number;
}

export interface SalesOverviewChannel {
  channel: string;
  label: string;
  order_count: number;
  sales_amount: number;
  share_pct: number;
}

export interface SalesOverviewTopProduct {
  name: string;
  quantity: number;
  sales_amount: number;
}

export interface SalesOverviewPromotion {
  name: string;
  start_date: string;
  end_date: string;
}

export interface SalesOverview {
  store_id: string;
  start_date: string;
  end_date: string;
  sales_amount: number;
  order_count: number;
  series: SalesOverviewDay[];
  channels: SalesOverviewChannel[];
  top_products: SalesOverviewTopProduct[];
  promotions: SalesOverviewPromotion[];
}

export interface SalesEventItem {
  id: number;
  kind: "promotion" | "holiday";
  name: string;
  start_date: string;
  end_date: string;
}

export interface OrderOptionItem {
  product_id: string;
  product_name: string;
  quantity: number;
  unit_price: number;
}

export interface OrderOption {
  option_id: string;
  label: string;
  reference_date: string;
  total_quantity: number;
  total_amount: number;
  deviation_from_avg_pct: number | null;
  flags: string[];
  notes: string[];
  items: OrderOptionItem[];
}

export interface OrderOptionsResponse {
  store_id: string;
  target_date: string;
  deadline: string;
  four_week_avg_quantity: number;
  options: OrderOption[];
}

export type OrderStatus = "DRAFT" | "RISK_CHECKED" | "CONFIRMED";
export type RiskLevel = "LOW" | "MEDIUM" | "HIGH";
export type RiskType = "SHORTAGE" | "WASTE";

export interface OrderLineItem {
  product_id: string;
  product_name: string;
  quantity: number;
  baseline_quantity: number;
  unit_price: number;
}

export interface OrderRiskItem {
  product_id: string;
  product_name: string;
  quantity: number;
  expected_quantity: number;
  risk_type: RiskType;
  message: string;
}

export interface OrderRisk {
  level: RiskLevel;
  summary: string;
  items: OrderRiskItem[];
}

export interface DuplicateGuardState {
  ttl_seconds: number;
  fingerprint: string;
  active: boolean;
  remaining_seconds: number;
}

export interface OrderWorkflow {
  status: OrderStatus;
  allowed_actions: string[];
  duplicate_guard: DuplicateGuardState;
}

export interface OrderDetail {
  draft_order_id: string;
  store_id: string;
  option_id: string | null;
  option_label: string | null;
  baseline_source: string;
  version: number;
  status: OrderStatus;
  total_quantity: number;
  total_amount: number;
  items: OrderLineItem[];
  risk: OrderRisk | null;
  created_by: string | null;
  created_at: string | null;
  risk_checked_at: string | null;
  confirmed_by: string | null;
  confirmed_at: string | null;
  workflow: OrderWorkflow;
}

export interface ConfirmOrderResponse {
  result: "CONFIRMED" | "DUPLICATE";
  message: string;
  original_order_id: string | null;
  retry_after_seconds: number;
  order: OrderDetail;
}

// ── Chat (Phase B) ───────────────────────────────────────────────────────

export type ExecutionMode =
  | "fast_path"
  | "tool_agent"
  | "legacy_classifier"
  | "fallback";

export interface ToolCallTrace {
  step: number;
  order: number;
  tool: string;
  status: "PASS" | "BLOCK";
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
  mode?: ExecutionMode;
  tool_calls?: ToolCallTrace[];
  tool_agent?: ToolAgentTrace | null;
}

export interface CreateDraftAction {
  type: "create_draft";
  label: string;
  option_id?: string | null;
  reference_date?: string | null;
  quantities?: Record<string, number> | null;
}

export interface PatchChange {
  product_id: string;
  name: string;
  before: number;
  after: number;
  delta: number;
  baseline_quantity?: number;
  unit_price?: number;
  amount_delta?: number;
}

export interface PatchRiskItem {
  product_id: string;
  name: string;
  quantity: number;
  expected_quantity: number;
  risk_type: RiskType;
  message: string;
}

export interface PatchRisk {
  level: RiskLevel;
  summary: string;
  items?: PatchRiskItem[];
}

export interface ApplyDraftPatchAction {
  type: "apply_draft_patch";
  label: string;
  draft_id: string;
  expected_version: number;
  quantities: Record<string, number>;
  changes: PatchChange[];
  before_total_quantity: number;
  after_total_quantity: number;
  quantity_delta: number;
  before_total_amount: number;
  after_total_amount: number;
  amount_delta: number;
  risk_before: PatchRisk;
  risk_after: PatchRisk;
}

export interface OpenOrderOptionsAction {
  type: "open_order_options";
  label: string;
}

export interface OpenOrderDraftAction {
  type: "open_order_draft";
  label: string;
  draft_order_id?: string | null;
  product_id?: string | null;
}

export type ChatAction =
  | CreateDraftAction
  | ApplyDraftPatchAction
  | OpenOrderOptionsAction
  | OpenOrderDraftAction;

export interface ChatResponse {
  session_id: string;
  answer: string;
  intent: string;
  sub_intent?: string | null;
  source: string;
  execution_mode?: ExecutionMode;
  data?: Record<string, unknown> | null;
  actions?: ChatAction[];
  trace?: ChatTrace;
}

export interface ChatActionCardState {
  status: "ready" | "pending" | "created" | "applied" | "conflict";
  appliedVersion?: number;
  conflictText?: string;
}

export interface ChatMessageEntry {
  id: string;
  role: "user" | "assistant";
  text: string;
  time: string;
  executionMode?: ExecutionMode;
  actions?: ChatAction[];
  trace?: ChatTrace;
  errorStatus?: number;
  errorCode?: string;
}

// ── Reports (Analysis) ───────────────────────────────────────────────────

export type RelativePeriod =
  | "today"
  | "yesterday"
  | "this_week"
  | "last_week"
  | "this_month"
  | "last_month";

export interface PeriodInfo {
  start: string;
  end: string;
  days: number;
  label: string;
}

export interface TrendDay {
  biz_date: string;
  sales_amount: number;
  order_count: number;
}

export interface SalesTrendOutput {
  status: "ok" | "no_data";
  period: PeriodInfo | null;
  days: TrendDay[];
  data_days: number;
  expected_days: number;
  first_half_days: number;
  second_half_days: number;
  first_half_avg: number | null;
  second_half_avg: number | null;
  change_pct: number | null;
  direction: "up" | "down" | "flat" | "insufficient";
}

export interface RankRow {
  rank: number;
  product_id: string;
  name: string;
  category: string;
  is_orderable: boolean;
  sold_qty: number;
  sales_amount: number;
}

export interface ProductRankingOutput {
  status: "ok" | "no_data" | "unknown_category";
  period: PeriodInfo | null;
  order: "top" | "bottom";
  category: string | null;
  available_categories: string[];
  items: RankRow[];
}

export interface ChannelRow {
  channel: "in_store" | "takeout" | "delivery";
  label: string;
  order_count: number;
  sales_amount: number;
  order_share_pct: number | null;
  sales_share_pct: number | null;
  order_change_pct: number | null;
  sales_change_pct: number | null;
}

export interface ChannelBreakdownOutput {
  status: "ok" | "no_data";
  period: PeriodInfo | null;
  previous_period: PeriodInfo | null;
  channels: ChannelRow[];
  total_order_count: number;
  total_sales_amount: number;
}

export interface WasteRow {
  product_id: string;
  name: string;
  category: string;
  waste_qty: number;
  sold_qty: number;
  waste_rate_pct: number | null;
}

export interface WasteSummaryOutput {
  status: "ok" | "no_data";
  period: PeriodInfo | null;
  previous_period: PeriodInfo | null;
  waste_qty: number;
  previous_waste_qty: number;
  change_pct: number | null;
  sold_qty: number;
  waste_rate_pct: number | null;
  previous_waste_rate_pct: number | null;
  items: WasteRow[];
}

export interface ReportEnvelope<T> {
  report: string;
  tool: string;
  store_id?: string;
  data: T;
}
