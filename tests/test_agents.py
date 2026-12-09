"""Unit tests for the three domain agents (sales, production, order)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import delete, select, update

from app.agents.base import josa, won
from app.agents.order_agent import OrderAgent
from app.agents.periods import resolve_period
from app.agents.production_agent import ProductionAgent
from app.agents.sales_agent import SalesAgent
from app.db.models import (
    DailyChannelSales,
    DailyProductSales,
    InventorySnapshot,
    Order,
    Store,
)
from app.orchestration.trace import IntentResult
from app.repositories import sales
from tests.conftest import STORE


def _intent(
    intent: str,
    *,
    sub_intent: str | None = None,
    params: dict | None = None,
) -> IntentResult:
    return IntentResult(
        intent=intent,
        source="RULE",
        sub_intent=sub_intent,
        params=dict(params or {}),
    )


# ── SalesAgent ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "relative_period",
    [None, "today", "yesterday", "this_week", "last_week", "this_month", "last_month"],
)
async def test_sales_comparison_applies_period_and_writes_date_ranges(app, relative_period):
    agent = SalesAgent()
    params = {"relative_period": relative_period} if relative_period else {}
    async with app.state.session_factory() as session:
        latest = await sales.latest_biz_date(session, STORE)
        assert latest == date(2025, 3, 11)
        expected = resolve_period(latest, relative_period)
        expected_cur = await sales.channel_totals(
            session, STORE, expected.current.start, expected.current.end
        )
        expected_prev = await sales.channel_totals(
            session, STORE, expected.previous.start, expected.previous.end
        )

        reply = await agent.answer(session, STORE, _intent("SALES_COMPARISON", params=params))

    assert expected.current.format() in reply.answer
    assert expected.previous.format() in reply.answer
    assert reply.data["period"] == expected.current.as_dict()
    assert reply.data["previous_period"] == expected.previous.as_dict()
    assert reply.data["sales_amount"] == expected_cur.sales_amount
    assert reply.data["previous_sales_amount"] == expected_prev.sales_amount
    assert reply.ignored_params == []


async def test_sales_comparison_avg_ticket_and_zero_order_guard(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        reply = await agent.answer(
            session,
            STORE,
            _intent(
                "SALES_COMPARISON",
                params={"relative_period": "this_week", "metric": "avg_ticket"},
            ),
        )
        expected_ticket = round(reply.data["sales_amount"] / reply.data["order_count"], 1)
        assert reply.data["avg_ticket"] == expected_ticket
        assert "객단가" in reply.answer
        assert won(expected_ticket) in reply.answer

        # Zero out order counts on the latest day to verify zero-denominator protection.
        await session.execute(
            update(DailyChannelSales)
            .where(
                DailyChannelSales.store_id == STORE,
                DailyChannelSales.biz_date == date(2025, 3, 11),
            )
            .values(order_count=0, sales_amount=0)
        )
        await session.commit()

        zero_reply = await agent.answer(
            session,
            STORE,
            _intent(
                "SALES_COMPARISON",
                params={"relative_period": "today", "metric": "avg_ticket"},
            ),
        )
        assert zero_reply.data["avg_ticket"] is None
        assert zero_reply.data["avg_ticket_change_pct"] is None
        assert "0건" in zero_reply.answer
        assert "2025-03-11" in zero_reply.answer
        assert "2025-03-11 ~ 2025-03-11" not in zero_reply.answer


async def test_sales_comparison_filters_by_channel(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        expected_delivery = await sales.channel_totals(
            session, STORE, date(2025, 3, 3), date(2025, 3, 9), channel="delivery"
        )
        expected_total = await sales.channel_totals(
            session, STORE, date(2025, 3, 3), date(2025, 3, 9)
        )
        reply = await agent.answer(
            session,
            STORE,
            _intent(
                "SALES_COMPARISON",
                params={"relative_period": "last_week", "channel": "delivery"},
            ),
        )
    assert reply.data["channel"] == "delivery"
    assert reply.data["sales_amount"] == expected_delivery.sales_amount
    assert reply.data["sales_amount"] < expected_total.sales_amount
    assert "배달" in reply.answer
    assert "2025-03-03 ~ 2025-03-09" in reply.answer
    assert reply.ignored_params == []


async def test_channel_analysis_sales_share_sum_and_sales_metric_wording(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        reply = await agent.answer(
            session,
            STORE,
            _intent(
                "CHANNEL_ANALYSIS",
                params={
                    "relative_period": "last_week",
                    "metric": "sales",
                    "channel": "delivery",
                },
            ),
        )
    rows = reply.data["channels"]
    assert abs(sum(row["sales_share_pct"] for row in rows) - 100.0) < 0.3
    delivery = next(row for row in rows if row["channel"] == "delivery")
    assert delivery["sales_change_pct"] is not None
    assert reply.data["period"] == {"start": "2025-03-03", "end": "2025-03-09"}
    assert reply.data["previous_period"] == {"start": "2025-02-24", "end": "2025-03-02"}

    lines = reply.answer.splitlines()
    assert lines[0].startswith("지난주(2025-03-03 ~ 2025-03-09) 배달 매출은")
    assert f"{delivery['sales_share_pct']}%" in lines[0]
    assert lines[1].startswith("- 배달:")
    assert won(delivery["sales_amount"]) in lines[1]


async def test_trend_uses_actual_split_days_and_reports_sparse_coverage(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        # Remove two days inside the default recent 7-day window (2025-03-05 ~ 2025-03-11)
        # so only 5 days remain: earlier=2 days, later=3 days.
        await session.execute(
            delete(DailyChannelSales).where(
                DailyChannelSales.store_id == STORE,
                DailyChannelSales.biz_date.in_([date(2025, 3, 6), date(2025, 3, 8)]),
            )
        )
        await session.commit()

        reply = await agent.answer(session, STORE, _intent("TREND"))

    assert reply.data["expected_days"] == 7
    assert reply.data["actual_days"] == 5
    assert reply.data["earlier_days"] == 2
    assert reply.data["later_days"] == 3
    assert "앞 2일" in reply.answer
    assert "뒤 3일" in reply.answer
    assert "앞 7일" not in reply.answer
    assert "조회 7일 중 데이터 5일" in reply.answer
    assert "2025-03-05 ~ 2025-03-11" in reply.answer


async def test_trend_widens_single_day_period_with_ignored_params(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        reply = await agent.answer(
            session, STORE, _intent("TREND", params={"relative_period": "yesterday"})
        )
    assert reply.data["period"] == {"start": "2025-03-05", "end": "2025-03-11"}
    assert "2025-03-05 ~ 2025-03-11" in reply.answer
    assert any(entry["name"] == "relative_period" for entry in reply.ignored_params)


async def test_ranking_respects_period_and_reports_unsupported_channel(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        expected_top = await sales.top_products(
            session, STORE, date(2025, 3, 10), date(2025, 3, 10), order_by="sales"
        )
        reply = await agent.answer(
            session,
            STORE,
            _intent(
                "RANKING",
                params={"relative_period": "yesterday", "metric": "sales", "channel": "delivery"},
            ),
        )
    assert reply.data["period"] == {"start": "2025-03-10", "end": "2025-03-10"}
    assert "2025-03-10" in reply.answer
    assert "2025-03-10 ~ 2025-03-10" not in reply.answer
    assert reply.data["top"][0]["name"] == expected_top[0][0]
    assert any(entry["name"] == "channel" for entry in reply.ignored_params)


async def test_daily_summary_handles_single_and_multi_day_periods(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        yesterday = await agent.answer(
            session, STORE, _intent("DAILY_SUMMARY", params={"relative_period": "yesterday"})
        )
        last_week = await agent.answer(
            session, STORE, _intent("DAILY_SUMMARY", params={"relative_period": "last_week"})
        )
    assert yesterday.data["period"] == {"start": "2025-03-10", "end": "2025-03-10"}
    assert yesterday.data["previous_period"] == {"start": "2025-03-03", "end": "2025-03-03"}
    assert "2025-03-10" in yesterday.answer
    assert "2025-03-10 ~ 2025-03-10" not in yesterday.answer

    assert last_week.data["period"] == {"start": "2025-03-03", "end": "2025-03-09"}
    assert last_week.data["days"] == 7
    assert last_week.data["actual_days"] == 7
    assert "일평균" in last_week.answer
    assert "2025-03-03 ~ 2025-03-09" in last_week.answer


async def test_sales_follow_up_explains_basis_instead_of_repeating_summary(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        first = await agent.answer(
            session, STORE, _intent("SALES_COMPARISON", params={"relative_period": "this_week"})
        )
        follow_up = await agent.answer(
            session,
            STORE,
            _intent(
                "SALES_COMPARISON", params={"relative_period": "this_week", "follow_up": "why"}
            ),
        )
    assert follow_up.answer != first.answer
    assert "계산 근거" in follow_up.answer
    assert "산식" in follow_up.answer
    assert "2025-03-10 ~ 2025-03-11" in follow_up.answer


async def test_holiday_period_escapes_like_wildcards(app):
    async with app.state.session_factory() as session:
        assert await sales.holiday_period(session, "%", date(2025, 3, 12)) is None
        assert await sales.holiday_period(session, "_", date(2025, 3, 12)) is None
        found = await sales.holiday_period(session, "추석", date(2025, 3, 12))
        assert found is not None
        assert "추석" in found.name


# ── ProductionAgent ──────────────────────────────────────────────────────


async def test_production_excludes_consumables_from_risk_assessment(app):
    agent = ProductionAgent()
    async with app.state.session_factory() as session:
        # Deplete consumables ("종이 냅킨 200매", "테이크아웃 컵 50입") to 0.
        await session.execute(
            update(InventorySnapshot)
            .where(
                InventorySnapshot.store_id == STORE,
                InventorySnapshot.product_id.in_(["P013", "P014"]),
            )
            .values(on_hand_qty=0)
        )
        await session.commit()

        risks = await agent.assess(session, STORE)
        risk_ids = {risk.product_id for risk in risks}
        assert "P013" not in risk_ids
        assert "P014" not in risk_ids
        assert risk_ids == {"P003", "P005", "P007"}


async def test_production_answers_for_specific_product_including_healthy_and_missing(app):
    agent = ProductionAgent()
    async with app.state.session_factory() as session:
        # Healthy bakery item ("모닝빵" is not in LOW_STOCK_COVER_HOURS)
        healthy = await agent.answer(
            session, STORE, _intent("PRODUCTION", params={"product_name": "모닝빵"})
        )
        # Missing from inventory ("드립 커피" has no inventory snapshot)
        missing = await agent.answer(
            session, STORE, _intent("PRODUCTION", params={"product_name": "드립 커피"})
        )
    assert healthy.data["product"]["product_name"] == "모닝빵"
    assert healthy.data["product"]["at_risk"] is False
    assert healthy.data["product"]["hours_of_cover"] >= 2.0
    assert "모닝빵" in healthy.answer
    assert "시간분" in healthy.answer
    assert healthy.ignored_params == []

    assert any(entry["name"] == "product_name" for entry in missing.ignored_params)
    assert len(missing.data["risks"]) == 3


async def test_production_distinguishes_no_data_from_no_risk_and_handles_follow_up(app):
    agent = ProductionAgent()
    async with app.state.session_factory() as session:
        # Brand new store with no sales rows -> no-data.
        session.add(Store(id="S099", name="샘플 신규점", region="가상시 신규구"))
        await session.commit()

        no_data = await agent.answer(session, "S099", _intent("PRODUCTION"))
        assert no_data.data["status"] == "no-data"
        assert "판매 데이터가 없어" in no_data.answer

        # Replenish all items in S001 so none are at risk -> no-risk.
        await session.execute(
            update(InventorySnapshot)
            .where(InventorySnapshot.store_id == STORE)
            .values(on_hand_qty=500)
        )
        await session.commit()

        no_risk = await agent.answer(session, STORE, _intent("PRODUCTION"))
        assert no_risk.data["status"] == "no-risk"
        assert "소진될 것으로 보이는 품목은 없습니다" in no_risk.answer

        follow_up = await agent.answer(
            session, STORE, _intent("PRODUCTION", params={"follow_up": "why"})
        )
        assert "산식" in follow_up.answer
        assert "영업 14시간" in follow_up.answer
        assert follow_up.answer != no_risk.answer


# ── OrderAgent ───────────────────────────────────────────────────────────


async def test_order_compare_special_handles_zero_denominator(app):
    agent = OrderAgent()
    async with app.state.session_factory() as session:
        target = await agent.target_date(session, STORE)
        ref_date = target - timedelta(days=7)
        await session.execute(
            update(DailyProductSales)
            .where(
                DailyProductSales.store_id == STORE,
                DailyProductSales.biz_date == ref_date,
            )
            .values(sold_qty=0)
        )
        await session.commit()

        reply = await agent.answer(
            session,
            STORE,
            _intent(
                "order_compare_special",
                sub_intent="ORDER_COMPARE_SPECIAL",
                params={"period_name": "추석"},
            ),
        )
    assert reply.data["current_quantity"] == 0
    assert reply.data["difference_pct"] is None
    assert "비교 불가" in reply.answer


async def test_order_compare_special_follow_ups_explain_that_comparison(app):
    agent = OrderAgent()
    answers = {}
    async with app.state.session_factory() as session:
        before = len((await session.scalars(select(Order))).all())
        for follow_up in (None, "why", "detail"):
            params = {"period_name": "추석"}
            if follow_up:
                params["follow_up"] = follow_up
            # A follow-up arrives as a rationale request that still carries the period.
            intent = (
                _intent("ORDER", sub_intent="ORDER_RATIONALE", params=params)
                if follow_up
                else _intent(
                    "order_compare_special", sub_intent="ORDER_COMPARE_SPECIAL", params=params
                )
            )
            answers[follow_up] = await agent.answer(session, STORE, intent)
        after = len((await session.scalars(select(Order))).all())

    assert before == after
    assert len({reply.answer for reply in answers.values()}) == 3
    assert all(not reply.ignored_params for reply in answers.values())
    summary, why, detail = answers[None], answers["why"], answers["detail"]
    average = summary.data["period_avg_quantity"]
    assert "산식" in why.answer and f"{average:,.0f}개" in why.answer
    daily = detail.data["daily_quantities"]
    assert len(daily) >= 1 and all(day in detail.answer for day in daily)
    assert round(sum(daily.values()) / len(daily), 1) == average


async def test_order_exclude_item_multiple_amount_unmatched_and_all_excluded(app):
    agent = OrderAgent()
    async with app.state.session_factory() as session:
        options = await agent.build_options(session, STORE)
        base = options.find("option_last_week")
        assert base is not None

        multi = await agent.answer(
            session,
            STORE,
            _intent(
                "order_exclude_item",
                sub_intent="ORDER_EXCLUDE_ITEM",
                params={
                    "base_option": "last_week",
                    "exclude_items": ["소금빵", "버터 크루아상", "드립 커피"],
                },
            ),
        )
        assert set(multi.data["removed"]) == {"소금빵", "버터 크루아상"}
        assert multi.data["total_amount"] > 0
        assert won(multi.data["total_amount"]) in multi.answer
        assert multi.actions[0]["type"] == "create_draft"
        assert "P005" not in multi.actions[0]["quantities"]
        assert "P006" not in multi.actions[0]["quantities"]
        assert any(
            entry["name"] == "exclude_items" and entry["value"] == "드립 커피"
            for entry in multi.ignored_params
        )

        # Excluding every product in the option must NOT produce a create_draft action.
        all_names = [item.product_name for item in base.items]
        empty = await agent.answer(
            session,
            STORE,
            _intent(
                "order_exclude_item",
                sub_intent="ORDER_EXCLUDE_ITEM",
                params={"base_option": "last_week", "exclude_items": all_names},
            ),
        )
        assert empty.actions == []
        assert empty.data["total_quantity"] == 0
        assert "초안을 만들 수 없습니다" in empty.answer


async def test_order_rationale_reads_real_promotions_and_follows_previous_params(app):
    agent = OrderAgent()
    async with app.state.session_factory() as session:
        # Full rationale mentions the actual seeded promotion ("베이커리 할인 주간")
        full = await agent.answer(session, STORE, _intent("ORDER", sub_intent="ORDER_RATIONALE"))
        assert "베이커리 할인 주간" in full.answer
        assert any(ev["promotions"] for ev in full.data["evidence"])

        # Carried-over reference_date explains that specific date's option.
        by_ref = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_RATIONALE",
                params={"reference_date": "2025-03-04", "follow_up": "why"},
            ),
        )
        assert "2025-03-04" in by_ref.answer
        assert by_ref.data["option"]["reference_date"] == "2025-03-04"

        # Carried-over base_option + exclude_items explains that excluded plan.
        by_exclude = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_RATIONALE",
                params={
                    "base_option": "two_weeks",
                    "exclude_items": ["종이 냅킨 200매"],
                    "follow_up": "why",
                },
            ),
        )
        assert "2주 전 같은 요일" in by_exclude.answer
        assert "베이커리 할인 주간" in by_exclude.answer
        assert "종이 냅킨 200매" in by_exclude.answer


async def test_order_adjust_reads_active_draft_without_mutating_and_checks_store(app, approval):
    agent = OrderAgent()
    draft = await approval.create_draft(
        store_id=STORE,
        quantities={"P001": 50, "P002": 30},
        created_by="owner-1",
    )
    async with app.state.session_factory() as session:
        # 1. Valid draft in the same store
        with_draft = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_ADJUST",
                params={
                    "active_draft_id": draft.id,
                    "product_name": "브라우니",
                    "quantity_change": -10,
                },
            ),
        )
        assert with_draft.data["has_active_draft"] is True
        assert with_draft.data["current_quantity"] == 30
        assert with_draft.data["proposed_quantity"] == 20
        assert "브라우니" in with_draft.answer
        assert "30개" in with_draft.answer
        assert "-10개" in with_draft.answer
        assert "가운데 발주 화면" in with_draft.answer
        assert "위험 재계산" in with_draft.answer
        assert "직접 수량을 바꾸지 않" in with_draft.answer or "직접 바꾸지 않" in with_draft.answer
        assert with_draft.actions == [
            {
                "type": "open_order_draft",
                "label": "초안에서 수량 수정",
                "draft_order_id": draft.id,
                "product_id": "P002",
            }
        ]

        # Verify the draft in DB was never mutated.
        reloaded = await session.scalar(select(Order).where(Order.id == draft.id))
        assert reloaded is not None
        brownie = next(item for item in reloaded.items if item.product_id == "P002")
        assert brownie.quantity == 30

        # 2. Same draft ID requested from another store -> treated as not found.
        wrong_store = await agent.answer(
            session,
            "S002",
            _intent(
                "ORDER",
                sub_intent="ORDER_ADJUST",
                params={"active_draft_id": draft.id, "product_name": "브라우니"},
            ),
        )
        assert wrong_store.data["has_active_draft"] is False
        assert "먼저" in wrong_store.answer

        # 3. No active draft ID -> prompts to create a draft first.
        no_draft = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_ADJUST",
                params={"product_name": "브라우니", "quantity_change": -10},
            ),
        )
        assert no_draft.data["has_active_draft"] is False
        assert "초안을 만든 뒤" in no_draft.answer
        assert "직접 바꾸지 않" in no_draft.answer


async def test_unused_params_are_recorded_in_ignored_params(app):
    sales_agent = SalesAgent()
    order_agent = OrderAgent()
    async with app.state.session_factory() as session:
        sales_reply = await sales_agent.answer(
            session,
            STORE,
            _intent("SALES_COMPARISON", params={"product_name": "소금빵"}),
        )
        order_reply = await order_agent.answer(
            session,
            STORE,
            _intent("ORDER", sub_intent="ORDER_RECOMMEND", params={"channel": "delivery"}),
        )
    assert any(entry["name"] == "product_name" for entry in sales_reply.ignored_params)
    assert any(entry["name"] == "channel" for entry in order_reply.ignored_params)


async def test_order_rationale_lists_actual_stockout_products_and_blank_exclude_is_safe(app):
    agent = OrderAgent()
    async with app.state.session_factory() as session:
        target = await agent.target_date(session, STORE)
        ref = target - timedelta(days=7)
        await session.execute(
            update(DailyProductSales)
            .where(
                DailyProductSales.store_id == STORE,
                DailyProductSales.biz_date == ref,
                DailyProductSales.product_id == "P005",
            )
            .values(stockout_minutes=45)
        )
        await session.commit()

        rationale = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER", sub_intent="ORDER_RATIONALE", params={"reference_date": ref.isoformat()}
            ),
        )
        assert "소금빵(45분)" in rationale.answer
        assert any(
            item["product_name"] == "소금빵" and item["stockout_minutes"] == 45
            for item in rationale.data["evidence"][0]["stockout_items"]
        )

        blank_exclude = await agent.answer(
            session,
            STORE,
            _intent(
                "order_exclude_item",
                sub_intent="ORDER_EXCLUDE_ITEM",
                params={"base_option": "last_week", "exclude_items": ["", "   "]},
            ),
        )
        assert blank_exclude.actions == []
        assert "제외할 품목을 찾지 못했습니다" in blank_exclude.answer


async def test_production_consumable_product_query_and_at_risk_follow_up(app):
    agent = ProductionAgent()
    async with app.state.session_factory() as session:
        consumable = await agent.answer(
            session, STORE, _intent("PRODUCTION", params={"product_name": "종이 냅킨 200매"})
        )
        at_risk_detail = await agent.answer(
            session, STORE, _intent("PRODUCTION", params={"follow_up": "why"})
        )
    assert consumable.data["product"]["product_name"] == "종이 냅킨 200매"
    assert consumable.data["product"]["at_risk"] is False
    assert "소모품" in consumable.answer
    assert "종이 냅킨 200매" in consumable.answer

    assert "산식" in at_risk_detail.answer
    assert "마들렌" in at_risk_detail.answer
    assert "시간당" in at_risk_detail.answer


async def test_sales_follow_ups_across_channel_trend_ranking_and_daily(app):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        for intent_name, params in [
            ("CHANNEL_ANALYSIS", {"relative_period": "last_week", "channel": "delivery"}),
            ("TREND", {"relative_period": "last_week"}),
            ("RANKING", {"relative_period": "last_week"}),
            ("DAILY_SUMMARY", {"relative_period": "yesterday"}),
            ("DAILY_SUMMARY", {"relative_period": "last_week"}),
        ]:
            first = await agent.answer(session, STORE, _intent(intent_name, params=params))
            follow_up = await agent.answer(
                session, STORE, _intent(intent_name, params={**params, "follow_up": "detail"})
            )
            assert follow_up.answer != first.answer, intent_name
            assert "period" in follow_up.data
            assert "previous_period" in follow_up.data


async def test_sales_comparison_says_when_a_window_is_only_partly_covered(app):
    """The seeded sales start in mid-January, so January is not a full month."""

    agent = SalesAgent()
    async with app.state.session_factory() as session:
        january = await sales.daily_series(session, STORE, date(2025, 1, 1), date(2025, 1, 31))
        partial = await agent.answer(
            session, STORE, _intent("SALES_COMPARISON", params={"relative_period": "last_month"})
        )
        full = await agent.answer(
            session, STORE, _intent("SALES_COMPARISON", params={"relative_period": "this_month"})
        )

    assert 0 < len(january) < 31
    assert partial.data["data_days"] == 28
    assert partial.data["previous_data_days"] == len(january)
    assert f"2025-01-01 ~ 2025-01-31)은 31일 중 {len(january)}일만 데이터가 있습니다" in (
        partial.answer
    )
    assert "증감률은 참고용" in partial.answer

    assert full.data["data_days"] == full.data["previous_data_days"] == 11
    assert "참고용" not in full.answer


async def test_order_proposals_carry_the_source_of_their_quantities(app):
    """A proposal names its recommendation, so the draft keeps it as the risk baseline."""

    agent = OrderAgent()
    async with app.state.session_factory() as session:
        await session.execute(
            update(InventorySnapshot)
            .where(InventorySnapshot.store_id == STORE)
            .values(on_hand_qty=0)
        )
        await session.commit()
        like = await agent.answer(
            session,
            STORE,
            _intent(
                "order_like_reference",
                sub_intent="ORDER_LIKE_REFERENCE",
                params={"reference_date": "2025-03-04"},
            ),
        )
        needed = await agent.answer(
            session, STORE, _intent("ORDER", sub_intent="ORDER_NEEDED_ITEMS")
        )

    assert like.actions[0]["reference_date"] == "2025-03-04"
    assert "option_id" not in like.actions[0]
    assert needed.actions[0]["option_id"] == "option_last_week"


# ── Follow-up differentiation (none / why / detail / proceed) ────────────


@pytest.mark.parametrize(
    ("intent_name", "params", "detail_marker"),
    [
        ("SALES_COMPARISON", {"relative_period": "this_month"}, "채널별 내역"),
        (
            "SALES_COMPARISON",
            {"relative_period": "last_week", "channel": "delivery"},
            "일자별 내역",
        ),
        ("CHANNEL_ANALYSIS", {"relative_period": "last_week", "channel": "delivery"}, "객단가"),
        ("TREND", {"relative_period": "last_week"}, "2025-03-03:"),
        ("RANKING", {"relative_period": "last_week"}, "평균 단가"),
        ("DAILY_SUMMARY", {"relative_period": "yesterday"}, "채널별 내역"),
        ("DAILY_SUMMARY", {"relative_period": "last_week"}, "2025-03-03:"),
    ],
)
async def test_sales_follow_up_modes_produce_four_distinct_answers(
    app, intent_name, params, detail_marker
):
    agent = SalesAgent()
    async with app.state.session_factory() as session:
        replies = {}
        for mode in (None, "why", "detail", "proceed"):
            req_params = {**params, "follow_up": mode} if mode else dict(params)
            replies[mode] = await agent.answer(
                session, STORE, _intent(intent_name, params=req_params)
            )

    answers = [replies[mode].answer for mode in (None, "why", "detail", "proceed")]
    assert len(set(answers)) == 4, (intent_name, answers)
    assert "산식" in replies["why"].answer
    assert "산식" not in replies["detail"].answer
    assert detail_marker in replies["detail"].answer
    assert "진행할 작업이 없습니다" in replies["proceed"].answer
    assert "산식" not in replies["proceed"].answer


async def test_production_follow_up_modes_produce_four_distinct_answers(app):
    agent = ProductionAgent()
    async with app.state.session_factory() as session:
        overall = {}
        for mode in (None, "why", "detail", "proceed"):
            params = {"follow_up": mode} if mode else {}
            overall[mode] = await agent.answer(session, STORE, _intent("PRODUCTION", params=params))

        by_product = {}
        for mode in (None, "why", "detail", "proceed"):
            params = (
                {"product_name": "모닝빵", "follow_up": mode}
                if mode
                else {"product_name": "모닝빵"}
            )
            by_product[mode] = await agent.answer(
                session, STORE, _intent("PRODUCTION", params=params)
            )

    assert len({overall[m].answer for m in (None, "why", "detail", "proceed")}) == 4
    assert "산식" in overall["why"].answer
    assert "산식" not in overall["detail"].answer
    assert "모닝빵" in overall["detail"].answer  # healthy (non-risk) item included in detail
    assert "정상" in overall["detail"].answer
    assert "진행할 작업이 없습니다" in overall["proceed"].answer

    assert len({by_product[m].answer for m in (None, "why", "detail", "proceed")}) == 4
    assert "산식" in by_product["why"].answer
    assert "산식" not in by_product["detail"].answer
    assert "안전재고" in by_product["detail"].answer
    assert "진행할 작업이 없습니다" in by_product["proceed"].answer


async def test_order_rationale_follow_up_modes_produce_four_distinct_answers(app):
    agent = OrderAgent()
    async with app.state.session_factory() as session:
        base_replies = {}
        for mode in (None, "why", "detail", "proceed"):
            params = {"follow_up": mode} if mode else {}
            base_replies[mode] = await agent.answer(
                session, STORE, _intent("ORDER", sub_intent="ORDER_RATIONALE", params=params)
            )

        excluded_detail = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_RATIONALE",
                params={
                    "base_option": "last_week",
                    "exclude_items": ["소금빵"],
                    "follow_up": "detail",
                },
            ),
        )

    assert len({base_replies[m].answer for m in (None, "why", "detail", "proceed")}) == 4
    assert "산식" in base_replies["why"].answer
    assert "산식" not in base_replies["detail"].answer
    assert "모닝빵:" in base_replies["detail"].answer
    assert "단가" in base_replies["detail"].answer
    assert "채팅으로는 주문을 확정하지 않습니다" in base_replies["proceed"].answer

    assert "소금빵:" not in excluded_detail.answer
    assert "소금빵 제외" in excluded_detail.answer
    assert "모닝빵:" in excluded_detail.answer


# ── OrderAgent._confirm_request carry-over ───────────────────────────────


async def test_order_confirm_request_handles_active_draft_statuses(app, approval):
    agent = OrderAgent()
    draft = await approval.create_draft(
        store_id=STORE, quantities={"P001": 40, "P002": 20}, created_by="owner-1"
    )

    async with app.state.session_factory() as session:
        in_draft = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={"active_draft_id": draft.id, "follow_up": "proceed"},
            ),
        )
        wrong_store = await agent.answer(
            session,
            "S002",
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={"active_draft_id": draft.id, "follow_up": "proceed"},
            ),
        )
    assert "채팅으로는 주문을 확정하지 않습니다" in in_draft.answer
    assert "DRAFT" in in_draft.answer
    assert "위험 재계산" in in_draft.answer
    assert in_draft.actions == [
        {
            "type": "open_order_draft",
            "label": "발주 화면에서 초안 열기",
            "draft_order_id": draft.id,
        }
    ]
    assert wrong_store.actions == [{"type": "open_order_options", "label": "추천안 열기"}]

    await approval.check_risk(draft.id)
    async with app.state.session_factory() as session:
        checked = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={"active_draft_id": draft.id, "follow_up": "proceed"},
            ),
        )
    assert "채팅으로는 주문을 확정하지 않습니다" in checked.answer
    assert "위험 재계산이 완료" in checked.answer
    assert checked.actions[0]["type"] == "open_order_draft"
    assert checked.actions[0]["draft_order_id"] == draft.id

    await approval.confirm(draft.id, confirmed_by="owner-1")
    async with app.state.session_factory() as session:
        confirmed = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={"active_draft_id": draft.id, "follow_up": "proceed"},
            ),
        )
    assert "이미 확정된" in confirmed.answer
    assert confirmed.actions[0]["type"] == "open_order_draft"


async def test_order_confirm_request_replays_proposals_without_writing_orders(app):
    agent = OrderAgent()
    async with app.state.session_factory() as session:
        before_count = len((await session.scalars(select(Order))).all())

        by_ref = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={"reference_date": "2025-03-04", "follow_up": "proceed"},
            ),
        )
        by_exclude = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={
                    "base_option": "last_week",
                    "exclude_items": ["햄 치즈 토스트"],
                    "follow_up": "proceed",
                },
            ),
        )
        options = await agent.build_options(session, STORE)
        base = options.find("option_last_week")
        assert base is not None
        by_exclude_all = await agent.answer(
            session,
            STORE,
            _intent(
                "ORDER",
                sub_intent="ORDER_CONFIRM_REQUEST",
                params={
                    "base_option": "last_week",
                    "exclude_items": [item.product_name for item in base.items],
                    "follow_up": "proceed",
                },
            ),
        )
        plain = await agent.answer(
            session, STORE, _intent("ORDER", sub_intent="ORDER_CONFIRM_REQUEST")
        )
        after_count = len((await session.scalars(select(Order))).all())

    assert after_count == before_count
    assert "채팅으로는 주문을 확정하지 않습니다" in by_ref.answer
    assert by_ref.actions[0]["type"] == "create_draft"
    assert by_ref.actions[0]["reference_date"] == "2025-03-04"

    assert "채팅으로는 주문을 확정하지 않습니다" in by_exclude.answer
    assert "햄 치즈 토스트를 뺀" in by_exclude.answer
    assert by_exclude.actions[0]["type"] == "create_draft"
    assert by_exclude.actions[0]["option_id"] == "option_last_week"
    assert "P009" not in by_exclude.actions[0]["quantities"]

    assert by_exclude_all.actions == []
    assert "채팅으로는 주문을 확정하지 않습니다" in by_exclude_all.answer

    assert plain.actions == [{"type": "open_order_options", "label": "추천안 열기"}]


# ── Korean particle (josa) helper ────────────────────────────────────────


def test_josa_selects_particle_by_batchim_and_keeps_fallback_for_non_hangul():
    assert josa("햄 치즈 토스트", "을", "를") == "를"
    assert josa("소금빵", "을", "를") == "을"
    assert josa("'드립 커피'", "은", "는") == "는"
    assert josa("종이 냅킨 200매", "이", "가") == "가"
    assert josa("테이크아웃 컵 50입", "이", "가") == "이"
    assert josa("P001", "을", "를") == "을(를)"
    assert josa("latte", "은", "는") == "은(는)"


async def test_agent_messages_use_natural_particles(app):
    order_agent = OrderAgent()
    prod_agent = ProductionAgent()
    async with app.state.session_factory() as session:
        excl = await order_agent.answer(
            session,
            STORE,
            _intent(
                "order_exclude_item",
                sub_intent="ORDER_EXCLUDE_ITEM",
                params={
                    "base_option": "last_week",
                    "exclude_items": ["햄 치즈 토스트", "드립 커피"],
                },
            ),
        )
        missing = await prod_agent.answer(
            session, STORE, _intent("PRODUCTION", params={"product_name": "드립 커피"})
        )

    assert "햄 치즈 토스트를 뺀" in excl.answer
    assert "을(를)" not in excl.answer
    assert any("'드립 커피'는" in entry["reason"] for entry in excl.ignored_params)
    assert any("'드립 커피'는" in entry["reason"] for entry in missing.ignored_params)
