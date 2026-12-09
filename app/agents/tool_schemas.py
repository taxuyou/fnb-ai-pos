"""Input and output schemas of the read/propose tools.

Every model forbids unknown fields. An input that does not validate never
reaches a handler, and an output is what the answer, the trace and the number
check are written from, so a tool returns every figure it wants quoted.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RelativePeriod = Literal["today", "yesterday", "this_week", "last_week", "this_month", "last_month"]
Channel = Literal["in_store", "takeout", "delivery"]
SalesMetric = Literal["sales_amount", "order_count", "avg_ticket"]
RankOrder = Literal["top", "bottom"]
BaseOption = Literal["last_week", "two_weeks", "four_weeks"]
RiskType = Literal["SHORTAGE", "WASTE"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]

ProductId = Annotated[str, Field(min_length=1, max_length=16)]
ProductName = Annotated[str, Field(min_length=1, max_length=40)]


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── shared pieces ────────────────────────────────────────────────────────


class PeriodInfo(ToolModel):
    start: date
    end: date
    days: int
    # "2026-12-01 ~ 2026-12-07", or one date when the range is a single day.
    label: str


class ProductRef(ToolModel):
    product_id: str
    name: str
    category: str
    is_orderable: bool


# ── resolve_products ─────────────────────────────────────────────────────


class ResolveProductsInput(ToolModel):
    names: list[ProductName] = Field(min_length=1, max_length=20)


class ResolvedProduct(ProductRef):
    # What the caller wrote, e.g. "크루아상" for the product "버터 크루아상".
    query: str


class AmbiguousProduct(ToolModel):
    query: str
    candidates: list[ProductRef]


class ResolveProductsOutput(ToolModel):
    matched: list[ResolvedProduct]
    ambiguous: list[AmbiguousProduct]
    unmatched: list[str]


# ── sales ────────────────────────────────────────────────────────────────


class MetricTotals(ToolModel):
    sales_amount: int
    order_count: int
    avg_ticket: float | None


class SalesComparisonInput(ToolModel):
    relative_period: RelativePeriod | None = None
    metric: SalesMetric = "sales_amount"
    channel: Channel | None = None


class SalesComparisonOutput(ToolModel):
    status: Literal["ok", "no_data"]
    metric: SalesMetric
    channel: Channel | None = None
    channel_label: str | None = None
    period: PeriodInfo | None = None
    previous_period: PeriodInfo | None = None
    current: MetricTotals | None = None
    previous: MetricTotals | None = None
    # Change of the requested metric against the previous period.
    change_pct: float | None = None
    # Days of the period that actually have data, out of the days it spans.
    data_days: int = 0
    expected_days: int = 0


class ChannelBreakdownInput(ToolModel):
    relative_period: RelativePeriod | None = None


class ChannelRow(ToolModel):
    channel: Channel
    label: str
    order_count: int
    sales_amount: int
    order_share_pct: float | None
    sales_share_pct: float | None
    order_change_pct: float | None
    sales_change_pct: float | None


class ChannelBreakdownOutput(ToolModel):
    status: Literal["ok", "no_data"]
    period: PeriodInfo | None = None
    previous_period: PeriodInfo | None = None
    channels: list[ChannelRow] = Field(default_factory=list)
    total_order_count: int = 0
    total_sales_amount: int = 0


class SalesTrendInput(ToolModel):
    relative_period: RelativePeriod | None = None


class TrendDay(ToolModel):
    biz_date: date
    sales_amount: int
    order_count: int


class SalesTrendOutput(ToolModel):
    status: Literal["ok", "no_data"]
    period: PeriodInfo | None = None
    days: list[TrendDay] = Field(default_factory=list)
    data_days: int = 0
    expected_days: int = 0
    # The days with data split in two: the earlier half against the later half.
    first_half_days: int = 0
    second_half_days: int = 0
    first_half_avg: float | None = None
    second_half_avg: float | None = None
    change_pct: float | None = None
    direction: Literal["up", "down", "flat", "insufficient"] = "insufficient"


class ProductRankingInput(ToolModel):
    relative_period: RelativePeriod | None = None
    order: RankOrder = "top"
    category: Annotated[str, Field(min_length=1, max_length=20)] | None = None
    limit: int = Field(default=5, ge=1, le=10)


class RankRow(ProductRef):
    rank: int
    sold_qty: int
    sales_amount: int


class ProductRankingOutput(ToolModel):
    status: Literal["ok", "no_data", "unknown_category"]
    period: PeriodInfo | None = None
    order: RankOrder
    category: str | None = None
    available_categories: list[str] = Field(default_factory=list)
    items: list[RankRow] = Field(default_factory=list)


class WasteSummaryInput(ToolModel):
    relative_period: RelativePeriod | None = None
    limit: int = Field(default=5, ge=1, le=10)


class WasteRow(ToolModel):
    product_id: str
    name: str
    category: str
    waste_qty: int
    sold_qty: int
    # waste / (sold + waste) * 100
    waste_rate_pct: float | None


class WasteSummaryOutput(ToolModel):
    status: Literal["ok", "no_data"]
    period: PeriodInfo | None = None
    previous_period: PeriodInfo | None = None
    waste_qty: int = 0
    previous_waste_qty: int = 0
    change_pct: float | None = None
    sold_qty: int = 0
    waste_rate_pct: float | None = None
    previous_waste_rate_pct: float | None = None
    # Products by wasted units, most first.
    items: list[WasteRow] = Field(default_factory=list)


# ── inventory ────────────────────────────────────────────────────────────


class InventoryCoverInput(ToolModel):
    product_ids: list[ProductId] | None = Field(default=None, max_length=20)
    product_names: list[ProductName] | None = Field(default=None, max_length=20)
    only_risk: bool = False


class CoverRow(ProductRef):
    on_hand_qty: int
    daily_avg_sold: float
    hourly_pace: float
    # None when the product has no sales history: its cover cannot be estimated.
    hours_of_cover: float | None
    risk: Literal["HIGH", "MEDIUM", "NONE", "NO_DATA"]
    # Units that restore the standard cover; 0 when the product is not at risk.
    recommended_qty: int


class InventoryCoverOutput(ToolModel):
    # no_data: nothing to assess (no sales history or no stock rows).
    # risk / no_risk: assessed, with or without a product below the lead time.
    status: Literal["risk", "no_risk", "no_data"]
    as_of: date | None = None
    lead_time_hours: float
    items: list[CoverRow] = Field(default_factory=list)
    risk_count: int = 0
    # Requested names or ids that are not stocked products of this store.
    unmatched: list[str] = Field(default_factory=list)
    excluded_categories: list[str] = Field(default_factory=list)


# ── purchase orders ──────────────────────────────────────────────────────


class OrderOptionsInput(ToolModel):
    # One past day to build a single option from; omit for the 1/2/4-week options.
    reference_date: date | None = None
    # The day being ordered for; omit for the store's next ordering day.
    target_date: date | None = None


class OptionItemOut(ToolModel):
    product_id: str
    name: str
    quantity: int
    unit_price: int


class OrderOptionOut(ToolModel):
    option_id: str
    label: str
    reference_date: date
    total_quantity: int
    total_amount: int
    deviation_from_avg_pct: float | None
    flags: list[str]
    notes: list[str]
    # Promotion that ran on the reference date, and products that sold out that day.
    promotion: str | None
    stockout_products: list[str]
    items: list[OptionItemOut]


class OrderOptionsOutput(ToolModel):
    status: Literal["ok", "no_data"]
    target_date: date
    target_weekday: str
    deadline: str
    four_week_avg_quantity: float
    options: list[OrderOptionOut] = Field(default_factory=list)


class HolidayComparisonInput(ToolModel):
    period_name: Annotated[str, Field(min_length=1, max_length=20)]


class HolidayDay(ToolModel):
    biz_date: date
    quantity: int


class HolidayComparisonOutput(ToolModel):
    status: Literal["ok", "not_found", "no_data"]
    period_name: str
    holiday_name: str | None = None
    holiday: PeriodInfo | None = None
    baseline: PeriodInfo | None = None
    holiday_daily_avg_qty: float | None = None
    baseline_daily_avg_qty: float | None = None
    change_pct: float | None = None
    daily: list[HolidayDay] = Field(default_factory=list)


class ActiveDraftInput(ToolModel):
    draft_id: Annotated[str, Field(min_length=1, max_length=36)]


class DraftItemOut(ToolModel):
    product_id: str
    name: str
    quantity: int
    baseline_quantity: int
    unit_price: int
    # quantity / baseline * 100; None when the baseline is 0.
    ratio_pct: float | None
    risk_type: RiskType | None
    risk_message: str | None


class DraftRisk(ToolModel):
    level: RiskLevel
    summary: str
    risky_count: int


class ActiveDraftOutput(ToolModel):
    # not_found also covers a draft that belongs to another store.
    status: Literal["ok", "not_found"]
    draft_id: str
    order_status: str | None = None
    # False once the order is confirmed.
    editable: bool = False
    version: int | None = None
    risk_checked_version: int | None = None
    baseline_source: str | None = None
    option_label: str | None = None
    total_quantity: int = 0
    total_amount: int = 0
    items: list[DraftItemOut] = Field(default_factory=list)
    # Assessed from the current quantities, whatever the stored status says.
    risk: DraftRisk | None = None


class ProposeOrderDraftInput(ToolModel):
    # The base plan: one past day, or one of the standard options. Neither means last week.
    reference_date: date | None = None
    base_option: BaseOption | None = None
    target_date: date | None = None
    # Keep only these products (an empty list keeps nothing) and drop those.
    include_product_ids: list[ProductId] | None = Field(default=None, max_length=20)
    exclude_product_ids: list[ProductId] | None = Field(default=None, max_length=20)
    # Why these products were selected, echoed back with the proposal.
    reason: Annotated[str, Field(max_length=120)] | None = None

    @model_validator(mode="after")
    def _one_base(self) -> ProposeOrderDraftInput:
        if self.reference_date is not None and self.base_option is not None:
            raise ValueError("reference_date and base_option are mutually exclusive")
        return self


class ProposalItem(OptionItemOut):
    amount: int


class ExcludedItem(ToolModel):
    product_id: str
    name: str
    # What the base plan had for it.
    quantity: int


class ProposeOrderDraftOutput(ToolModel):
    # empty: the selection left nothing to order, so there is no action.
    status: Literal["ok", "empty", "no_data"]
    basis_label: str | None = None
    reference_date: date | None = None
    target_date: date | None = None
    promotion: str | None = None
    stockout_products: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    items: list[ProposalItem] = Field(default_factory=list)
    total_quantity: int = 0
    total_amount: int = 0
    base_total_quantity: int = 0
    base_total_amount: int = 0
    excluded: list[ExcludedItem] = Field(default_factory=list)
    # Product ids asked for (to keep or to drop) that the base plan does not contain.
    not_in_base: list[str] = Field(default_factory=list)
    reason: str | None = None
    empty_reason: str | None = None
    # A ``create_draft`` payload for the UI. Nothing is written by producing it.
    action: dict[str, Any] | None = None


class PatchOperation(ToolModel):
    # set: quantity becomes the target. delta: quantity is a signed change.
    # exclude: the product goes to 0. clamp_safe: move into the 80%-130% band of
    # the baseline; without a product_id it applies to every item outside the band.
    op: Literal["set", "delta", "exclude", "clamp_safe"]
    product_id: ProductId | None = None
    quantity: int | None = Field(default=None, ge=-10_000, le=10_000)

    @model_validator(mode="after")
    def _shape(self) -> PatchOperation:
        if self.op != "clamp_safe" and self.product_id is None:
            raise ValueError(f"{self.op} needs a product_id")
        if self.op == "set" and (self.quantity is None or self.quantity < 0):
            raise ValueError("set needs a quantity of 0 or more")
        if self.op == "delta" and not self.quantity:
            raise ValueError("delta needs a non-zero quantity")
        if self.op in {"exclude", "clamp_safe"} and self.quantity is not None:
            raise ValueError(f"{self.op} takes no quantity")
        return self


class ProposeDraftPatchInput(ToolModel):
    draft_id: Annotated[str, Field(min_length=1, max_length=36)]
    # The draft version the caller read. A patch is only proposed against that version.
    expected_version: int = Field(ge=1)
    operations: list[PatchOperation] = Field(min_length=1, max_length=20)


class PatchChange(ToolModel):
    product_id: str
    name: str
    before: int
    after: int
    delta: int
    baseline_quantity: int
    unit_price: int
    amount_delta: int
    risk_before: RiskType | None
    risk_after: RiskType | None


class PatchRiskItem(ToolModel):
    product_id: str
    name: str
    quantity: int
    expected_quantity: int
    risk_type: RiskType
    message: str


class PatchRisk(ToolModel):
    level: RiskLevel
    summary: str
    items: list[PatchRiskItem] = Field(default_factory=list)


class ProposeDraftPatchOutput(ToolModel):
    status: Literal["ok", "no_change", "draft_not_found", "not_editable", "version_conflict"]
    # A Korean sentence for every status other than ok.
    message: str | None = None
    draft_id: str
    expected_version: int
    current_version: int | None = None
    order_status: str | None = None
    baseline_source: str | None = None
    # Only the items whose quantity changes.
    changes: list[PatchChange] = Field(default_factory=list)
    unchanged_count: int = 0
    before_total_quantity: int = 0
    after_total_quantity: int = 0
    quantity_delta: int = 0
    before_total_amount: int = 0
    after_total_amount: int = 0
    amount_delta: int = 0
    # Both assessed against the stored baseline quantities, never the edited ones.
    risk_before: PatchRisk | None = None
    risk_after: PatchRisk | None = None
    # Operations that were skipped or limited, one Korean sentence each.
    notes: list[str] = Field(default_factory=list)
    # An ``apply_draft_patch`` payload for the UI. Nothing is written by producing it.
    action: dict[str, Any] | None = None


# ── head office (hq_admin only) ──────────────────────────────────────────


class HqSummaryInput(ToolModel):
    pass


class HqSummaryOutput(ToolModel):
    store_count: int
    sales_amount: int
    customer_order_count: int
    orders_in_progress: int
    orders_confirmed: int
    open_alerts: int
    stores_with_alerts: int
    top_store: str | None


class HqStoreRankingInput(ToolModel):
    metric: Literal["sales_amount", "order_count", "sales_change_pct", "open_alerts"] = (
        "sales_amount"
    )
    order: RankOrder = "top"
    limit: int = Field(default=5, ge=1, le=20)


class HqStoreRow(ToolModel):
    rank: int
    store_id: str
    store_name: str
    region: str
    biz_date: date | None
    sales_amount: int
    order_count: int
    sales_change_vs_last_week_pct: float | None
    orders_in_progress: int
    orders_confirmed: int
    open_alerts: int


class HqStoreRankingOutput(ToolModel):
    metric: str
    order: RankOrder
    rows: list[HqStoreRow] = Field(default_factory=list)
