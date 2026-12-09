"""Order agent: builds purchase-order recommendations and explains them.

The agent only proposes. It reads sales history and returns options; it
never writes an order. Saving happens in ``OrderApprovalService`` after a
person has reviewed a draft.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import AgentReply, signed_pct, won
from app.db.models import InventorySnapshot
from app.orchestration.trace import IntentResult
from app.repositories import sales

ORDER_DEADLINE = "15:00"
LOW_STOCK_DAY_RATIO = 0.5  # stock below half a day of average sales needs ordering

# option id, label, days before the target date (same weekday)
OPTION_SPECS: tuple[tuple[str, str, int], ...] = (
    ("option_last_week", "1주 전 같은 요일", 7),
    ("option_two_weeks", "2주 전 같은 요일", 14),
    ("option_four_weeks", "4주 전 같은 요일", 28),
)
BASE_OPTION_IDS = {
    "last_week": "option_last_week",
    "two_weeks": "option_two_weeks",
    "four_weeks": "option_four_weeks",
}

FLAG_NOTES = {
    "PROMO_PERIOD": "기준일이 프로모션 기간이라 평소보다 많이 팔린 날입니다.",
    "STOCKOUT_ON_REFERENCE": "기준일에 품절이 있어 실제 수요보다 적게 잡혔을 수 있습니다.",
    "ABOVE_AVERAGE": "4주 평균보다 15% 이상 많습니다.",
    "BELOW_AVERAGE": "4주 평균보다 15% 이상 적습니다.",
}


@dataclass(frozen=True)
class OptionItem:
    product_id: str
    product_name: str
    quantity: int
    unit_price: int


@dataclass(frozen=True)
class OrderOption:
    option_id: str
    label: str
    reference_date: date
    total_quantity: int
    total_amount: int
    deviation_from_avg_pct: float | None
    flags: list[str] = field(default_factory=list)
    items: list[OptionItem] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["reference_date"] = self.reference_date.isoformat()
        payload["notes"] = [FLAG_NOTES[flag] for flag in self.flags]
        return payload


@dataclass(frozen=True)
class OrderOptions:
    store_id: str
    target_date: date
    deadline: str
    four_week_avg_quantity: float
    options: list[OrderOption]

    def as_dict(self) -> dict[str, Any]:
        return {
            "store_id": self.store_id,
            "target_date": self.target_date.isoformat(),
            "deadline": self.deadline,
            "four_week_avg_quantity": self.four_week_avg_quantity,
            "options": [option.as_dict() for option in self.options],
        }

    def find(self, option_id: str) -> OrderOption | None:
        return next((option for option in self.options if option.option_id == option_id), None)


class OrderAgent:
    """Recommend order quantities from same-weekday sales history."""

    async def target_date(self, session: AsyncSession, store_id: str) -> date:
        """The day being ordered for: the day after the latest sales date."""

        latest = await sales.latest_biz_date(session, store_id)
        return (latest or date.today() - timedelta(days=1)) + timedelta(days=1)

    async def build_options(
        self, session: AsyncSession, store_id: str, target_date: date | None = None
    ) -> OrderOptions:
        target = target_date or await self.target_date(session, store_id)
        average = await self._four_week_average(session, store_id, target)
        options = []
        for option_id, label, days in OPTION_SPECS:
            option = await self.option_for_date(
                session, store_id, target - timedelta(days=days), option_id, label, average
            )
            if option is not None:
                options.append(option)
        return OrderOptions(store_id, target, ORDER_DEADLINE, average, options)

    async def option_for_date(
        self,
        session: AsyncSession,
        store_id: str,
        reference_date: date,
        option_id: str = "option_reference",
        label: str | None = None,
        average: float | None = None,
    ) -> OrderOption | None:
        """Build one option from what sold on ``reference_date``."""

        rows = await sales.orderable_sales_on(session, store_id, reference_date)
        if not rows:
            return None
        items = [
            OptionItem(row.product_id, row.product_name, row.sold_qty, row.unit_price)
            for row in rows
            if row.sold_qty > 0
        ]
        total_quantity = sum(item.quantity for item in items)
        deviation = None
        if average:
            deviation = round((total_quantity - average) / average * 100, 1)

        flags = []
        if await sales.promotion_on(session, reference_date):
            flags.append("PROMO_PERIOD")
        if any(row.stockout_minutes > 0 for row in rows):
            flags.append("STOCKOUT_ON_REFERENCE")
        if deviation is not None and deviation >= 15:
            flags.append("ABOVE_AVERAGE")
        if deviation is not None and deviation <= -15:
            flags.append("BELOW_AVERAGE")

        return OrderOption(
            option_id=option_id,
            label=label or f"{reference_date.isoformat()} 판매 기준",
            reference_date=reference_date,
            total_quantity=total_quantity,
            total_amount=sum(item.quantity * item.unit_price for item in items),
            deviation_from_avg_pct=deviation,
            flags=flags,
            items=items,
        )

    async def _four_week_average(self, session: AsyncSession, store_id: str, target: date) -> float:
        dates = [target - timedelta(days=7 * week) for week in range(1, 5)]
        totals = await sales.orderable_qty_by_date(session, store_id, dates)
        values = [totals[day] for day in dates if day in totals]
        return round(sum(values) / len(values), 1) if values else 0.0

    # ── chat ─────────────────────────────────────────────────────────────

    async def answer(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        handlers = {
            "ORDER_RECOMMEND": self._recommend,
            "ORDER_RATIONALE": self._rationale,
            "ORDER_NEEDED_ITEMS": self._needed_items,
            "ORDER_ADJUST": self._adjust,
            "ORDER_CONFIRM_REQUEST": self._confirm_request,
            "ORDER_LIKE_REFERENCE": self._like_reference,
            "ORDER_EXCLUDE_ITEM": self._exclude_item,
            "ORDER_COMPARE_SPECIAL": self._compare_special,
        }
        handler = handlers.get(intent.sub_intent or "", self._recommend)
        return await handler(session, store_id, intent)

    async def _recommend(self, session, store_id, _intent) -> AgentReply:
        options = await self.build_options(session, store_id)
        if not options.options:
            return AgentReply("추천에 쓸 판매 이력이 없습니다.")
        lines = [
            f"{options.target_date.isoformat()} 발주 추천안입니다 (마감 {options.deadline}, "
            f"4주 평균 {options.four_week_avg_quantity:,.0f}개)."
        ]
        for option in options.options:
            lines.append(
                f"- {option.label}: {option.total_quantity:,}개 · {won(option.total_amount)} "
                f"· 평균 대비 {signed_pct(option.deviation_from_avg_pct)}"
            )
        lines.append(
            "안을 고르면 초안이 만들어지고, 수량 확인과 위험 재계산을 거쳐 직접 확정합니다."
        )
        return AgentReply(
            "\n".join(lines),
            data={"options": options.as_dict()},
            actions=[{"type": "open_order_options", "label": "추천안 열기"}],
        )

    async def _rationale(self, session, store_id, _intent) -> AgentReply:
        options = await self.build_options(session, store_id)
        if not options.options:
            return AgentReply("설명할 추천안이 없습니다.")
        lines = ["추천 수량은 같은 요일의 실제 판매량에서 가져옵니다. LLM이 만든 숫자가 아닙니다."]
        for option in options.options:
            notes = " ".join(FLAG_NOTES[flag] for flag in option.flags) or "특이사항 없음."
            lines.append(
                f"- {option.label} ({option.reference_date.isoformat()}): "
                f"{option.total_quantity:,}개, 평균 대비 "
                f"{signed_pct(option.deviation_from_avg_pct)}. {notes}"
            )
        return AgentReply("\n".join(lines), data={"options": options.as_dict()})

    async def _needed_items(self, session, store_id, _intent) -> AgentReply:
        target = await self.target_date(session, store_id)
        averages = await sales.average_daily_sold(
            session, store_id, target - timedelta(days=28), target - timedelta(days=1)
        )
        option = await self.option_for_date(session, store_id, target - timedelta(days=7))
        on_hand = {
            row.product_id: row.on_hand_qty
            for row in await session.scalars(
                select(InventorySnapshot).where(InventorySnapshot.store_id == store_id)
            )
        }
        needed = [
            item
            for item in (option.items if option else [])
            if on_hand.get(item.product_id, 0)
            < averages.get(item.product_id, 0) * LOW_STOCK_DAY_RATIO
        ]
        if not needed:
            return AgentReply(
                "현재 재고가 하루 평균 판매량의 절반에 못 미치는 발주 품목은 없습니다."
            )
        lines = ["현재 재고가 하루 평균 판매량의 절반에 못 미치는 품목입니다."]
        for item in needed:
            lines.append(
                f"- {item.product_name}: 재고 {on_hand.get(item.product_id, 0)}개, "
                f"하루 평균 {averages.get(item.product_id, 0):.0f}개 판매, "
                f"1주 전 같은 요일 {item.quantity}개"
            )
        return AgentReply(
            "\n".join(lines),
            data={"items": [asdict(item) for item in needed]},
            actions=[
                {
                    "type": "create_draft",
                    "label": "이 품목으로 초안 만들기",
                    "quantities": {item.product_id: item.quantity for item in needed},
                }
            ],
        )

    async def _adjust(self, _session, _store_id, _intent) -> AgentReply:
        return AgentReply(
            "수량은 발주 초안에서 품목별로 바꿀 수 있습니다. 수량을 바꾸면 초안은 DRAFT로 돌아가고, "
            "위험 재계산(기준 수량의 80% 미만은 품절, 130% 초과는 폐기 위험)을 다시 거쳐야 확정됩니다.",
            actions=[{"type": "open_order_draft", "label": "초안에서 수량 수정"}],
        )

    async def _confirm_request(self, _session, _store_id, _intent) -> AgentReply:
        return AgentReply(
            "채팅으로는 주문을 확정하지 않습니다. 추천안으로 초안을 만들고 위험 재계산을 확인한 뒤 "
            "발주 화면에서 직접 확정해 주세요.",
            actions=[{"type": "open_order_options", "label": "추천안 열기"}],
        )

    async def _like_reference(self, session, store_id, intent) -> AgentReply:
        raw = intent.params.get("reference_date")
        if not raw:
            return AgentReply(
                "어느 날짜를 기준으로 할지 알 수 없습니다. 예: 지난주 화요일처럼 주문해줘"
            )
        reference = date.fromisoformat(str(raw))
        option = await self.option_for_date(session, store_id, reference)
        if option is None:
            return AgentReply(
                f"{reference.isoformat()}의 판매 이력이 없어 주문안을 만들 수 없습니다."
            )
        return AgentReply(
            f"{reference.isoformat()} 판매량 기준 주문안입니다: {option.total_quantity:,}개 · "
            f"{won(option.total_amount)}. 초안으로 만든 뒤 수량을 확인하고 확정하세요.",
            data={"option": option.as_dict()},
            actions=[self._draft_action(option)],
        )

    async def _exclude_item(self, session, store_id, intent) -> AgentReply:
        options = await self.build_options(session, store_id)
        base_id = BASE_OPTION_IDS.get(str(intent.params.get("base_option")), "option_last_week")
        base = options.find(base_id)
        if base is None:
            return AgentReply("기준으로 삼을 추천안이 없습니다.")
        names = [str(name) for name in intent.params.get("exclude_items") or []]
        if not names:
            return AgentReply("제외할 품목을 찾지 못했습니다. 예: 전주 주문안에서 냅킨만 빼고")
        kept = [item for item in base.items if not any(name in item.product_name for name in names)]
        removed = [item.product_name for item in base.items if item not in kept]
        if not removed:
            return AgentReply(f"{base.label} 안에 '{', '.join(names)}'에 해당하는 품목이 없습니다.")
        quantity = sum(item.quantity for item in kept)
        return AgentReply(
            f"{base.label} 안에서 {', '.join(removed)}을(를) 뺀 주문안입니다: {quantity:,}개. "
            "초안으로 만든 뒤 확정하세요.",
            data={"base_option_id": base.option_id, "removed": removed},
            actions=[
                {
                    "type": "create_draft",
                    "label": "이 안으로 초안 만들기",
                    "option_id": base.option_id,
                    "quantities": {item.product_id: item.quantity for item in kept},
                }
            ],
        )

    async def _compare_special(self, session, store_id, intent) -> AgentReply:
        period_name = str(intent.params.get("period_name") or "")
        target = await self.target_date(session, store_id)
        period = await sales.holiday_period(session, period_name, target) if period_name else None
        if period is None:
            return AgentReply(
                f"'{period_name or '해당'}' 기간의 판매 이력이 없어 비교할 수 없습니다."
            )
        length = (period.end_date - period.start_date).days + 1
        days = [period.start_date + timedelta(days=offset) for offset in range(length)]
        totals = await sales.orderable_qty_by_date(session, store_id, days)
        if not totals:
            return AgentReply(f"{period.name} 기간의 판매 이력이 없어 비교할 수 없습니다.")
        period_avg = sum(totals.values()) / len(totals)
        options = await self.build_options(session, store_id, target)
        current = options.find("option_last_week")
        if current is None:
            return AgentReply("비교할 최근 추천안이 없습니다.")
        diff = round((period_avg - current.total_quantity) / current.total_quantity * 100, 1)
        return AgentReply(
            f"{period.name}({period.start_date.isoformat()}~{period.end_date.isoformat()})의 "
            f"하루 평균 판매는 {period_avg:,.0f}개로, 최근 추천안({current.label}, "
            f"{current.total_quantity:,}개)보다 {signed_pct(diff)}입니다. "
            "연휴 전 주문은 이 차이를 참고해 초안에서 수량을 조정하세요.",
            data={
                "period": period.name,
                "period_avg_quantity": round(period_avg, 1),
                "current_quantity": current.total_quantity,
                "difference_pct": diff,
            },
        )

    @staticmethod
    def _draft_action(option: OrderOption) -> dict[str, Any]:
        """A proposal the UI can turn into a draft. It carries quantities, not an order."""

        return {
            "type": "create_draft",
            "label": "이 안으로 초안 만들기",
            "quantities": {item.product_id: item.quantity for item in option.items},
        }
