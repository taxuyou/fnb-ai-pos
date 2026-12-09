"""Order baselines, holiday comparisons and new-draft proposals."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

from app.agents import tool_schemas as schemas
from app.agents.base import pct_change
from app.agents.order_agent import (
    BASE_OPTION_IDS,
    FLAG_NOTES,
    ORDER_DEADLINE,
    OrderAgent,
    OrderOption,
    OrderOptions,
)
from app.agents.periods import DateRange
from app.agents.tool_handlers_sales import period_info
from app.repositories import sales

if TYPE_CHECKING:
    from app.agents.tools import ToolContext


async def _options(context: ToolContext, target: date, reference: date | None) -> OrderOptions:
    agent = OrderAgent()
    if context.latest_biz_date is None:
        return OrderOptions(context.store_id, target, ORDER_DEADLINE, 0.0, [])
    if reference is None:
        return await agent.build_options(context.session, context.store_id, target)

    dates = [target - timedelta(weeks=week) for week in range(1, 5)]
    totals = await sales.orderable_qty_by_date(context.session, context.store_id, dates)
    average = round(sum(totals.values()) / len(totals), 1) if totals else 0.0
    option = await agent.option_for_date(
        context.session, context.store_id, reference, average=average
    )
    return OrderOptions(
        context.store_id, target, ORDER_DEADLINE, average, [option] if option else []
    )


async def _option_view(context: ToolContext, option: OrderOption) -> schemas.OrderOptionOut:
    return schemas.OrderOptionOut(
        option_id=option.option_id,
        label=option.label,
        reference_date=option.reference_date,
        total_quantity=option.total_quantity,
        total_amount=option.total_amount,
        deviation_from_avg_pct=option.deviation_from_avg_pct,
        promotion=await sales.promotion_on(context.session, option.reference_date),
        stockout_products=await sales.stockout_names_on(
            context.session, context.store_id, option.reference_date
        ),
        flags=option.flags,
        notes=[FLAG_NOTES[flag] for flag in option.flags],
        items=[
            schemas.OptionItemOut(
                product_id=item.product_id,
                name=item.product_name,
                quantity=item.quantity,
                unit_price=item.unit_price,
            )
            for item in option.items
        ],
    )


async def get_order_options(
    context: ToolContext, payload: schemas.OrderOptionsInput
) -> schemas.OrderOptionsOutput:
    target = payload.target_date or context.today
    options = await _options(context, target, payload.reference_date)
    return schemas.OrderOptionsOutput(
        status="ok" if options.options else "no_data",
        target_date=target,
        target_weekday="월화수목금토일"[target.weekday()] + "요일",
        deadline=options.deadline,
        four_week_avg_quantity=options.four_week_avg_quantity,
        options=[await _option_view(context, option) for option in options.options],
    )


async def compare_holiday_sales(
    context: ToolContext, payload: schemas.HolidayComparisonInput
) -> schemas.HolidayComparisonOutput:
    result = schemas.HolidayComparisonOutput(status="no_data", period_name=payload.period_name)
    if context.latest_biz_date is None:
        return result
    name = payload.period_name.strip()
    event = await sales.holiday_period(context.session, name, context.today) if name else None
    if event is None:
        result.status = "not_found"
        return result
    result.holiday_name = event.name
    result.holiday = period_info(DateRange(event.start_date, event.end_date))
    dates = [event.start_date + timedelta(days=i) for i in range(result.holiday.days)]
    totals = await sales.orderable_qty_by_date(context.session, context.store_id, dates)
    if not totals:
        return result
    result.daily = [
        schemas.HolidayDay(biz_date=day, quantity=qty) for day, qty in sorted(totals.items())
    ]
    average = sum(totals.values()) / len(totals)
    result.holiday_daily_avg_qty = round(average, 1)
    options = await OrderAgent().build_options(context.session, context.store_id, context.today)
    baseline = options.find(BASE_OPTION_IDS["last_week"])
    if baseline:
        result.baseline = period_info(DateRange(baseline.reference_date, baseline.reference_date))
        result.baseline_daily_avg_qty = baseline.total_quantity
        result.change_pct = pct_change(average, baseline.total_quantity)
        result.status = "ok"
    return result


async def propose_order_draft(
    context: ToolContext, payload: schemas.ProposeOrderDraftInput
) -> schemas.ProposeOrderDraftOutput:
    target = payload.target_date or context.today
    options = await _options(context, target, payload.reference_date)
    if payload.reference_date is not None:
        option = next(iter(options.options), None)
    else:
        option = options.find(BASE_OPTION_IDS[payload.base_option or "last_week"])
    result = schemas.ProposeOrderDraftOutput(
        status="no_data", target_date=target, reason=payload.reason
    )
    if option is None:
        return result
    view = await _option_view(context, option)
    result.reference_date = view.reference_date
    result.basis_label = view.label
    result.promotion, result.stockout_products = view.promotion, view.stockout_products
    result.flags, result.notes = view.flags, view.notes
    result.base_total_quantity, result.base_total_amount = view.total_quantity, view.total_amount
    include, exclude = payload.include_product_ids, payload.exclude_product_ids or []
    base_ids = {item.product_id for item in view.items}
    result.not_in_base = [
        pid for pid in dict.fromkeys([*(include or []), *exclude]) if pid not in base_ids
    ]
    for item in view.items:
        if (include is not None and item.product_id not in include) or item.product_id in exclude:
            result.excluded.append(
                schemas.ExcludedItem(
                    product_id=item.product_id, name=item.name, quantity=item.quantity
                )
            )
        else:
            result.items.append(
                schemas.ProposalItem(**item.model_dump(), amount=item.quantity * item.unit_price)
            )
    if not result.items:
        result.status = "empty"
        result.empty_reason = "기준안에서 선택 조건에 맞는 발주 품목이 남지 않았습니다."
        return result
    result.status = "ok"
    result.total_quantity = sum(item.quantity for item in result.items)
    result.total_amount = sum(item.amount for item in result.items)
    result.action = OrderAgent._draft_action(option)
    result.action["quantities"] = {item.product_id: item.quantity for item in result.items}
    return result
