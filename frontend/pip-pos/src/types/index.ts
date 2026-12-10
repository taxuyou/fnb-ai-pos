export const pages = {
  overview: "종합 현황",
  realtime: "AI 실시간 현황",
  inventory: "재고·품절 위험",
  orders: "발주 관리",
  promotions: "프로모션",
  validation: "AI 검증",
  performance: "AI 기반 성과 분석",
  benchmark: "벤치마킹",
  alerts: "알림",
} as const;
export type Page = keyof typeof pages;
export interface Store {
  id: string;
  name: string;
  region: string;
}
export interface Product {
  id: string;
  name: string;
  category: string;
  is_orderable: boolean;
  unit_price: number;
}
export interface Summary {
  biz_date: string;
  sales_amount: number;
  order_count: number;
  sales_change_vs_last_week_pct: number | null;
  order_count_change_vs_last_week_pct: number | null;
}
export interface PeriodEvent {
  name: string;
  start_date: string;
  end_date: string;
}
export interface Overview {
  start_date: string;
  end_date: string;
  series: { date: string; sales_amount: number }[];
  promotions: PeriodEvent[];
  top_products: { name: string; quantity: number }[];
}
export interface Stock {
  product_id: string;
  product_name: string;
  category: string;
  on_hand_qty: number;
  hours_of_cover: number | null;
  safety_stock_qty: number;
  at_risk: boolean;
}
export interface Inventory {
  items: Stock[];
  lead_time_hours: number;
}
export interface Alert {
  id: number;
  title: string;
  message: string;
  status: string;
  severity: string;
  created_at: string;
}
export interface Risk {
  level: string;
  summary: string;
  items: {
    product_id: string;
    product_name: string;
    message: string;
  }[];
}
export type Quantities = Record<string, number>;
export interface Line {
  product_id: string;
  product_name: string;
  quantity: number;
  unit_price: number;
}
export interface Option {
  option_id: string;
  label: string;
  reference_date: string;
  total_quantity: number;
  total_amount: number;
  notes: string[];
  items: Line[];
}
export interface Options {
  target_date: string;
  deadline: string;
  options: Option[];
}
export interface Draft {
  draft_order_id: string;
  store_id: string;
  option_label: string | null;
  version: number;
  status: string;
  total_quantity: number;
  total_amount: number;
  items: Line[];
  risk: Risk | null;
  created_at: string;
  workflow: {
    allowed_actions: string[];
    duplicate_guard: { active: boolean; remaining_seconds: number };
  };
}
export interface Confirm {
  result: string;
  message: string;
  order: Draft;
  original_order_id: string | null;
}
export interface Period {
  label: string;
  start: string;
  end: string;
}
export interface Reports {
  "inventory-cover": {
    as_of: string | null;
    risk_count: number;
    lead_time_hours: number;
    items: {
      product_id: string;
      name: string;
      risk: string;
      daily_avg_sold: number;
      hours_of_cover: number | null;
    }[];
  };
  "sales-comparison": {
    status: string;
    period: Period | null;
    previous_period: Period | null;
    current: {
      sales_amount: number;
      order_count: number;
      avg_ticket: number | null;
    } | null;
    change_pct: number | null;
  };
  "sales-trend": { days: { biz_date: string; sales_amount: number }[] };
  channels: {
    channels: {
      label: string;
      order_count: number;
      sales_amount: number;
      sales_share_pct: number | null;
    }[];
  };
  "product-ranking": {
    items: {
      rank: number;
      name: string;
      sold_qty: number;
      sales_amount: number;
    }[];
  };
  waste: {
    status: string;
    waste_qty: number;
    waste_rate_pct: number | null;
    items: { name: string; waste_qty: number }[];
  };
  "holiday-comparison": {
    status: string;
    holiday_name: string | null;
    holiday: Period | null;
    baseline: Period | null;
    holiday_daily_avg_qty: number | null;
    baseline_daily_avg_qty: number | null;
    change_pct: number | null;
  };
}
export const modes = {
  fast_path: "빠른 경로",
  tool_agent: "도구 에이전트",
  legacy_classifier: "LLM 분류",
  fallback: "폴백",
} as const;
export interface ToolCall {
  order: number;
  step: number;
  tool: string;
  status: "PASS" | "BLOCK";
  arguments: Record<string, unknown>;
  summary?: string;
  reason?: string;
  detail?: string;
  duration_ms: number;
}
export interface CreatePlan {
  type: "create_draft";
  label: string;
  reference_date?: string;
  option_id?: string;
  quantities?: Quantities;
}
export interface PatchPlan {
  type: "apply_draft_patch";
  label: string;
  draft_id: string;
  expected_version: number;
  quantities: Quantities;
  changes: {
    product_id: string;
    name: string;
    before: number;
    after: number;
    delta: number;
  }[];
  before_total_quantity: number;
  after_total_quantity: number;
  quantity_delta: number;
  before_total_amount: number;
  after_total_amount: number;
  amount_delta: number;
  risk_before: Pick<Risk, "level" | "summary">;
  risk_after: Pick<Risk, "level" | "summary"> & {
    items: { name: string; risk_type: string; message: string }[];
  };
}
export type Action =
  | CreatePlan
  | PatchPlan
  | {
      type: "open_order_options" | "open_order_draft";
      label: string;
      draft_order_id?: string;
    };
export interface Reply {
  answer: string;
  session_id: string;
  execution_mode: keyof typeof modes;
  actions: Action[];
  trace: {
    tool_calls?: ToolCall[];
    tool_agent?: {
      planner: string;
      steps: number;
      max_steps: number;
      max_tool_calls: number;
      stop_reason: string;
    };
    llm?: { guard?: { verdict?: string } };
  };
}
export interface LogEntry {
  store: string;
  question: string;
  mode: keyof typeof modes;
  pass: number;
  block: number;
  guard?: string;
}
export interface Pipeline {
  stages: string[];
  tool_stage_after: string;
  rules_version: string;
  llm_guard: { allowed_intents: string[]; param_keys: string[] };
  tools: {
    name: string;
    kind: string;
    roles: string[];
    read_only: boolean;
    description: string;
  }[];
  tool_agent: { planner: string; max_steps: number; max_tool_calls: number };
}
