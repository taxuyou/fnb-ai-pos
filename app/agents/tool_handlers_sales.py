"""Store sales comparisons, rankings and waste for the read-only tools."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.agents import tool_schemas as schemas
from app.agents.base import pct_change
from app.agents.periods import DateRange, resolve_period
from app.agents.sales_agent import CHANNEL_LABELS
from app.repositories import catalog, sales

if TYPE_CHECKING:
    from app.agents.tools import ToolContext


def period_info(span: DateRange) -> schemas.PeriodInfo:
    return schemas.PeriodInfo(start=span.start, end=span.end, days=span.days, label=span.format())


def _periods(
    context: ToolContext, relative_period: str | None
) -> tuple[schemas.PeriodInfo, schemas.PeriodInfo] | None:
    if context.latest_biz_date is None:
        return None
    resolved = resolve_period(context.latest_biz_date, relative_period)
    return period_info(resolved.current), period_info(resolved.previous)


def _metric_totals(count: int, amount: int) -> schemas.MetricTotals:
    return schemas.MetricTotals(
        order_count=count, sales_amount=amount, avg_ticket=amount / count if count else None
    )


def _share(part: int, total: int) -> float | None:
    return round(part / total * 100, 1) if total else None


async def get_sales_comparison(
    context: ToolContext, payload: schemas.SalesComparisonInput
) -> schemas.SalesComparisonOutput:
    result = schemas.SalesComparisonOutput(
        status="no_data",
        metric=payload.metric,
        channel=payload.channel,
        channel_label=CHANNEL_LABELS.get(payload.channel),
    )
    periods = _periods(context, payload.relative_period)
    if periods is None:
        return result
    current, previous = periods
    result.period, result.previous_period = current, previous
    result.expected_days = current.days
    series = await sales.daily_series(
        context.session, context.store_id, current.start, current.end, payload.channel
    )
    if not series:
        return result
    result.data_days = len(series)
    result.current = _metric_totals(
        sum(row.order_count for _, row in series), sum(row.sales_amount for _, row in series)
    )
    before = await sales.channel_totals(
        context.session, context.store_id, previous.start, previous.end, payload.channel
    )
    result.previous = _metric_totals(before.order_count, before.sales_amount)
    value = getattr(result.current, payload.metric)
    prior = getattr(result.previous, payload.metric)
    if value is not None and prior is not None:
        result.change_pct = pct_change(value, prior)
    result.status = "ok"
    return result


async def get_channel_breakdown(
    context: ToolContext, payload: schemas.ChannelBreakdownInput
) -> schemas.ChannelBreakdownOutput:
    result = schemas.ChannelBreakdownOutput(status="no_data")
    periods = _periods(context, payload.relative_period)
    if periods is None:
        return result
    current, previous = periods
    result.period, result.previous_period = current, previous
    rows = await sales.channel_breakdown(
        context.session, context.store_id, current.start, current.end
    )
    if not rows:
        return result
    before = await sales.channel_breakdown(
        context.session, context.store_id, previous.start, previous.end
    )
    result.total_sales_amount = sum(row.sales_amount for row in rows.values())
    result.total_order_count = sum(row.order_count for row in rows.values())
    zero = sales.Totals(0, 0)
    for channel, label in CHANNEL_LABELS.items():
        row, prev = rows.get(channel, zero), before.get(channel, zero)
        result.channels.append(
            schemas.ChannelRow(
                channel=channel,
                label=label,
                order_count=row.order_count,
                sales_amount=row.sales_amount,
                order_share_pct=_share(row.order_count, result.total_order_count),
                sales_share_pct=_share(row.sales_amount, result.total_sales_amount),
                order_change_pct=pct_change(row.order_count, prev.order_count),
                sales_change_pct=pct_change(row.sales_amount, prev.sales_amount),
            )
        )
    result.status = "ok"
    return result


async def get_sales_trend(
    context: ToolContext, payload: schemas.SalesTrendInput
) -> schemas.SalesTrendOutput:
    result = schemas.SalesTrendOutput(status="no_data")
    periods = _periods(context, payload.relative_period)
    if periods is None:
        return result
    current = periods[0]
    result.period = current
    result.expected_days = current.days
    series = await sales.daily_series(context.session, context.store_id, current.start, current.end)
    if not series:
        return result
    result.status = "ok"
    result.days = [
        schemas.TrendDay(biz_date=day, sales_amount=row.sales_amount, order_count=row.order_count)
        for day, row in series
    ]
    result.data_days = len(series)
    half = len(series) // 2
    result.first_half_days = half
    result.second_half_days = len(series) - half
    result.second_half_avg = (
        sum(row.sales_amount for _, row in series[half:]) / result.second_half_days
    )
    if half:
        result.first_half_avg = sum(row.sales_amount for _, row in series[:half]) / half
        change = pct_change(result.second_half_avg, result.first_half_avg)
        result.change_pct = change
        if change is not None:
            result.direction = "flat" if abs(change) < 1 else ("up" if change > 0 else "down")
    return result


_CATEGORY_ALIASES = {"빵": "베이커리", "음료수": "음료", "식사": "푸드"}


async def get_product_ranking(
    context: ToolContext, payload: schemas.ProductRankingInput
) -> schemas.ProductRankingOutput:
    result = schemas.ProductRankingOutput(status="no_data", order=payload.order)
    periods = _periods(context, payload.relative_period)
    if periods is None:
        return result
    products = await catalog.list_products(context.session)
    categories = sorted({product.category for product in products})
    category = _CATEGORY_ALIASES.get(payload.category, payload.category)
    if category is not None and category not in categories:
        result.status = "unknown_category"
        result.available_categories = categories
        return result
    result.category = category
    current = periods[0]
    result.period = current
    totals = await sales.product_totals(
        context.session, context.store_id, current.start, current.end
    )
    if not totals:
        return result
    ranked = []
    for product in products:
        if category is None and product.category == "소모품":
            continue
        if category and product.category != category:
            continue
        row = totals.get(product.id)
        ranked.append((product, row.sold_qty if row else 0, row.sales_amount if row else 0))
    sign = -1 if payload.order == "top" else 1
    ranked.sort(key=lambda row: (sign * row[1], row[0].id))
    result.items = [
        schemas.RankRow(
            product_id=product.id,
            name=product.name,
            category=product.category,
            is_orderable=product.is_orderable,
            rank=rank,
            sold_qty=qty,
            sales_amount=amount,
        )
        for rank, (product, qty, amount) in enumerate(ranked[: payload.limit], 1)
    ]
    result.status = "ok"
    return result


async def get_waste_summary(
    context: ToolContext, payload: schemas.WasteSummaryInput
) -> schemas.WasteSummaryOutput:
    result = schemas.WasteSummaryOutput(status="no_data")
    periods = _periods(context, payload.relative_period)
    if periods is None:
        return result
    current, previous = periods
    result.period, result.previous_period = current, previous
    totals = await sales.product_totals(
        context.session, context.store_id, current.start, current.end
    )
    if not totals:
        return result
    before = await sales.product_totals(
        context.session, context.store_id, previous.start, previous.end
    )
    result.waste_qty = sum(row.waste_qty for row in totals.values())
    result.sold_qty = sum(row.sold_qty for row in totals.values())
    result.waste_rate_pct = _share(result.waste_qty, result.waste_qty + result.sold_qty)
    result.previous_waste_qty = sum(row.waste_qty for row in before.values())
    result.previous_waste_rate_pct = _share(
        result.previous_waste_qty, sum(row.sold_qty + row.waste_qty for row in before.values())
    )
    result.change_pct = pct_change(result.waste_qty, result.previous_waste_qty)
    waste_rows = sorted(
        (row for row in totals.values() if row.waste_qty > 0),
        key=lambda row: (-row.waste_qty, row.product_id),
    )
    result.items = [
        schemas.WasteRow(
            product_id=row.product_id,
            name=row.name,
            category=row.category,
            waste_qty=row.waste_qty,
            sold_qty=row.sold_qty,
            waste_rate_pct=_share(row.waste_qty, row.waste_qty + row.sold_qty),
        )
        for row in waste_rows[: payload.limit]
    ]
    result.status = "ok"
    return result
