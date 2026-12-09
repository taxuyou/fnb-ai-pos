"""Read/propose tools exercised through the role-scoped registry on the seeded database."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select, update

from app.agents.base import pct_change
from app.agents.periods import resolve_period
from app.agents.production_agent import (
    LEAD_TIME_HOURS,
    RESTOCK_COVER_HOURS,
    URGENT_HOURS,
    assess_cover,
)
from app.agents.tools import InvalidArguments, ToolContext, ToolNotAllowed
from app.db.models import (
    Alert,
    ChatMessage,
    DailyChannelSales,
    DailyProductSales,
    InventorySnapshot,
    Order,
    OrderItem,
    Product,
)
from app.repositories import catalog, sales
from app.workflows.order_approval import MAX_ITEM_QUANTITY
from tests.conftest import HQ, OWNER, SEED_TODAY, STORE


@pytest.fixture
async def context(app):
    async with app.state.session_factory() as session:
        latest = await sales.latest_biz_date(session, STORE)
        yield ToolContext(session, STORE, "store_owner", SEED_TODAY, latest)


@pytest.fixture
def run_tool(app, context):
    async def run(name, **arguments):
        return await app.state.tool_registry.execute(context, name, arguments)

    return run


async def test_product_resolution_is_space_insensitive_and_reports_all_candidates(run_tool):
    result = await run_tool(
        "resolve_products",
        names=[
            "버터크루아상",
            "크루 아상",
            "크루아상",
            "냅킨",
            "빵",
            "카스테라",
            "킨",
            "카스테라",
        ],
    )
    assert [(p.query, p.name) for p in result.matched] == [
        ("버터크루아상", "버터 크루아상"),
        ("크루 아상", "버터 크루아상"),
        ("냅킨", "종이 냅킨 200매"),
    ]
    assert len(result.ambiguous) == 1 and result.ambiguous[0].query == "빵"
    assert {p.name for p in result.ambiguous[0].candidates} == {"모닝빵", "소금빵"}
    assert result.unmatched == ["카스테라", "킨"]


@pytest.mark.parametrize("metric", ["sales_amount", "order_count", "avg_ticket"])
async def test_sales_comparison_uses_the_selected_metric_and_channel(context, run_tool, metric):
    period = resolve_period(context.latest_biz_date, "this_month")
    channel = "delivery"
    await context.session.execute(
        delete(DailyChannelSales).where(
            DailyChannelSales.store_id == STORE,
            DailyChannelSales.channel == channel,
            DailyChannelSales.biz_date == period.current.start,
        )
    )
    result = await run_tool(
        "get_sales_comparison", relative_period="this_month", metric=metric, channel=channel
    )
    assert result.status == "ok" and result.channel_label == "배달"
    assert result.period.label == period.current.format()
    assert result.previous_period.label == period.previous.format()
    assert result.data_days == result.expected_days - 1 == period.current.days - 1
    for actual, span in [(result.current, period.current), (result.previous, period.previous)]:
        expected = await sales.channel_totals(context.session, STORE, span.start, span.end, channel)
        assert (actual.sales_amount, actual.order_count) == (
            expected.sales_amount,
            expected.order_count,
        )
        assert actual.avg_ticket == pytest.approx(expected.sales_amount / expected.order_count)
    assert result.change_pct == pct_change(
        getattr(result.current, metric), getattr(result.previous, metric)
    )


async def test_zero_orders_and_missing_channel_history_are_distinct(context, run_tool):
    conditions = (
        DailyChannelSales.store_id == STORE,
        DailyChannelSales.channel == "delivery",
        DailyChannelSales.biz_date == context.latest_biz_date,
    )
    await context.session.execute(
        update(DailyChannelSales).where(*conditions).values(order_count=0, sales_amount=0)
    )
    arguments = dict(relative_period="today", metric="avg_ticket", channel="delivery")
    zero = await run_tool("get_sales_comparison", **arguments)
    assert zero.status == "ok" and zero.data_days == 1
    assert zero.current.avg_ticket is zero.change_pct is None
    await context.session.execute(delete(DailyChannelSales).where(*conditions))
    missing = await run_tool("get_sales_comparison", **arguments)
    assert missing.status == "no_data" and missing.data_days == 0 and missing.expected_days == 1


async def test_channel_totals_shares_and_changes(context, run_tool):
    result = await run_tool("get_channel_breakdown")
    assert result.status == "ok" and len(result.channels) == 3
    assert result.total_order_count == sum(row.order_count for row in result.channels)
    assert result.total_sales_amount == sum(row.sales_amount for row in result.channels)
    for row in result.channels:
        now, before = [
            await sales.channel_totals(context.session, STORE, span.start, span.end, row.channel)
            for span in (result.period, result.previous_period)
        ]
        assert (row.order_count, row.sales_amount) == (now.order_count, now.sales_amount)
        assert row.order_share_pct == round(now.order_count / result.total_order_count * 100, 1)
        assert row.sales_share_pct == round(now.sales_amount / result.total_sales_amount * 100, 1)
        assert row.order_change_pct == pct_change(now.order_count, before.order_count)
        assert row.sales_change_pct == pct_change(now.sales_amount, before.sales_amount)


async def test_trend_uses_data_days_and_keeps_the_larger_second_half(context, run_tool):
    latest = context.latest_biz_date
    await context.session.execute(
        delete(DailyChannelSales).where(
            DailyChannelSales.store_id == STORE,
            DailyChannelSales.biz_date.in_(
                [latest - timedelta(days=1), latest - timedelta(days=3)]
            ),
        )
    )
    result = await run_tool("get_sales_trend")
    assert result.status == "ok"
    assert (
        result.expected_days,
        result.data_days,
        result.first_half_days,
        result.second_half_days,
    ) == (7, 5, 2, 3)
    series = await sales.daily_series(context.session, STORE, latest - timedelta(days=6), latest)
    assert [(d.biz_date, d.sales_amount, d.order_count) for d in result.days] == [
        (day, row.sales_amount, row.order_count) for day, row in series
    ]
    first = sum(row.sales_amount for _, row in series[:2]) / 2
    second = sum(row.sales_amount for _, row in series[2:]) / 3
    assert (result.first_half_avg, result.second_half_avg, result.change_pct) == (
        first,
        second,
        pct_change(second, first),
    )
    change = result.change_pct
    assert result.direction == ("flat" if abs(change) < 1 else ("up" if change > 0 else "down"))
    one = await run_tool("get_sales_trend", relative_period="today")
    assert one.direction == "insufficient" and one.data_days == 1 and one.change_pct is None


@pytest.mark.parametrize(("difference", "direction"), [(9, "flat"), (10, "up"), (-10, "down")])
async def test_trend_threshold(context, run_tool, difference, direction):
    period = resolve_period(context.latest_biz_date)
    facts = update(DailyChannelSales).where(DailyChannelSales.store_id == STORE)
    await context.session.execute(facts.values(sales_amount=1000))
    await context.session.execute(
        facts.where(DailyChannelSales.biz_date >= period.current.start + timedelta(days=3)).values(
            sales_amount=1000 + difference
        )
    )
    result = await run_tool("get_sales_trend")
    assert result.direction == direction


async def test_product_ranking_includes_unsold_active_menu_items_with_stable_ties(
    context, run_tool
):
    await context.session.execute(
        delete(DailyProductSales).where(
            DailyProductSales.store_id == STORE, DailyProductSales.product_id.in_(["P001", "P002"])
        )
    )
    await context.session.execute(
        update(Product).where(Product.id == "P003").values(is_active=False)
    )
    bottom = await run_tool("get_product_ranking", order="bottom", limit=10)
    assert bottom.status == "ok"
    assert [(r.product_id, r.sold_qty, r.sales_amount, r.rank) for r in bottom.items[:2]] == [
        ("P001", 0, 0, 1),
        ("P002", 0, 0, 2),
    ]
    assert all(r.category != "소모품" and r.product_id != "P003" for r in bottom.items)
    for alias, category in [
        ("빵", "베이커리"),
        ("음료수", "음료"),
        ("식사", "푸드"),
        ("소모품", "소모품"),
    ]:
        result = await run_tool("get_product_ranking", category=alias)
        assert result.category == category and {r.category for r in result.items} == {category}
        assert result.items == sorted(result.items, key=lambda r: (-r.sold_qty, r.product_id))
        for row in result.items:
            sold, amount = (
                await context.session.execute(
                    select(
                        func.sum(DailyProductSales.sold_qty),
                        func.sum(DailyProductSales.sales_amount),
                    ).where(
                        DailyProductSales.store_id == STORE,
                        DailyProductSales.product_id == row.product_id,
                        DailyProductSales.biz_date.between(result.period.start, result.period.end),
                    )
                )
            ).one()
            assert (row.sold_qty, row.sales_amount) == (sold or 0, amount or 0)
    unknown = await run_tool("get_product_ranking", category="기타")
    assert unknown.status == "unknown_category" and unknown.items == []
    assert unknown.category is unknown.period is None
    assert unknown.available_categories == sorted(
        {p.category for p in await catalog.list_products(context.session)}
    )


async def test_waste_totals_rates_and_highest_waste_products(context, run_tool):
    result = await run_tool("get_waste_summary", limit=3)
    assert result.status == "ok"
    for period, waste, rate in [
        (result.period, result.waste_qty, result.waste_rate_pct),
        (result.previous_period, result.previous_waste_qty, result.previous_waste_rate_pct),
    ]:
        rows = list(
            await context.session.scalars(
                select(DailyProductSales).where(
                    DailyProductSales.store_id == STORE,
                    DailyProductSales.biz_date.between(period.start, period.end),
                )
            )
        )
        sold = sum(r.sold_qty for r in rows)
        assert waste == sum(r.waste_qty for r in rows)
        assert rate == round(waste / (sold + waste) * 100, 1)
        if period == result.period:
            assert result.sold_qty == sold
            units = {}
            for row in rows:
                units[row.product_id] = units.get(row.product_id, 0) + row.waste_qty
            ranked = sorted(
                ((pid, qty) for pid, qty in units.items() if qty),
                key=lambda pair: (-pair[1], pair[0]),
            )
            assert [(r.product_id, r.waste_qty) for r in result.items] == ranked[:3]
            assert all(
                r.waste_rate_pct == round(100 * r.waste_qty / (r.waste_qty + r.sold_qty), 1)
                for r in result.items
            )
    assert result.change_pct == pct_change(result.waste_qty, result.previous_waste_qty)
    await context.session.execute(
        update(DailyProductSales)
        .where(DailyProductSales.store_id == STORE)
        .values(waste_qty=0, sold_qty=0)
    )
    zero = await run_tool("get_waste_summary")
    assert zero.status == "ok" and zero.items == []
    assert zero.change_pct is zero.waste_rate_pct is zero.previous_waste_rate_pct is None


async def test_tools_with_a_sales_baseline_report_missing_data(app, context):
    registry = app.state.tool_registry
    for name, arguments in [
        ("get_sales_comparison", {}),
        ("get_channel_breakdown", {}),
        ("get_sales_trend", {}),
        ("get_product_ranking", {}),
        ("get_waste_summary", {}),
        ("get_inventory_cover", {}),
        ("get_order_options", {}),
        ("compare_holiday_sales", {"period_name": "추석"}),
        ("propose_order_draft", {}),
    ]:
        result = await registry.execute(replace(context, latest_biz_date=None), name, arguments)
        assert result.status == "no_data", name
    for name in [
        "get_sales_comparison",
        "get_channel_breakdown",
        "get_sales_trend",
        "get_product_ranking",
        "get_waste_summary",
    ]:
        result = await registry.execute(
            replace(context, latest_biz_date=SEED_TODAY + timedelta(weeks=5)), name, {}
        )
        assert result.status == "no_data", name


async def test_inventory_cover_reuses_production_pace_and_handles_requested_names(
    context, run_tool
):
    result = await run_tool("get_inventory_cover")
    latest = context.latest_biz_date
    averages = await sales.average_daily_sold(
        context.session, STORE, latest - timedelta(days=27), latest
    )
    inventory = await catalog.inventory_with_products(context.session, STORE)
    expected = {}
    for snapshot, product in inventory:
        if product.category != "소모품":
            pace, cover = assess_cover(snapshot.on_hand_qty, averages[product.id])
            risk = (
                "HIGH"
                if cover < URGENT_HOURS
                else ("MEDIUM" if cover < LEAD_TIME_HOURS else "NONE")
            )
            recommended = (
                max(math.ceil(pace * RESTOCK_COVER_HOURS - snapshot.on_hand_qty), 1)
                if cover < LEAD_TIME_HOURS
                else 0
            )
            expected[product.id] = (
                snapshot.on_hand_qty,
                round(averages[product.id], 1),
                round(pace, 1),
                round(cover, 1),
                risk,
                recommended,
            )
    assert {
        r.product_id: (
            r.on_hand_qty,
            r.daily_avg_sold,
            r.hourly_pace,
            r.hours_of_cover,
            r.risk,
            r.recommended_qty,
        )
        for r in result.items
    } == expected
    assert result.status == "risk" and result.as_of == latest
    assert result.excluded_categories == ["소모품"]
    assert [r.hours_of_cover for r in result.items] == sorted(
        r.hours_of_cover for r in result.items
    )
    risky = await run_tool("get_inventory_cover", only_risk=True)
    assert risky.items == [r for r in result.items if r.risk in {"HIGH", "MEDIUM"}]
    assert risky.risk_count == result.risk_count == len(risky.items)
    filtered = await run_tool(
        "get_inventory_cover",
        product_ids=["P001", "P014", "invalid"],
        product_names=["크루아상", "냅킨", "빵", "카스테라"],
    )
    assert {r.name for r in filtered.items} == {"모닝빵", "버터 크루아상"}
    assert set(filtered.unmatched) == {"P014", "invalid", "냅킨", "빵", "카스테라"}


async def test_inventory_no_risk_no_history_and_no_stock_are_distinct(context, run_tool):
    await context.session.execute(
        update(InventorySnapshot)
        .where(InventorySnapshot.store_id == STORE)
        .values(on_hand_qty=1000)
    )
    healthy = await run_tool("get_inventory_cover", only_risk=True)
    assert healthy.status == "no_risk" and healthy.risk_count == 0 and healthy.items == []
    await context.session.execute(
        delete(DailyProductSales).where(
            DailyProductSales.store_id == STORE, DailyProductSales.product_id == "P001"
        )
    )
    unknown = await run_tool("get_inventory_cover", product_ids=["P001"])
    assert unknown.status == "no_data" and unknown.risk_count == 0
    assert [(r.risk, r.hours_of_cover, r.recommended_qty) for r in unknown.items] == [
        ("NO_DATA", None, 0)
    ]
    mixed = await run_tool("get_inventory_cover")
    assert mixed.status == "no_risk" and mixed.items[-1].risk == "NO_DATA"
    await context.session.execute(
        delete(InventorySnapshot).where(InventorySnapshot.store_id == STORE)
    )
    empty = await run_tool("get_inventory_cover", product_names=["모닝빵"])
    assert empty.status == "no_data" and empty.unmatched == ["모닝빵"] and empty.items == []


async def test_order_options_expose_each_dates_quantities_promotion_and_stockouts(
    context, run_tool
):
    options = await run_tool("get_order_options")
    assert (
        options.status == "ok"
        and options.target_date == SEED_TODAY
        and options.target_weekday == "수요일"
    )
    dates = [SEED_TODAY - timedelta(weeks=weeks) for weeks in (1, 2, 3, 4)]
    totals = await sales.orderable_qty_by_date(context.session, STORE, dates)
    assert options.four_week_avg_quantity == round(sum(totals.values()) / len(totals), 1)
    assert [o.reference_date for o in options.options] == [dates[0], dates[1], dates[3]]
    for option in options.options:
        day = option.reference_date
        records = await sales.orderable_sales_on(context.session, STORE, day)
        assert {(r.product_id, r.quantity, r.unit_price) for r in option.items} == {
            (row.product_id, row.sold_qty, row.unit_price) for row in records if row.sold_qty > 0
        }
        assert option.total_quantity == totals[day]
        assert option.total_amount == sum(r.quantity * r.unit_price for r in option.items)
        assert option.promotion == await sales.promotion_on(context.session, day)
        assert ("PROMO_PERIOD" in option.flags) == bool(option.promotion)
        assert set(option.stockout_products) == {
            row.product_name for row in records if row.stockout_minutes
        }
        assert len(option.notes) == len(option.flags)
    target = SEED_TODAY + timedelta(days=3)
    specific = await run_tool("get_order_options", target_date=target, reference_date=dates[1])
    assert specific.target_weekday == "토요일" and specific.target_date == target
    assert len(specific.options) == 1 and specific.options[0].items == options.options[1].items
    missing = await run_tool("get_order_options", reference_date=SEED_TODAY)
    assert missing.status == "no_data" and missing.options == []


async def test_holiday_comparison_uses_recorded_days_and_last_weeks_option(context, run_tool):
    event = await sales.holiday_period(context.session, "추석", SEED_TODAY)
    await context.session.execute(
        delete(DailyProductSales).where(
            DailyProductSales.store_id == STORE, DailyProductSales.biz_date == event.start_date
        )
    )
    result = await run_tool("compare_holiday_sales", period_name="추석")
    assert result.status == "ok" and result.holiday_name == event.name
    assert result.holiday.start == event.start_date and result.holiday.end == event.end_date
    dates = [event.start_date + timedelta(days=i) for i in range(result.holiday.days)]
    totals = await sales.orderable_qty_by_date(context.session, STORE, dates)
    assert [(row.biz_date, row.quantity) for row in result.daily] == sorted(totals.items())
    average = sum(totals.values()) / len(totals)
    day = SEED_TODAY - timedelta(weeks=1)
    baseline = sum(r.sold_qty for r in await sales.orderable_sales_on(context.session, STORE, day))
    assert result.baseline.start == result.baseline.end == day
    assert result.baseline.label == day.isoformat()
    assert result.baseline_daily_avg_qty == baseline
    assert result.holiday_daily_avg_qty == round(average, 1) and result.change_pct == pct_change(
        average, baseline
    )
    missing = await run_tool("compare_holiday_sales", period_name="없는 기간")
    assert missing.status == "not_found"
    await context.session.execute(
        delete(DailyProductSales).where(
            DailyProductSales.store_id == STORE, DailyProductSales.biz_date == day
        )
    )
    assert (await run_tool("compare_holiday_sales", period_name="추석")).status == "no_data"


async def test_proposed_draft_filters_quantities_and_keeps_reference_evidence(run_tool):
    options = await run_tool("get_order_options")
    base = options.options[1]
    keep, drop = base.items[:2]
    reason = "선택한 품목만 발주합니다."
    result = await run_tool(
        "propose_order_draft",
        base_option="two_weeks",
        include_product_ids=[keep.product_id, drop.product_id, "P010"],
        exclude_product_ids=[drop.product_id, "P010", "P011"],
        reason=reason,
    )
    assert result.status == "ok" and result.reason == reason and result.basis_label == base.label
    assert result.promotion == base.promotion and result.flags == base.flags
    assert result.stockout_products == base.stockout_products and result.notes == base.notes
    assert result.not_in_base == ["P010", "P011"]
    assert (
        result.base_total_amount == base.total_amount
        and result.base_total_quantity == base.total_quantity
    )
    assert [(r.product_id, r.quantity) for r in result.excluded] == [
        (r.product_id, r.quantity) for r in base.items if r.product_id != keep.product_id
    ]
    assert (
        result.total_quantity == keep.quantity
        and result.total_amount == keep.quantity * keep.unit_price
    )
    assert result.items[0].amount == result.total_amount
    assert result.action == {
        "type": "create_draft",
        "label": "이 안으로 초안 만들기",
        "reference_date": base.reference_date.isoformat(),
        "quantities": {keep.product_id: keep.quantity},
    }
    specific = await run_tool("propose_order_draft", reference_date=base.reference_date)
    assert specific.total_quantity == base.total_quantity and specific.action["quantities"] == {
        r.product_id: r.quantity for r in base.items
    }
    empty = await run_tool("propose_order_draft", include_product_ids=[])
    assert empty.status == "empty" and empty.empty_reason and empty.action is None
    assert len(empty.excluded) == len(options.options[0].items)
    assert empty.reference_date == options.options[0].reference_date
    missing = await run_tool("propose_order_draft", reference_date=SEED_TODAY)
    assert missing.status == "no_data" and missing.action is None


@pytest.fixture
async def draft(approval):
    return await approval.create_draft(
        store_id=STORE, quantities={"P001": 10, "P002": 17, "P005": 13}, created_by="owner"
    )


def patch_args(order, *operations):
    return dict(draft_id=order.id, expected_version=order.version, operations=list(operations))


async def test_draft_read_and_patch_conceal_other_stores_drafts(app, context, draft):
    foreign = replace(context, store_id="S002")
    registry = app.state.tool_registry
    for name, arguments, status in [
        ("get_active_draft", {"draft_id": draft.id}, "not_found"),
        ("propose_draft_patch", patch_args(draft, {"op": "clamp_safe"}), "draft_not_found"),
    ]:
        denied = await registry.execute(foreign, name, arguments)
        missing = await registry.execute(foreign, name, {**arguments, "draft_id": "missing"})
        assert denied.status == status
        assert denied.model_dump(exclude={"draft_id"}) == missing.model_dump(exclude={"draft_id"})
        if name == "propose_draft_patch":
            assert denied.action is None and denied.message


async def test_draft_versions_and_editability(approval, draft, run_tool):
    checked, risk = await approval.check_risk(draft.id, {"P001": 0})
    view = await run_tool("get_active_draft", draft_id=draft.id)
    assert view.editable and view.order_status == "RISK_CHECKED"
    assert view.version == view.risk_checked_version == checked.version
    assert view.risk.level == risk.level and view.risk.risky_count == len(risk.items)
    stale = await run_tool("propose_draft_patch", **patch_args(draft, {"op": "clamp_safe"}))
    assert stale.status == "version_conflict" and stale.message and stale.action is None
    assert stale.current_version == checked.version
    outcome = await approval.confirm(draft.id, confirmed_by="owner")
    frozen = await run_tool("propose_draft_patch", **patch_args(checked, {"op": "clamp_safe"}))
    assert frozen.status == "not_editable" and frozen.action is None and frozen.message
    view = await run_tool("get_active_draft", draft_id=draft.id)
    assert view.version == outcome.order.version and not view.editable


async def test_patch_uses_stored_baseline_for_both_assessments_and_totals(
    approval, draft, run_tool
):
    edited = await approval.update_quantities(draft.id, {"P001": 30})
    view = await run_tool("get_active_draft", draft_id=edited.id)
    first, second, third = view.items
    assert view.editable and view.order_status == "DRAFT" and view.risk.level == "MEDIUM"
    assert (first.baseline_quantity, first.quantity, first.ratio_pct, first.risk_type) == (
        10,
        30,
        300,
        "WASTE",
    )

    result = await run_tool(
        "propose_draft_patch",
        **patch_args(
            edited,
            {"op": "set", "product_id": first.product_id, "quantity": 8},
            {"op": "delta", "product_id": first.product_id, "quantity": 2},
            {"op": "exclude", "product_id": second.product_id},
        ),
    )
    assert result.status == "ok" and result.unchanged_count == 1
    a, b = result.changes
    assert (a.before, a.after, a.baseline_quantity, a.delta, a.risk_before, a.risk_after) == (
        30,
        10,
        10,
        -20,
        "WASTE",
        None,
    )
    assert (b.before, b.after, b.risk_before, b.risk_after) == (
        second.quantity,
        0,
        None,
        "SHORTAGE",
    )
    assert [r.product_id for r in result.risk_before.items] == [first.product_id]
    assert [r.product_id for r in result.risk_after.items] == [second.product_id]
    assert (
        result.before_total_quantity == edited.total_quantity
        and result.before_total_amount == edited.total_amount
    )
    assert result.after_total_quantity == a.after + third.quantity
    assert (
        result.after_total_amount == a.after * first.unit_price + third.quantity * third.unit_price
    )
    assert (
        result.quantity_delta
        == result.after_total_quantity - result.before_total_quantity
        == sum(c.delta for c in result.changes)
    )
    assert (
        result.amount_delta
        == result.after_total_amount - result.before_total_amount
        == sum(c.amount_delta for c in result.changes)
    )
    assert result.action["quantities"] == {a.product_id: a.after, b.product_id: b.after}
    assert (
        result.action["type"] == "apply_draft_patch"
        and result.action["expected_version"] == edited.version
    )
    for key in [
        "draft_id",
        "before_total_quantity",
        "after_total_quantity",
        "quantity_delta",
        "before_total_amount",
        "after_total_amount",
        "amount_delta",
    ]:
        assert result.action[key] == getattr(result, key)
    assert [c["product_id"] for c in result.action["changes"]] == [a.product_id, b.product_id]
    assert (
        result.action["risk_before"]["level"] == "MEDIUM"
        and result.action["risk_after"]["level"] == "HIGH"
    )
    assert result.action["risk_after"]["items"][0]["message"] == result.risk_after.items[0].message


async def test_clamp_safe_applies_in_sequence_to_one_or_all_products(approval, draft, run_tool):
    edited = await approval.update_quantities(draft.id, {"P002": 0, "P005": 100})
    targeted = await run_tool(
        "propose_draft_patch", **patch_args(edited, {"op": "clamp_safe", "product_id": "P002"})
    )
    assert targeted.action["quantities"] == {"P002": math.ceil(0.8 * 17)}
    assert [(r.product_id, r.risk_type) for r in targeted.risk_after.items] == [("P005", "WASTE")]
    all_items = await run_tool(
        "propose_draft_patch",
        **patch_args(edited, {"op": "exclude", "product_id": "P001"}, {"op": "clamp_safe"}),
    )
    assert all_items.action["quantities"] == {
        "P001": 8,
        "P002": math.ceil(0.8 * 17),
        "P005": math.floor(1.3 * 13),
    }
    assert len(all_items.risk_before.items) == 2
    assert all_items.risk_after.level == "LOW" and all_items.risk_after.items == []


@pytest.mark.parametrize("manual", [True, False])
async def test_clamp_safe_with_a_zero_baseline(approval, run_tool, manual):
    baseline = {"P001": 0, "P002": 5}
    kwargs = (
        {} if manual else {"option_id": "option_reference", "recommendation_quantities": baseline}
    )
    draft = await approval.create_draft(
        store_id=STORE, quantities=baseline, created_by="owner", **kwargs
    )
    edited = await approval.update_quantities(draft.id, {"P001": 5})
    result = await run_tool("propose_draft_patch", **patch_args(edited, {"op": "clamp_safe"}))
    if manual:
        assert result.status == "no_change" and result.action is None
        assert len(result.notes) == 1 and "기준 수량이 0" in result.notes[0]
        assert result.risk_after.items[0].expected_quantity == 0
    else:
        assert result.action["quantities"] == {"P001": 1} and result.risk_after.items == []


async def test_patch_bounds_skipped_products_and_changes_that_cancel(draft, run_tool):
    result = await run_tool(
        "propose_draft_patch",
        **patch_args(
            draft,
            {"op": "delta", "product_id": "P002", "quantity": -100},
            {"op": "delta", "product_id": "P005", "quantity": MAX_ITEM_QUANTITY},
            {"op": "exclude", "product_id": "P013"},
            {"op": "clamp_safe", "product_id": "missing"},
        ),
    )
    assert result.action["quantities"] == {"P002": 0, "P005": MAX_ITEM_QUANTITY}
    assert result.unchanged_count == 1 and len(result.notes) == 4
    assert "종이 냅킨 200매" in result.notes[-2] and "missing" in result.notes[-1]
    assert all("이 초안에 없어 건너뛰었습니다" in note for note in result.notes[-2:])
    no_change = await run_tool(
        "propose_draft_patch",
        **patch_args(
            draft,
            {"op": "delta", "product_id": "P002", "quantity": 1},
            {"op": "delta", "product_id": "P002", "quantity": -1},
        ),
    )
    assert no_change.status == "no_change" and no_change.message and no_change.action is None
    assert no_change.unchanged_count == len(draft.items) and no_change.changes == []
    assert no_change.risk_before == no_change.risk_after


async def test_hq_tools_match_api_totals_and_rank_ties_and_unknown_changes(
    app, client, context, draft
):
    registry = app.state.tool_registry
    hq = replace(context, role="hq_admin")
    rows = (await client.get("/api/hq/stores", headers=HQ)).json()["stores"]
    result = await registry.execute(hq, "get_hq_summary", {})
    assert result.model_dump() == (await client.get("/api/hq/summary", headers=HQ)).json()
    assert result.sales_amount == sum(r["sales_amount"] for r in rows)
    assert result.orders_in_progress >= 1
    for metric in ["sales_amount", "order_count", "open_alerts"]:
        for order in ["top", "bottom"]:
            sign = -1 if order == "top" else 1
            expected = sorted(rows, key=lambda r: (sign * r[metric], r["store_id"]))
            ranked = await registry.execute(
                hq, "get_hq_store_ranking", dict(metric=metric, order=order, limit=3)
            )
            assert [(row.rank, row.store_id, getattr(row, metric)) for row in ranked.rows] == [
                (i, row["store_id"], row[metric]) for i, row in enumerate(expected[:3], 1)
            ]
    await context.session.execute(
        delete(DailyChannelSales).where(
            DailyChannelSales.store_id == STORE,
            DailyChannelSales.biz_date == context.latest_biz_date - timedelta(weeks=1),
        )
    )
    for order in ["top", "bottom"]:
        ranked = await registry.execute(
            hq, "get_hq_store_ranking", {"metric": "sales_change_pct", "order": order}
        )
        assert (
            ranked.rows[-1].store_id == STORE
            and ranked.rows[-1].sales_change_vs_last_week_pct is None
        )
        changes = [r.sales_change_vs_last_week_pct for r in ranked.rows[:-1]]
        assert changes == sorted(changes, reverse=order == "top")


async def test_roles_and_input_validation_filter_the_tool_registry(app, context):
    registry = app.state.tool_registry
    hq_names = {"get_hq_summary", "get_hq_store_ranking"}
    assert hq_names.isdisjoint(spec.name for spec in registry.for_role("store_owner"))
    assert len(registry.for_role("hq_admin")) == 14
    for name in hq_names:
        with pytest.raises(ToolNotAllowed):
            await registry.execute(context, name, {})
    for name, arguments in [
        ("get_sales_trend", {"extra": "private-input-value"}),
        (
            "propose_draft_patch",
            {
                "draft_id": "private-input-value",
                "expected_version": 1,
                "operations": [{"op": "set", "product_id": "P001"}],
            },
        ),
        ("propose_order_draft", {"reference_date": SEED_TODAY, "base_option": "last_week"}),
    ]:
        with pytest.raises(InvalidArguments) as error:
            await registry.execute(context, name, arguments)
        assert "private-input-value" not in str(error.value)


async def _snapshot(session):
    tables = [Order.__table__, OrderItem.__table__, Alert.__table__, ChatMessage.__table__]
    return {
        table.name: (await session.execute(select(table).order_by(table.c.id))).all()
        for table in tables
    }


async def test_executing_every_tool_preserves_operational_rows(app, context, draft):
    registry = app.state.tool_registry
    hq = replace(context, role="hq_admin")
    arguments = {
        "resolve_products": {"names": ["크루아상"]},
        "get_sales_comparison": {},
        "get_channel_breakdown": {},
        "get_sales_trend": {},
        "get_product_ranking": {},
        "get_waste_summary": {},
        "get_inventory_cover": {},
        "get_order_options": {},
        "compare_holiday_sales": {"period_name": "추석"},
        "get_active_draft": {"draft_id": draft.id},
        "propose_order_draft": {"exclude_product_ids": ["P013"]},
        "propose_draft_patch": patch_args(draft, {"op": "exclude", "product_id": "P002"}),
        "get_hq_summary": {},
        "get_hq_store_ranking": {},
    }
    assert set(arguments) == set(registry.names())
    before = await _snapshot(context.session)
    for name, args in arguments.items():
        result = await registry.execute(hq, name, args)
        if name.startswith("propose_"):
            assert result.status == "ok" and result.action
        assert not (context.session.dirty or context.session.new or context.session.deleted), name
        assert await _snapshot(context.session) == before, name
    async with app.state.session_factory() as session:
        assert await _snapshot(session) == before


async def test_patch_action_applies_the_preview_once_through_the_http_api(client, run_tool):
    proposal = await run_tool("propose_order_draft", include_product_ids=["P001", "P002"])
    action = proposal.action
    response = await client.post(
        "/api/v1/orders/draft",
        headers=OWNER,
        json={
            "store_id": STORE,
            "reference_date": action["reference_date"],
            "quantities": action["quantities"],
        },
    )
    assert response.status_code == 201
    draft_id = response.json()["draft_order_id"]
    draft = await run_tool("get_active_draft", draft_id=draft_id)
    preview = await run_tool(
        "propose_draft_patch",
        draft_id=draft_id,
        expected_version=draft.version,
        operations=[{"op": "exclude", "product_id": "P001"}],
    )
    patch = preview.action
    path = f"/api/v1/orders/draft/{patch['draft_id']}"
    body = {"quantities": patch["quantities"], "expected_version": patch["expected_version"]}
    applied = await client.patch(path, headers=OWNER, json=body)
    assert applied.status_code == 200
    assert applied.json()["total_quantity"] == patch["after_total_quantity"]
    assert applied.json()["total_amount"] == patch["after_total_amount"]
    assert {i["product_id"]: i["baseline_quantity"] for i in applied.json()["items"]} == action[
        "quantities"
    ]
    replay = await client.patch(path, headers=OWNER, json=body)
    assert (
        replay.status_code == 409
        and replay.json()["detail"]["current_version"] == draft.version + 1
    )
    risk = (await client.post(f"{path}/risk", headers=OWNER)).json()["risk"]
    assert risk["level"] == preview.risk_after.level
    assert [(r["product_id"], r["risk_type"]) for r in risk["items"]] == [
        (r.product_id, r.risk_type) for r in preview.risk_after.items
    ]


async def test_clamp_skips_an_unreachable_recommendation_baseline(approval, run_tool):
    draft = await approval.create_draft(
        store_id=STORE,
        quantities={"P001": 1},
        created_by="owner",
        option_id="option_reference",
        recommendation_quantities={"P001": MAX_ITEM_QUANTITY * 2},
    )
    result = await run_tool("propose_draft_patch", **patch_args(draft, {"op": "clamp_safe"}))
    assert result.status == "no_change" and result.action is None
    assert len(result.notes) == 1 and "품목 수량 한도" in result.notes[0]
