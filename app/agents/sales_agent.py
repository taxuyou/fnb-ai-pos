"""Sales agent: answers sales questions from the sales fact tables.

Every number in an answer is read from the database. Periods are rolling
windows that end on the latest business date in the data.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import AgentReply, pct_change, signed_pct, won
from app.orchestration.trace import IntentResult
from app.repositories import sales

CHANNEL_LABELS = {"in_store": "매장", "takeout": "포장", "delivery": "배달"}

# relative_period -> (window length in days, label of the current and the previous window)
PERIODS: dict[str, tuple[int, str, str]] = {
    "this_week": (7, "최근 7일", "그 전 7일"),
    "this_month": (28, "최근 28일", "그 전 28일"),
}


class SalesAgent:
    async def answer(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        latest = await sales.latest_biz_date(session, store_id)
        if latest is None:
            return AgentReply("매출 데이터가 없습니다.")
        handlers = {
            "SALES_COMPARISON": self._comparison,
            "CHANNEL_ANALYSIS": self._channel,
            "TREND": self._trend,
            "RANKING": self._ranking,
            "DAILY_SUMMARY": self._daily,
        }
        handler = handlers.get(intent.intent, self._comparison)
        return await handler(session, store_id, latest, intent.params)

    @staticmethod
    def _windows(latest: date, params: dict[str, Any]) -> tuple[date, date, date, date, str, str]:
        days, current_label, previous_label = PERIODS.get(
            str(params.get("relative_period")), PERIODS["this_week"]
        )
        current_start = latest - timedelta(days=days - 1)
        previous_end = current_start - timedelta(days=1)
        previous_start = previous_end - timedelta(days=days - 1)
        return current_start, latest, previous_start, previous_end, current_label, previous_label

    @staticmethod
    async def _promotion_note(session: AsyncSession, start: date, end: date) -> str:
        """One line naming promotions inside ``[start, end]``, or an empty string."""

        events = await sales.promotions_between(session, start, end)
        if not events:
            return ""
        names = ", ".join(
            f"{event.name}({event.start_date:%m-%d}~{event.end_date:%m-%d})" for event in events
        )
        return f"\n참고: 비교 구간에 {names}이 포함되어 평소 수준과 차이가 날 수 있습니다."

    async def _comparison(self, session, store_id, latest, params) -> AgentReply:
        start, end, prev_start, prev_end, label, prev_label = self._windows(latest, params)
        current = await sales.channel_totals(session, store_id, start, end)
        previous = await sales.channel_totals(session, store_id, prev_start, prev_end)
        sales_change = pct_change(current.sales_amount, previous.sales_amount)
        count_change = pct_change(current.order_count, previous.order_count)
        if params.get("metric") == "order_count":
            answer = (
                f"{label} 고객 주문 건수는 {current.order_count:,}건으로 {prev_label}"
                f"({previous.order_count:,}건) 대비 {signed_pct(count_change)}입니다. "
                f"같은 기간 매출은 {won(current.sales_amount)}({signed_pct(sales_change)})입니다."
            )
        else:
            answer = (
                f"{label} 매출은 {won(current.sales_amount)}으로 {prev_label}"
                f"({won(previous.sales_amount)}) 대비 {signed_pct(sales_change)}입니다. "
                f"고객 주문 건수는 {current.order_count:,}건({signed_pct(count_change)})입니다."
            )
        answer += await self._promotion_note(session, prev_start, end)
        return AgentReply(
            answer,
            data={
                "period": {"start": start.isoformat(), "end": end.isoformat()},
                "previous_period": {"start": prev_start.isoformat(), "end": prev_end.isoformat()},
                "sales_amount": current.sales_amount,
                "previous_sales_amount": previous.sales_amount,
                "sales_change_pct": sales_change,
                "order_count": current.order_count,
                "previous_order_count": previous.order_count,
                "order_count_change_pct": count_change,
            },
        )

    async def _channel(self, session, store_id, latest, params) -> AgentReply:
        start, end, prev_start, prev_end, label, prev_label = self._windows(latest, params)
        current = await sales.channel_breakdown(session, store_id, start, end)
        previous = await sales.channel_breakdown(session, store_id, prev_start, prev_end)
        total_orders = sum(totals.order_count for totals in current.values()) or 1
        rows = []
        for channel, name in CHANNEL_LABELS.items():
            now = current.get(channel, sales.Totals(0, 0))
            before = previous.get(channel, sales.Totals(0, 0))
            rows.append(
                {
                    "channel": channel,
                    "label": name,
                    "order_count": now.order_count,
                    "previous_order_count": before.order_count,
                    "order_count_change_pct": pct_change(now.order_count, before.order_count),
                    "sales_amount": now.sales_amount,
                    "share_pct": round(now.order_count / total_orders * 100, 1),
                }
            )
        focus = next((row for row in rows if row["channel"] == params.get("channel")), None)
        lines = []
        if focus:
            lines.append(
                f"{label} {focus['label']} 주문은 {focus['order_count']:,}건으로 {prev_label}"
                f"({focus['previous_order_count']:,}건) 대비 "
                f"{signed_pct(focus['order_count_change_pct'])}입니다."
            )
        else:
            lines.append(f"{label} 채널별 고객 주문 건수입니다 ({prev_label} 대비).")
        for row in rows:
            lines.append(
                f"- {row['label']}: {row['order_count']:,}건 "
                f"({signed_pct(row['order_count_change_pct'])}), 비중 {row['share_pct']}%, "
                f"매출 {won(row['sales_amount'])}"
            )
        note = await self._promotion_note(session, prev_start, end)
        return AgentReply("\n".join(lines) + note, data={"channels": rows})

    async def _trend(self, session, store_id, latest, params) -> AgentReply:
        series = await sales.daily_series(session, store_id, latest - timedelta(days=13), latest)
        if len(series) < 2:
            return AgentReply("추이를 볼 만큼 데이터가 쌓이지 않았습니다.")
        by_count = params.get("metric") == "order_count"
        values = [(t.order_count if by_count else t.sales_amount) for _, t in series]
        half = len(values) // 2
        earlier = sum(values[:half]) / half
        later = sum(values[half:]) / (len(values) - half)
        change = pct_change(later, earlier)
        direction = (
            "비슷한 수준"
            if change is None or abs(change) < 2
            else ("증가" if change > 0 else "감소")
        )
        unit = "건" if by_count else "원"
        name = "고객 주문 건수" if by_count else "매출"
        peak_day = series[values.index(max(values))][0]
        answer = (
            f"최근 14일 {name} 추이입니다. 앞 7일 하루 평균 {earlier:,.0f}{unit}, "
            f"뒤 7일 하루 평균 {later:,.0f}{unit}으로 {signed_pct(change)} {direction}입니다. "
            f"가장 높은 날은 {peak_day.isoformat()}입니다."
        )
        answer += await self._promotion_note(session, series[0][0], series[-1][0])
        return AgentReply(
            answer,
            data={
                "metric": "order_count" if by_count else "sales",
                "series": [
                    {
                        "date": day.isoformat(),
                        "order_count": t.order_count,
                        "sales_amount": t.sales_amount,
                    }
                    for day, t in series
                ],
                "change_pct": change,
            },
        )

    async def _ranking(self, session, store_id, latest, _params) -> AgentReply:
        top = await sales.top_products(session, store_id, latest - timedelta(days=6), latest)
        if not top:
            return AgentReply("판매 순위를 낼 데이터가 없습니다.")
        lines = ["최근 7일 판매 수량 상위 품목입니다."]
        for rank, (name, quantity, amount) in enumerate(top, start=1):
            lines.append(f"{rank}. {name}: {quantity:,}개 · {won(amount)}")
        return AgentReply(
            "\n".join(lines),
            data={"top": [{"name": n, "quantity": q, "sales_amount": a} for n, q, a in top]},
        )

    async def _daily(self, session, store_id, latest, _params) -> AgentReply:
        today = await sales.channel_totals(session, store_id, latest, latest)
        week_ago = latest - timedelta(days=7)
        before = await sales.channel_totals(session, store_id, week_ago, week_ago)
        change = pct_change(today.sales_amount, before.sales_amount)
        return AgentReply(
            f"가장 최근 영업일({latest.isoformat()}) 매출은 {won(today.sales_amount)}, "
            f"고객 주문 {today.order_count:,}건입니다. 1주 전 같은 요일 대비 {signed_pct(change)}입니다.",
            data={
                "biz_date": latest.isoformat(),
                "sales_amount": today.sales_amount,
                "order_count": today.order_count,
                "change_vs_last_week_pct": change,
            },
        )
