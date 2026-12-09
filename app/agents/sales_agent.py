"""Sales agent: answers sales questions from the sales fact tables.

Every number in an answer is read from the database. Relative periods are
resolved consistently against the store's latest business date via
``app.agents.periods``.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import (
    AgentReply,
    collect_unused_params,
    ignored_param,
    josa,
    pct_change,
    resolve_follow_up,
    signed_pct,
    won,
)
from app.agents.periods import VALID_RELATIVE_PERIODS, DateRange, ResolvedPeriod, resolve_period
from app.orchestration.trace import IntentResult
from app.repositories import sales

CHANNEL_LABELS = {"in_store": "매장", "takeout": "포장", "delivery": "배달"}
VALID_METRICS = frozenset({"sales", "order_count", "avg_ticket"})


def _avg_ticket(totals: sales.Totals) -> float | None:
    """Average sales per customer order, or ``None`` when there are no orders."""

    if totals.order_count <= 0:
        return None
    return round(totals.sales_amount / totals.order_count, 1)


def _format_ticket(value: float | None) -> str:
    return "계산 불가" if value is None else won(value)


def _ticket_change(current: float | None, previous: float | None) -> float | None:
    if current is None or previous is None:
        return None
    return pct_change(current, previous)


class SalesAgent:
    async def answer(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        latest = await sales.latest_biz_date(session, store_id)
        if latest is None:
            return AgentReply("매출 데이터가 없습니다.", data={"status": "no-data"})
        handlers = {
            "SALES_COMPARISON": self._comparison,
            "CHANNEL_ANALYSIS": self._channel,
            "TREND": self._trend,
            "RANKING": self._ranking,
            "DAILY_SUMMARY": self._daily,
        }
        handler = handlers.get(intent.intent, self._comparison)
        return await handler(session, store_id, latest, intent.params)

    # ── shared parameter resolution ──────────────────────────────────────

    @staticmethod
    def _resolve_period(
        latest: date,
        params: dict[str, Any],
        ignored: list[dict[str, Any]],
        *,
        default_key: str | None = None,
    ) -> ResolvedPeriod:
        raw = params.get("relative_period")
        if raw is None or raw == "":
            return resolve_period(latest, default_key)
        key = str(raw)
        if key in VALID_RELATIVE_PERIODS:
            return resolve_period(latest, key)
        fallback = resolve_period(latest, default_key)
        ignored.append(
            ignored_param(
                "relative_period",
                raw,
                f"지원하지 않는 기간({raw})이라 {fallback.label} 기준으로 조회했습니다",
            )
        )
        return fallback

    @staticmethod
    def _resolve_channel(params: dict[str, Any], ignored: list[dict[str, Any]]) -> str | None:
        raw = params.get("channel")
        if raw is None or raw == "":
            return None
        key = str(raw)
        if key in CHANNEL_LABELS:
            return key
        ignored.append(
            ignored_param(
                "channel",
                raw,
                f"알 수 없는 채널({raw})이라 전체 채널로 조회했습니다",
            )
        )
        return None

    @staticmethod
    def _resolve_metric(
        params: dict[str, Any],
        ignored: list[dict[str, Any]],
        allowed: frozenset[str] = VALID_METRICS,
        *,
        fallback_label: str = "기본 지표",
    ) -> str | None:
        raw = params.get("metric")
        if raw is None or raw == "":
            return None
        key = str(raw)
        if key in allowed:
            return key
        ignored.append(
            ignored_param(
                "metric",
                raw,
                f"지표({raw})는 이 조회에서 지원하지 않아 {fallback_label} 기준으로 조회했습니다",
            )
        )
        return None

    @staticmethod
    async def _promotion_note(session: AsyncSession, *ranges: DateRange) -> str:
        """One line naming promotions overlapping any of ``ranges``, or an empty string."""

        seen: dict[int, Any] = {}
        for span in ranges:
            for event in await sales.promotions_between(session, span.start, span.end):
                seen[event.id] = event
        if not seen:
            return ""
        events = sorted(seen.values(), key=lambda event: (event.start_date, event.id))
        names = ", ".join(
            f"{event.name}({DateRange(event.start_date, event.end_date).format()})"
            for event in events
        )
        return f"\n참고: 해당 구간에 {names}이 포함되어 평소 수준과 차이가 날 수 있습니다."

    @staticmethod
    async def _coverage_note(
        session: AsyncSession,
        store_id: str,
        period: ResolvedPeriod,
        data: dict[str, Any],
        channel: str | None = None,
    ) -> str:
        """Say so when a window has fewer days of data than its length.

        A total over 24 of 31 days compared with a total over 28 days is not a
        like-for-like change, so the answer must not present it as one.
        """

        gaps = []
        for key, label, span in (
            ("data_days", period.label, period.current),
            ("previous_data_days", period.previous_label, period.previous),
        ):
            series = await sales.daily_series(
                session, store_id, span.start, span.end, channel=channel
            )
            data[key] = len(series)
            if len(series) < span.days:
                gaps.append(f"{label}({span.format()})은 {span.days}일 중 {len(series)}일")
        if not gaps:
            return ""
        return (
            f"\n참고: {', '.join(gaps)}만 데이터가 있습니다. "
            "기간 길이가 달라 증감률은 참고용입니다."
        )

    # ── handlers ─────────────────────────────────────────────────────────

    async def _comparison(
        self, session: AsyncSession, store_id: str, latest: date, params: dict[str, Any]
    ) -> AgentReply:
        ignored: list[dict[str, Any]] = []
        period = self._resolve_period(latest, params, ignored)
        channel = self._resolve_channel(params, ignored)
        metric = self._resolve_metric(params, ignored, VALID_METRICS, fallback_label="매출")
        follow_up = resolve_follow_up(params, ignored)
        ignored.extend(
            collect_unused_params(params, {"relative_period", "metric", "channel", "follow_up"})
        )

        current = await sales.channel_totals(
            session, store_id, period.current.start, period.current.end, channel=channel
        )
        previous = await sales.channel_totals(
            session, store_id, period.previous.start, period.previous.end, channel=channel
        )
        sales_change = pct_change(current.sales_amount, previous.sales_amount)
        count_change = pct_change(current.order_count, previous.order_count)
        cur_ticket = _avg_ticket(current)
        prev_ticket = _avg_ticket(previous)
        ticket_change = _ticket_change(cur_ticket, prev_ticket)

        scope = f"{CHANNEL_LABELS[channel]} " if channel else ""
        cur_range = period.current.format()
        prev_range = period.previous.format()
        note = await self._promotion_note(session, period.current, period.previous)

        data: dict[str, Any] = {
            "period": period.current.as_dict(),
            "previous_period": period.previous.as_dict(),
            "metric": metric or "sales",
            "sales_amount": current.sales_amount,
            "previous_sales_amount": previous.sales_amount,
            "sales_change_pct": sales_change,
            "order_count": current.order_count,
            "previous_order_count": previous.order_count,
            "order_count_change_pct": count_change,
            "avg_ticket": cur_ticket,
            "previous_avg_ticket": prev_ticket,
            "avg_ticket_change_pct": ticket_change,
        }
        if channel:
            data["channel"] = channel
        note += await self._coverage_note(session, store_id, period, data, channel)

        if follow_up == "proceed":
            return AgentReply(
                "매출 비교는 조회 결과라 바로 진행할 작업이 없습니다. "
                "기간이나 채널을 바꿔 다시 묻거나 '추천 주문 보여줘'로 발주안을 확인해 보세요.",
                data=data,
                ignored_params=ignored,
            )

        if follow_up == "why":
            answer = self._comparison_why(
                period,
                channel,
                metric,
                current,
                previous,
                sales_change,
                count_change,
                cur_ticket,
                prev_ticket,
                ticket_change,
            )
            return AgentReply(answer + note, data=data, ignored_params=ignored)

        if follow_up == "detail":
            answer = await self._comparison_detail(session, store_id, period, channel)
            return AgentReply(answer + note, data=data, ignored_params=ignored)

        if metric == "avg_ticket":
            if cur_ticket is None:
                answer = (
                    f"{scope}{period.label}({cur_range}) 고객 주문 건수가 0건이라 객단가를 "
                    f"계산할 수 없습니다 (비교: {period.previous_label} {prev_range}, "
                    f"{_format_ticket(prev_ticket)})."
                )
            else:
                answer = (
                    f"{scope}{period.label}({cur_range}) 객단가는 {won(cur_ticket)}으로 "
                    f"{period.previous_label}({prev_range}, {_format_ticket(prev_ticket)}) 대비 "
                    f"{signed_pct(ticket_change)}입니다. "
                    f"같은 기간 매출은 {won(current.sales_amount)}, "
                    f"고객 주문 건수는 {current.order_count:,}건입니다."
                )
        elif metric == "order_count":
            answer = (
                f"{scope}{period.label}({cur_range}) 고객 주문 건수는 {current.order_count:,}건으로 "
                f"{period.previous_label}({prev_range}, {previous.order_count:,}건) 대비 "
                f"{signed_pct(count_change)}입니다. "
                f"같은 기간 매출은 {won(current.sales_amount)}({signed_pct(sales_change)})입니다."
            )
        else:
            answer = (
                f"{scope}{period.label}({cur_range}) 매출은 {won(current.sales_amount)}으로 "
                f"{period.previous_label}({prev_range}, {won(previous.sales_amount)}) 대비 "
                f"{signed_pct(sales_change)}입니다. "
                f"고객 주문 건수는 {current.order_count:,}건({signed_pct(count_change)})입니다."
            )

        return AgentReply(answer + note, data=data, ignored_params=ignored)

    @staticmethod
    def _comparison_why(
        period: ResolvedPeriod,
        channel: str | None,
        metric: str | None,
        current: sales.Totals,
        previous: sales.Totals,
        sales_change: float | None,
        count_change: float | None,
        cur_ticket: float | None,
        prev_ticket: float | None,
        ticket_change: float | None,
    ) -> str:
        scope = f"{CHANNEL_LABELS[channel]} " if channel else "전체 채널 "
        lines = [
            f"{scope}비교 계산 근거입니다.",
            f"- 조회 구간: {period.label} ({period.current.format()})",
            f"- 비교 구간: {period.previous_label} ({period.previous.format()})",
        ]
        if metric == "avg_ticket":
            lines.append(
                f"- 산식: 객단가 = 매출 ÷ 주문 건수 "
                f"(조회 {won(current.sales_amount)} ÷ {current.order_count:,}건 = "
                f"{_format_ticket(cur_ticket)}, 비교 {won(previous.sales_amount)} ÷ "
                f"{previous.order_count:,}건 = {_format_ticket(prev_ticket)}, "
                f"증감 {signed_pct(ticket_change)})"
            )
        else:
            lines.append(
                f"- 산식: 증감률 = (조회 구간 - 비교 구간) ÷ 비교 구간 × 100 "
                f"(매출 {won(current.sales_amount)} vs {won(previous.sales_amount)} -> "
                f"{signed_pct(sales_change)}, "
                f"주문 {current.order_count:,}건 vs {previous.order_count:,}건 -> "
                f"{signed_pct(count_change)})"
            )
        return "\n".join(lines)

    @staticmethod
    async def _comparison_detail(
        session: AsyncSession,
        store_id: str,
        period: ResolvedPeriod,
        channel: str | None,
    ) -> str:
        scope = f"{CHANNEL_LABELS[channel]} " if channel else ""
        lines = [f"{scope}{period.label}({period.current.format()}) 상세 내역입니다."]
        if channel is None:
            breakdown = await sales.channel_breakdown(
                session, store_id, period.current.start, period.current.end
            )
            total_sales = sum(t.sales_amount for t in breakdown.values())
            lines.append("- 채널별 내역:")
            for ch, name in CHANNEL_LABELS.items():
                row = breakdown.get(ch, sales.Totals(0, 0))
                share = round(row.sales_amount / total_sales * 100, 1) if total_sales > 0 else 0.0
                lines.append(
                    f"  · {name}: 매출 {won(row.sales_amount)} (매출 비중 {share}%), "
                    f"주문 {row.order_count:,}건, 객단가 {_format_ticket(_avg_ticket(row))}"
                )
        series = await sales.daily_series(
            session, store_id, period.current.start, period.current.end, channel=channel
        )
        if series:
            shown = series[-7:]
            suffix = (
                f" (최근 {len(shown)}일)" if len(series) > len(shown) else f" ({len(series)}일)"
            )
            lines.append(f"- 일자별 내역{suffix}:")
            for day, totals in shown:
                lines.append(
                    f"  · {day.isoformat()}: 매출 {won(totals.sales_amount)}, "
                    f"주문 {totals.order_count:,}건, 객단가 {_format_ticket(_avg_ticket(totals))}"
                )
        return "\n".join(lines)

    async def _channel(
        self, session: AsyncSession, store_id: str, latest: date, params: dict[str, Any]
    ) -> AgentReply:
        ignored: list[dict[str, Any]] = []
        period = self._resolve_period(latest, params, ignored)
        focus_channel = self._resolve_channel(params, ignored)
        metric = self._resolve_metric(params, ignored, VALID_METRICS, fallback_label="주문 건수")
        follow_up = resolve_follow_up(params, ignored)
        ignored.extend(
            collect_unused_params(params, {"relative_period", "metric", "channel", "follow_up"})
        )

        current = await sales.channel_breakdown(
            session, store_id, period.current.start, period.current.end
        )
        previous = await sales.channel_breakdown(
            session, store_id, period.previous.start, period.previous.end
        )
        total_orders = sum(totals.order_count for totals in current.values())
        total_sales = sum(totals.sales_amount for totals in current.values())
        prev_total_orders = sum(totals.order_count for totals in previous.values())
        prev_total_sales = sum(totals.sales_amount for totals in previous.values())

        rows: list[dict[str, Any]] = []
        for ch, name in CHANNEL_LABELS.items():
            now = current.get(ch, sales.Totals(0, 0))
            before = previous.get(ch, sales.Totals(0, 0))
            cur_ticket = _avg_ticket(now)
            prev_ticket = _avg_ticket(before)
            rows.append(
                {
                    "channel": ch,
                    "label": name,
                    "order_count": now.order_count,
                    "previous_order_count": before.order_count,
                    "order_count_change_pct": pct_change(now.order_count, before.order_count),
                    "share_pct": round(now.order_count / total_orders * 100, 1)
                    if total_orders > 0
                    else 0.0,
                    "sales_amount": now.sales_amount,
                    "previous_sales_amount": before.sales_amount,
                    "sales_change_pct": pct_change(now.sales_amount, before.sales_amount),
                    "sales_share_pct": round(now.sales_amount / total_sales * 100, 1)
                    if total_sales > 0
                    else 0.0,
                    "avg_ticket": cur_ticket,
                    "previous_avg_ticket": prev_ticket,
                    "avg_ticket_change_pct": _ticket_change(cur_ticket, prev_ticket),
                }
            )

        focus = next((row for row in rows if row["channel"] == focus_channel), None)
        ordered_rows = (
            [focus, *[row for row in rows if row["channel"] != focus_channel]]
            if focus is not None
            else rows
        )
        cur_range = period.current.format()
        prev_range = period.previous.format()
        note = await self._promotion_note(session, period.current, period.previous)

        data: dict[str, Any] = {
            "period": period.current.as_dict(),
            "previous_period": period.previous.as_dict(),
            "metric": metric or "order_count",
            "channels": rows,
        }
        if focus_channel:
            data["channel"] = focus_channel
        note += await self._coverage_note(session, store_id, period, data)

        if follow_up == "proceed":
            return AgentReply(
                "채널별 분석은 조회 결과라 바로 진행할 작업이 없습니다. "
                "다른 채널이나 기간으로 다시 묻거나 '추천 주문 보여줘'로 발주안을 확인해 보세요.",
                data=data,
                ignored_params=ignored,
            )

        if follow_up == "why":
            lines = [
                f"채널별 집계 계산 근거입니다 (조회: {period.label} {cur_range} / "
                f"비교: {period.previous_label} {prev_range}).",
                f"- 산식: 매출 비중 = 채널 매출 ÷ 전체 매출({won(total_sales)}) × 100, "
                f"건수 비중 = 채널 주문 ÷ 전체 주문({total_orders:,}건) × 100, "
                f"증감률 = (조회 - 비교) ÷ 비교 × 100",
            ]
            if focus is not None:
                lines.append(
                    f"- {focus['label']} 기준 수치: 매출 {won(focus['sales_amount'])} "
                    f"(비교 {won(focus['previous_sales_amount'])}, "
                    f"{signed_pct(focus['sales_change_pct'])}, 매출 비중 {focus['sales_share_pct']}%) · "
                    f"주문 {focus['order_count']:,}건 (비교 {focus['previous_order_count']:,}건, "
                    f"{signed_pct(focus['order_count_change_pct'])}, 건수 비중 {focus['share_pct']}%)"
                )
            else:
                lines.append(
                    f"- 전체 합계: 조회 매출 {won(total_sales)} · 주문 {total_orders:,}건 / "
                    f"비교 매출 {won(prev_total_sales)} · 주문 {prev_total_orders:,}건"
                )
            return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

        if follow_up == "detail":
            lines = [
                f"{period.label}({cur_range}) 채널별 상세 내역입니다 "
                f"(비교: {period.previous_label} {prev_range})."
            ]
            for row in ordered_rows:
                lines.append(
                    f"- {row['label']}: 매출 {won(row['sales_amount'])} "
                    f"(비교 {won(row['previous_sales_amount'])}, "
                    f"{signed_pct(row['sales_change_pct'])}, 매출 비중 {row['sales_share_pct']}%) · "
                    f"주문 {row['order_count']:,}건 (비교 {row['previous_order_count']:,}건, "
                    f"{signed_pct(row['order_count_change_pct'])}, 건수 비중 {row['share_pct']}%) · "
                    f"객단가 {_format_ticket(row['avg_ticket'])} "
                    f"(비교 {_format_ticket(row['previous_avg_ticket'])})"
                )
            if focus_channel:
                series = await sales.daily_series(
                    session,
                    store_id,
                    period.current.start,
                    period.current.end,
                    channel=focus_channel,
                )
                if series:
                    shown = series[-7:]
                    lines.append(
                        f"- {CHANNEL_LABELS[focus_channel]} 일자별 내역 (최근 {len(shown)}일):"
                    )
                    for day, totals in shown:
                        lines.append(
                            f"  · {day.isoformat()}: 매출 {won(totals.sales_amount)}, "
                            f"주문 {totals.order_count:,}건"
                        )
            return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

        lines = []
        if metric == "sales":
            if focus:
                lines.append(
                    f"{period.label}({cur_range}) {focus['label']} 매출은 "
                    f"{won(focus['sales_amount'])}으로 {period.previous_label}({prev_range}, "
                    f"{won(focus['previous_sales_amount'])}) 대비 "
                    f"{signed_pct(focus['sales_change_pct'])}이며, "
                    f"전체 매출 비중은 {focus['sales_share_pct']}%입니다."
                )
            else:
                lines.append(
                    f"{period.label}({cur_range}) 채널별 매출 현황입니다 "
                    f"(비교: {period.previous_label} {prev_range})."
                )
            for row in ordered_rows:
                lines.append(
                    f"- {row['label']}: {won(row['sales_amount'])} "
                    f"({signed_pct(row['sales_change_pct'])}), "
                    f"매출 비중 {row['sales_share_pct']}%, 주문 {row['order_count']:,}건"
                )
        elif metric == "avg_ticket":
            if focus:
                lines.append(
                    f"{period.label}({cur_range}) {focus['label']} 객단가는 "
                    f"{_format_ticket(focus['avg_ticket'])}으로 "
                    f"{period.previous_label}({prev_range}, "
                    f"{_format_ticket(focus['previous_avg_ticket'])}) 대비 "
                    f"{signed_pct(focus['avg_ticket_change_pct'])}입니다."
                )
            else:
                lines.append(
                    f"{period.label}({cur_range}) 채널별 객단가 현황입니다 "
                    f"(비교: {period.previous_label} {prev_range})."
                )
            for row in ordered_rows:
                lines.append(
                    f"- {row['label']}: 객단가 {_format_ticket(row['avg_ticket'])} "
                    f"({signed_pct(row['avg_ticket_change_pct'])}), "
                    f"매출 {won(row['sales_amount'])}, 주문 {row['order_count']:,}건"
                )
        else:
            if focus:
                lines.append(
                    f"{period.label}({cur_range}) {focus['label']} 주문은 "
                    f"{focus['order_count']:,}건으로 {period.previous_label}({prev_range}, "
                    f"{focus['previous_order_count']:,}건) 대비 "
                    f"{signed_pct(focus['order_count_change_pct'])}입니다 "
                    f"(매출 {won(focus['sales_amount'])}, "
                    f"{signed_pct(focus['sales_change_pct'])}, "
                    f"매출 비중 {focus['sales_share_pct']}%)."
                )
            else:
                lines.append(
                    f"{period.label}({cur_range}) 채널별 고객 주문 건수입니다 "
                    f"(비교: {period.previous_label} {prev_range})."
                )
            for row in ordered_rows:
                lines.append(
                    f"- {row['label']}: {row['order_count']:,}건 "
                    f"({signed_pct(row['order_count_change_pct'])}), 비중 {row['share_pct']}%, "
                    f"매출 {won(row['sales_amount'])} ({signed_pct(row['sales_change_pct'])}, "
                    f"매출 비중 {row['sales_share_pct']}%)"
                )

        return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

    async def _trend(
        self, session: AsyncSession, store_id: str, latest: date, params: dict[str, Any]
    ) -> AgentReply:
        ignored: list[dict[str, Any]] = []
        period = self._resolve_period(latest, params, ignored)
        channel = self._resolve_channel(params, ignored)
        metric = self._resolve_metric(params, ignored, VALID_METRICS, fallback_label="매출")
        follow_up = resolve_follow_up(params, ignored)
        ignored.extend(
            collect_unused_params(params, {"relative_period", "metric", "channel", "follow_up"})
        )

        # A 1-day range cannot show a trend; widen explicitly and report it.
        if period.current.days < 2:
            original = period
            period = resolve_period(latest, None)
            ignored.append(
                ignored_param(
                    "relative_period",
                    params.get("relative_period") or original.key,
                    f"{original.label}({original.current.format()})은 하루뿐이라 추이를 볼 수 없어 "
                    f"{period.label}({period.current.format()})으로 넓혀 조회했습니다",
                )
            )

        series = await sales.daily_series(
            session, store_id, period.current.start, period.current.end, channel=channel
        )
        expected_days = period.current.days
        actual_days = len(series)
        cur_range = period.current.format()
        scope = f"{CHANNEL_LABELS[channel]} " if channel else ""

        base_data: dict[str, Any] = {
            "period": period.current.as_dict(),
            "previous_period": period.previous.as_dict(),
            "expected_days": expected_days,
            "actual_days": actual_days,
            "metric": metric or "sales",
            "series": [
                {
                    "date": day.isoformat(),
                    "order_count": totals.order_count,
                    "sales_amount": totals.sales_amount,
                    "avg_ticket": _avg_ticket(totals),
                }
                for day, totals in series
            ],
        }
        if channel:
            base_data["channel"] = channel

        if follow_up == "proceed":
            return AgentReply(
                "추이 분석은 조회 결과라 바로 진행할 작업이 없습니다. "
                "기간이나 지표(매출·주문 건수·객단가)를 바꿔 다시 묻거나 "
                "'추천 주문 보여줘'로 발주안을 확인해 보세요.",
                data={**base_data, "change_pct": None} if actual_days < 2 else base_data,
                ignored_params=ignored,
            )

        if actual_days < 2:
            if follow_up == "why":
                answer = (
                    f"{scope}{period.label}({cur_range}) 추이 계산 근거입니다.\n"
                    "- 산식: 추이는 데이터 있는 날이 최소 2일 이상일 때 앞·뒤 구간 평균 변화율로 계산합니다.\n"
                    f"- 현재 조회 구간({expected_days}일)에 데이터가 {actual_days}일뿐이라 계산할 수 없습니다."
                )
            elif follow_up == "detail":
                lines = [
                    f"{scope}{period.label}({cur_range}) 일자별 상세 내역입니다 "
                    f"(데이터 {actual_days}/{expected_days}일)."
                ]
                for day, totals in series:
                    lines.append(
                        f"- {day.isoformat()}: 매출 {won(totals.sales_amount)}, "
                        f"주문 {totals.order_count:,}건"
                    )
                if not series:
                    lines.append("- 집계된 일자 데이터가 없습니다.")
                answer = "\n".join(lines)
            else:
                answer = (
                    f"{scope}{period.label}({cur_range}) 조회 구간({expected_days}일) 중 "
                    f"데이터가 있는 날이 {actual_days}일뿐이라 추이를 계산할 수 없습니다."
                )
            return AgentReply(
                answer,
                data={**base_data, "change_pct": None},
                ignored_params=ignored,
            )

        half = actual_days // 2
        later_len = actual_days - half
        earlier_slice = series[:half]
        later_slice = series[half:]

        if metric == "order_count":
            values = [float(totals.order_count) for _, totals in series]
            earlier_val: float | None = sum(values[:half]) / half
            later_val: float | None = sum(values[half:]) / later_len
            change = pct_change(later_val, earlier_val)
            unit = "건"
            name = "고객 주문 건수"
            peak_idx = values.index(max(values))
            peak_day = series[peak_idx][0]
            earlier_str = f"{earlier_val:,.1f}{unit}"
            later_str = f"{later_val:,.1f}{unit}"
        elif metric == "avg_ticket":
            e_orders = sum(t.order_count for _, t in earlier_slice)
            l_orders = sum(t.order_count for _, t in later_slice)
            earlier_val = (
                round(sum(t.sales_amount for _, t in earlier_slice) / e_orders, 1)
                if e_orders > 0
                else None
            )
            later_val = (
                round(sum(t.sales_amount for _, t in later_slice) / l_orders, 1)
                if l_orders > 0
                else None
            )
            change = _ticket_change(later_val, earlier_val)
            unit = "원"
            name = "객단가"
            day_tickets = [(_avg_ticket(t) or 0.0) for _, t in series]
            peak_day = series[day_tickets.index(max(day_tickets))][0]
            earlier_str = _format_ticket(earlier_val)
            later_str = _format_ticket(later_val)
        else:
            values = [float(totals.sales_amount) for _, totals in series]
            earlier_val = sum(values[:half]) / half
            later_val = sum(values[half:]) / later_len
            change = pct_change(later_val, earlier_val)
            unit = "원"
            name = "매출"
            peak_idx = values.index(max(values))
            peak_day = series[peak_idx][0]
            earlier_str = won(earlier_val)
            later_str = won(later_val)

        direction = (
            "비슷한 수준"
            if change is None or abs(change) < 2
            else ("증가" if change > 0 else "감소")
        )
        note = await self._promotion_note(session, period.current)
        data = {
            **base_data,
            "earlier_days": half,
            "later_days": later_len,
            "change_pct": change,
        }

        if follow_up == "why":
            earlier_span = DateRange(earlier_slice[0][0], earlier_slice[-1][0]).format()
            later_span = DateRange(later_slice[0][0], later_slice[-1][0]).format()
            lines = [
                f"{scope}{period.label}({cur_range}) {name} 추이 계산 근거입니다.",
                f"- 조회 구간: {cur_range} (구간 {expected_days}일 중 데이터 {actual_days}일)",
                f"- 산식: 앞 {half}일({earlier_span}) 평균과 뒤 {later_len}일({later_span}) 평균을 "
                "비교해 변화율 = (뒤 구간 평균 - 앞 구간 평균) ÷ 앞 구간 평균 × 100",
                f"- 기준 수치: 앞 {half}일 평균 {earlier_str}, 뒤 {later_len}일 평균 {later_str} "
                f"-> {signed_pct(change)} ({direction}, 최고일 {peak_day.isoformat()})",
            ]
            return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

        if follow_up == "detail":
            lines = [
                f"{scope}{period.label}({cur_range}) 일자별 {name} 상세 내역입니다 "
                f"(데이터 {actual_days}/{expected_days}일)."
            ]
            for day, totals in series:
                lines.append(
                    f"- {day.isoformat()}: 매출 {won(totals.sales_amount)}, "
                    f"주문 {totals.order_count:,}건, 객단가 {_format_ticket(_avg_ticket(totals))}"
                )
            return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

        coverage = (
            f" (조회 {expected_days}일 중 데이터 {actual_days}일 기준)"
            if actual_days < expected_days
            else ""
        )
        answer = (
            f"{scope}{period.label}({cur_range}) {name} 추이입니다{coverage}. "
            f"앞 {half}일 하루 평균 {earlier_str}, "
            f"뒤 {later_len}일 하루 평균 {later_str}으로 {signed_pct(change)} {direction}입니다. "
            f"가장 높은 날은 {peak_day.isoformat()}입니다."
        )
        return AgentReply(answer + note, data=data, ignored_params=ignored)

    async def _ranking(
        self, session: AsyncSession, store_id: str, latest: date, params: dict[str, Any]
    ) -> AgentReply:
        ignored: list[dict[str, Any]] = []
        period = self._resolve_period(latest, params, ignored)
        metric = self._resolve_metric(
            params,
            ignored,
            frozenset({"sales", "order_count"}),
            fallback_label="판매 수량",
        )
        follow_up = resolve_follow_up(params, ignored)
        ignored.extend(
            collect_unused_params(
                params,
                {"relative_period", "metric", "follow_up"},
                reasons={
                    "channel": "품목별 판매 순위는 채널 구분이 없어 전체 채널 기준으로 조회했습니다",
                },
            )
        )

        order_by = "sales" if metric == "sales" else "quantity"
        top = await sales.top_products(
            session, store_id, period.current.start, period.current.end, order_by=order_by
        )
        cur_range = period.current.format()
        data = {
            "period": period.current.as_dict(),
            "previous_period": period.previous.as_dict(),
            "order_by": order_by,
            "top": [{"name": n, "quantity": q, "sales_amount": a} for n, q, a in top],
        }

        if follow_up == "proceed":
            return AgentReply(
                "인기 품목 순위는 조회 결과라 바로 진행할 작업이 없습니다. "
                "기간을 바꿔 다시 묻거나 '발주 필요한 품목만 알려줘'로 발주 대상을 확인해 보세요.",
                data=data,
                ignored_params=ignored,
            )

        if not top:
            return AgentReply(
                f"{period.label}({cur_range})에 판매 순위를 낼 데이터가 없습니다.",
                data=data,
                ignored_params=ignored,
            )

        criterion = "매출액" if order_by == "sales" else "판매 수량"
        top_qty = sum(q for _, q, _ in top) or 1
        top_sales = sum(a for _, _, a in top) or 1

        if follow_up == "why":
            first_name, first_qty, first_amt = top[0]
            lines = [
                f"{period.label}({cur_range}) 인기 품목 순위 계산 근거입니다.",
                f"- 조회 구간: {cur_range} (전체 채널 품목별 일매출 합산)",
                f"- 산식: 기간 합계 {criterion}{josa(criterion, '을', '를')} 내림차순 정렬해 "
                f"상위 {len(top)}개 품목 선정",
                f"- 기준 수치: 1위 {first_name}({first_qty:,}개 · {won(first_amt)}), "
                f"상위 {len(top)}개 합계 {top_qty:,}개 · {won(top_sales)}",
            ]
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        if follow_up == "detail":
            lines = [f"{period.label}({cur_range}) 상위 품목 상세 내역입니다 ({criterion} 기준)."]
            for rank, (name, quantity, amount) in enumerate(top, start=1):
                unit_avg = won(amount / quantity) if quantity > 0 else "계산 불가"
                qty_share = round(quantity / top_qty * 100, 1)
                sales_share = round(amount / top_sales * 100, 1)
                lines.append(
                    f"{rank}. {name}: {quantity:,}개 · {won(amount)} "
                    f"(평균 단가 {unit_avg}, 상위 {len(top)}개 내 수량 {qty_share}% · 매출 {sales_share}%)"
                )
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        lines = [f"{period.label}({cur_range}) {criterion} 상위 품목입니다."]
        for rank, (name, quantity, amount) in enumerate(top, start=1):
            lines.append(f"{rank}. {name}: {quantity:,}개 · {won(amount)}")
        return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

    async def _daily(
        self, session: AsyncSession, store_id: str, latest: date, params: dict[str, Any]
    ) -> AgentReply:
        ignored: list[dict[str, Any]] = []
        # Default for a daily summary is the latest business day ("today"),
        # while explicit multi-day periods return period totals plus daily averages.
        period = self._resolve_period(latest, params, ignored, default_key="today")
        channel = self._resolve_channel(params, ignored)
        metric = self._resolve_metric(params, ignored, VALID_METRICS, fallback_label="매출")
        follow_up = resolve_follow_up(params, ignored)
        ignored.extend(
            collect_unused_params(params, {"relative_period", "metric", "channel", "follow_up"})
        )

        current = await sales.channel_totals(
            session, store_id, period.current.start, period.current.end, channel=channel
        )
        previous = await sales.channel_totals(
            session, store_id, period.previous.start, period.previous.end, channel=channel
        )
        sales_change = pct_change(current.sales_amount, previous.sales_amount)
        count_change = pct_change(current.order_count, previous.order_count)
        cur_ticket = _avg_ticket(current)
        prev_ticket = _avg_ticket(previous)
        ticket_change = _ticket_change(cur_ticket, prev_ticket)

        cur_range = period.current.format()
        prev_range = period.previous.format()
        scope = f"{CHANNEL_LABELS[channel]} " if channel else ""
        note = await self._promotion_note(session, period.current, period.previous)

        data: dict[str, Any] = {
            "period": period.current.as_dict(),
            "previous_period": period.previous.as_dict(),
            "biz_date": period.current.end.isoformat(),
            "days": period.current.days,
            "sales_amount": current.sales_amount,
            "previous_sales_amount": previous.sales_amount,
            "order_count": current.order_count,
            "previous_order_count": previous.order_count,
            "change_vs_last_week_pct": sales_change,
            "sales_change_pct": sales_change,
            "order_count_change_pct": count_change,
            "avg_ticket": cur_ticket,
            "previous_avg_ticket": prev_ticket,
            "avg_ticket_change_pct": ticket_change,
        }
        if channel:
            data["channel"] = channel
        note += await self._coverage_note(session, store_id, period, data, channel)

        if follow_up == "proceed":
            return AgentReply(
                "일별 매출 요약은 조회 결과라 바로 진행할 작업이 없습니다. "
                "다른 날짜나 기간으로 다시 묻거나 '추천 주문 보여줘'로 발주안을 확인해 보세요.",
                data=data,
                ignored_params=ignored,
            )

        if period.current.days == 1:
            if follow_up == "why":
                lines = [
                    f"{scope}{period.label}({cur_range}) 일별 요약 계산 근거입니다.",
                    f"- 조회일: {cur_range} / 비교 기준: {period.previous_label} ({prev_range})",
                    "- 산식: 증감률 = (조회일 - 비교일) ÷ 비교일 × 100, 객단가 = 매출 ÷ 주문 건수",
                    f"- 기준 수치: 매출 {won(current.sales_amount)} vs {won(previous.sales_amount)} "
                    f"({signed_pct(sales_change)}), 주문 {current.order_count:,}건 vs "
                    f"{previous.order_count:,}건 ({signed_pct(count_change)}), "
                    f"객단가 {_format_ticket(cur_ticket)}",
                ]
                return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

            if follow_up == "detail":
                answer = await self._daily_single_detail(
                    session,
                    store_id,
                    period,
                    channel,
                    current,
                    previous,
                    cur_ticket,
                    prev_ticket,
                )
                return AgentReply(answer + note, data=data, ignored_params=ignored)

            if metric == "avg_ticket":
                answer = (
                    f"{scope}{period.label}({cur_range}) 객단가는 {_format_ticket(cur_ticket)} "
                    f"(매출 {won(current.sales_amount)}, 주문 {current.order_count:,}건)입니다. "
                    f"{period.previous_label}({prev_range}, {_format_ticket(prev_ticket)}) 대비 "
                    f"{signed_pct(ticket_change)}입니다."
                )
            elif metric == "order_count":
                answer = (
                    f"{scope}{period.label}({cur_range}) 고객 주문은 {current.order_count:,}건, "
                    f"매출은 {won(current.sales_amount)}입니다. "
                    f"{period.previous_label}({prev_range}, {previous.order_count:,}건) 대비 "
                    f"{signed_pct(count_change)}입니다."
                )
            else:
                answer = (
                    f"{scope}{period.label}({cur_range}) 매출은 {won(current.sales_amount)}, "
                    f"고객 주문 {current.order_count:,}건입니다. "
                    f"{period.previous_label}({prev_range}, {won(previous.sales_amount)}) 대비 "
                    f"{signed_pct(sales_change)}입니다."
                )
            return AgentReply(answer + note, data=data, ignored_params=ignored)

        # Multi-day period requested on DAILY_SUMMARY: report period total and daily average.
        series = await sales.daily_series(
            session, store_id, period.current.start, period.current.end, channel=channel
        )
        actual_days = len(series)
        divisor = actual_days or 1
        daily_avg_sales = current.sales_amount / divisor if actual_days else 0.0
        daily_avg_orders = current.order_count / divisor if actual_days else 0.0
        data.update(
            {
                "actual_days": actual_days,
                "daily_avg_sales_amount": round(daily_avg_sales, 1),
                "daily_avg_order_count": round(daily_avg_orders, 1),
            }
        )

        if follow_up == "why":
            lines = [
                f"{scope}{period.label}({cur_range}) 다일 요약 계산 근거입니다.",
                f"- 조회 구간: {cur_range} (데이터 {actual_days}/{period.current.days}일) / "
                f"비교 구간: {period.previous_label} ({prev_range})",
                f"- 산식: 일평균 = 기간 합계 ÷ 데이터 있는 일수({actual_days}일), "
                "증감률 = (조회 구간 - 비교 구간) ÷ 비교 구간 × 100",
                f"- 기준 수치: 총 매출 {won(current.sales_amount)} ÷ {actual_days}일 = "
                f"일평균 {won(daily_avg_sales)} (비교 {won(previous.sales_amount)}, "
                f"{signed_pct(sales_change)}), 주문 {current.order_count:,}건 ÷ {actual_days}일 = "
                f"일평균 {daily_avg_orders:,.1f}건",
            ]
            return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

        if follow_up == "detail":
            lines = [
                f"{scope}{period.label}({cur_range}) 일자별 상세 내역입니다 "
                f"(데이터 {actual_days}/{period.current.days}일)."
            ]
            for day, totals in series:
                lines.append(
                    f"- {day.isoformat()}: 매출 {won(totals.sales_amount)}, "
                    f"주문 {totals.order_count:,}건, 객단가 {_format_ticket(_avg_ticket(totals))}"
                )
            return AgentReply("\n".join(lines) + note, data=data, ignored_params=ignored)

        answer = (
            f"{scope}{period.label}({cur_range})은 여러 날 구간이라 기간 합계와 일평균으로 "
            f"요약합니다. 총 매출은 {won(current.sales_amount)}"
            f"(일평균 {won(daily_avg_sales)}, 데이터 {actual_days}/{period.current.days}일), "
            f"고객 주문은 {current.order_count:,}건(일평균 {daily_avg_orders:,.1f}건)이며, "
            f"{period.previous_label}({prev_range}, {won(previous.sales_amount)}) 대비 "
            f"{signed_pct(sales_change)}입니다."
        )
        return AgentReply(answer + note, data=data, ignored_params=ignored)

    @staticmethod
    async def _daily_single_detail(
        session: AsyncSession,
        store_id: str,
        period: ResolvedPeriod,
        channel: str | None,
        current: sales.Totals,
        previous: sales.Totals,
        cur_ticket: float | None,
        prev_ticket: float | None,
    ) -> str:
        scope = f"{CHANNEL_LABELS[channel]} " if channel else ""
        lines = [f"{scope}{period.label}({period.current.format()}) 상세 내역입니다."]
        if channel is None:
            breakdown = await sales.channel_breakdown(
                session, store_id, period.current.start, period.current.end
            )
            total_sales = sum(t.sales_amount for t in breakdown.values())
            lines.append("- 채널별 내역:")
            for ch, name in CHANNEL_LABELS.items():
                row = breakdown.get(ch, sales.Totals(0, 0))
                share = round(row.sales_amount / total_sales * 100, 1) if total_sales > 0 else 0.0
                lines.append(
                    f"  · {name}: 매출 {won(row.sales_amount)} (매출 비중 {share}%), "
                    f"주문 {row.order_count:,}건, 객단가 {_format_ticket(_avg_ticket(row))}"
                )
            top = await sales.top_products(
                session, store_id, period.current.start, period.current.end, limit=3
            )
            if top:
                lines.append("- 당일 판매 상위 품목:")
                for rank, (name, qty, amt) in enumerate(top, start=1):
                    lines.append(f"  · {rank}. {name}: {qty:,}개 · {won(amt)}")
        else:
            lines.append(
                f"- {period.current.format()}: 매출 {won(current.sales_amount)}, "
                f"주문 {current.order_count:,}건, 객단가 {_format_ticket(cur_ticket)}"
            )
            lines.append(
                f"- {period.previous.format()} ({period.previous_label}): "
                f"매출 {won(previous.sales_amount)}, 주문 {previous.order_count:,}건, "
                f"객단가 {_format_ticket(prev_ticket)}"
            )
        return "\n".join(lines)
