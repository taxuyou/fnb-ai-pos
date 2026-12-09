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
from app.db.models import InventorySnapshot, OrderItem, OrderStatus
from app.orchestration.trace import IntentResult
from app.repositories import catalog, sales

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


def _match_exclude_names(
    items: list[OptionItem], names: list[str]
) -> tuple[list[OptionItem], list[str], list[str]]:
    """Split ``items`` into kept items, removed names, and unmatched query names."""

    removed_ids: set[str] = set()
    unmatched: list[str] = []
    for name in names:
        exact = [item for item in items if item.product_name == name]
        matches = exact or [item for item in items if name in item.product_name]
        if not matches:
            unmatched.append(name)
        else:
            removed_ids.update(item.product_id for item in matches)
    kept = [item for item in items if item.product_id not in removed_ids]
    removed = [item.product_name for item in items if item.product_id in removed_ids]
    return kept, removed, unmatched


def _find_draft_item(items: list[OrderItem], product_name: str) -> OrderItem | None:
    target = product_name.strip()
    if not target:
        return None
    for item in items:
        if item.product_name == target:
            return item
    for item in items:
        if target in item.product_name:
            return item
    return None


def _parse_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _format_item_lines(items: list[OptionItem]) -> list[str]:
    return [
        f"- {item.product_name}: {item.quantity:,}개 · "
        f"{won(item.quantity * item.unit_price)} (단가 {won(item.unit_price)})"
        for item in items
    ]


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
        deviation = pct_change(total_quantity, average) if average else None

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

    async def _option_evidence(
        self, session: AsyncSession, store_id: str, option: OrderOption
    ) -> dict[str, Any]:
        """Collect concrete promotion and stockout evidence for ``option.reference_date``."""

        promos = await sales.promotions_between(
            session, option.reference_date, option.reference_date
        )
        rows = await sales.orderable_sales_on(session, store_id, option.reference_date)
        stockouts = [
            {"product_name": row.product_name, "stockout_minutes": row.stockout_minutes}
            for row in rows
            if row.stockout_minutes > 0
        ]
        return {
            "option_id": option.option_id,
            "label": option.label,
            "reference_date": option.reference_date.isoformat(),
            "total_quantity": option.total_quantity,
            "total_amount": option.total_amount,
            "deviation_from_avg_pct": option.deviation_from_avg_pct,
            "promotions": [
                {
                    "name": event.name,
                    "start_date": event.start_date.isoformat(),
                    "end_date": event.end_date.isoformat(),
                }
                for event in promos
            ],
            "stockout_items": stockouts,
        }

    @staticmethod
    def _format_evidence_line(evidence: dict[str, Any], average: float) -> str:
        details: list[str] = []
        if evidence["promotions"]:
            promo_parts = []
            for p in evidence["promotions"]:
                span = (
                    p["start_date"]
                    if p["start_date"] == p["end_date"]
                    else f"{p['start_date']} ~ {p['end_date']}"
                )
                promo_parts.append(f"{p['name']}({span})")
            details.append(f"프로모션: {', '.join(promo_parts)}")
        if evidence["stockout_items"]:
            stockout_text = ", ".join(
                f"{item['product_name']}({item['stockout_minutes']}분)"
                for item in evidence["stockout_items"]
            )
            details.append(f"기준일 품절 품목: {stockout_text}")
        if not details:
            details.append("프로모션·품절 특이사항 없음")
        avg_note = (
            f"4주 같은 요일 평균({average:,.0f}개) 대비 "
            f"{signed_pct(evidence['deviation_from_avg_pct'])}"
            if average > 0
            else f"평균 대비 {signed_pct(evidence['deviation_from_avg_pct'])}"
        )
        return (
            f"- {evidence['label']} ({evidence['reference_date']}): "
            f"{evidence['total_quantity']:,}개 · {won(evidence['total_amount'])}, "
            f"{avg_note}. {' / '.join(details)}."
        )

    @staticmethod
    def _resolve_base_option_id(params: dict[str, Any], ignored: list[dict[str, Any]]) -> str:
        raw = params.get("base_option")
        if raw is None or raw == "":
            return "option_last_week"
        key = str(raw)
        if key in BASE_OPTION_IDS:
            return BASE_OPTION_IDS[key]
        ignored.append(
            ignored_param(
                "base_option",
                raw,
                f"알 수 없는 기준안({raw})이라 1주 전 같은 요일 기준으로 조회했습니다",
            )
        )
        return "option_last_week"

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

    async def _recommend(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        ignored = collect_unused_params(intent.params or {}, {"follow_up"})
        options = await self.build_options(session, store_id)
        if not options.options:
            return AgentReply("추천에 쓸 판매 이력이 없습니다.", ignored_params=ignored)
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
            ignored_params=ignored,
        )

    async def _rationale(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        if params.get("period_name") and params.get("follow_up") != "proceed":
            # A follow-up to a special-period comparison explains that comparison.
            return await self._compare_special(session, store_id, intent)
        ignored = collect_unused_params(
            params,
            {
                "reference_date",
                "base_option",
                "exclude_items",
                "active_draft_id",
                "follow_up",
                "period_name",
            },
        )
        follow_up = resolve_follow_up(params, ignored)
        if follow_up == "proceed":
            return await self._confirm_request(session, store_id, intent)

        target = await self.target_date(session, store_id)
        average = await self._four_week_average(session, store_id, target)
        formula_line = (
            f"- 산식: 추천 수량 = 기준일(같은 요일) 발주 가능 품목 판매량 합계, "
            f"평균 대비 편차 = (기준일 수량 - 4주 같은 요일 평균 {average:,.0f}개) ÷ "
            "4주 평균 × 100"
        )

        raw_ref = params.get("reference_date")
        if raw_ref:
            try:
                reference = date.fromisoformat(str(raw_ref))
            except ValueError:
                ignored.append(
                    ignored_param(
                        "reference_date",
                        raw_ref,
                        f"기준일({raw_ref}) 형식이 올바르지 않아 기본 추천안 근거로 설명했습니다",
                    )
                )
            else:
                option = await self.option_for_date(session, store_id, reference, average=average)
                if option is None:
                    return AgentReply(
                        f"{reference.isoformat()}의 판매 이력이 없어 추천 근거를 설명할 수 없습니다.",
                        ignored_params=ignored,
                    )
                evidence = await self._option_evidence(session, store_id, option)
                data: dict[str, Any] = {"option": option.as_dict(), "evidence": [evidence]}
                if follow_up == "detail":
                    lines = [
                        f"{reference.isoformat()} 기준 추천안 품목별 상세 내역입니다 "
                        f"(총 {option.total_quantity:,}개 · {won(option.total_amount)}, "
                        f"품목 {len(option.items)}종).",
                        *_format_item_lines(option.items),
                    ]
                    return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

                if follow_up == "why":
                    lines = [
                        f"{reference.isoformat()} 판매량 기준 추천안의 계산 근거입니다 "
                        f"(발주 대상일 {target.isoformat()}).",
                        formula_line,
                        self._format_evidence_line(evidence, average),
                    ]
                else:
                    lines = [
                        f"{reference.isoformat()} 판매량 기준 추천안의 근거입니다 "
                        f"(발주 대상일 {target.isoformat()}, 4주 같은 요일 평균 {average:,.0f}개).",
                        self._format_evidence_line(evidence, average),
                    ]
                return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        options = await self.build_options(session, store_id, target)
        if not options.options:
            return AgentReply("설명할 추천안이 없습니다.", ignored_params=ignored)

        has_base_context = bool(params.get("base_option") or params.get("exclude_items"))
        if has_base_context:
            base_id = self._resolve_base_option_id(params, ignored)
            base = options.find(base_id)
            if base is None:
                return AgentReply("설명할 기준 추천안이 없습니다.", ignored_params=ignored)
            evidence = await self._option_evidence(session, store_id, base)
            raw_excludes = [
                str(name).strip()
                for name in (params.get("exclude_items") or [])
                if str(name).strip()
            ]
            data = {"options": options.as_dict(), "evidence": [evidence]}
            kept = list(base.items)
            removed: list[str] = []
            if raw_excludes:
                kept, removed, unmatched = _match_exclude_names(base.items, raw_excludes)
                for name in unmatched:
                    ignored.append(
                        ignored_param(
                            "exclude_items",
                            name,
                            f"'{name}'{josa(name, '은', '는')} {base.label} 추천안에 없어 "
                            "제외 근거에 포함하지 않았습니다",
                        )
                    )
                if removed:
                    kept_qty = sum(item.quantity for item in kept)
                    kept_amt = sum(item.quantity * item.unit_price for item in kept)
                    data["removed"] = removed
                    data["total_quantity"] = kept_qty
                    data["total_amount"] = kept_amt

            if follow_up == "detail":
                shown_qty = sum(item.quantity for item in kept)
                shown_amt = sum(item.quantity * item.unit_price for item in kept)
                excl_note = f", {', '.join(removed)} 제외" if removed else ""
                lines = [
                    f"{base.label}({base.reference_date.isoformat()}) 기준안 품목별 상세 내역입니다 "
                    f"(총 {shown_qty:,}개 · {won(shown_amt)}, 품목 {len(kept)}종{excl_note}).",
                    *_format_item_lines(kept),
                ]
                return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

            if follow_up == "why":
                lines = [
                    f"{base.label}({base.reference_date.isoformat()}) 기준안의 계산 근거입니다 "
                    f"(발주 대상일 {target.isoformat()}).",
                    formula_line,
                    self._format_evidence_line(evidence, average),
                ]
            else:
                lines = [
                    f"{base.label}({base.reference_date.isoformat()}) 기준안의 근거입니다 "
                    f"(발주 대상일 {target.isoformat()}, 4주 같은 요일 평균 {average:,.0f}개).",
                    self._format_evidence_line(evidence, average),
                ]
            if removed:
                lines.append(
                    f"- 제외 반영: {', '.join(removed)} 제외 후 "
                    f"{data['total_quantity']:,}개 · {won(data['total_amount'])} "
                    f"(품목 {len(kept)}종)"
                )
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        evidences = [
            await self._option_evidence(session, store_id, option) for option in options.options
        ]
        data = {"options": options.as_dict(), "evidence": evidences}

        if follow_up == "detail":
            primary = options.find("option_last_week") or options.options[0]
            lines = [
                f"{primary.label}({primary.reference_date.isoformat()}) 기준 추천안 "
                f"품목별 상세 내역입니다 (총 {primary.total_quantity:,}개 · "
                f"{won(primary.total_amount)}, 품목 {len(primary.items)}종).",
                *_format_item_lines(primary.items),
            ]
            others = [opt for opt in options.options if opt.option_id != primary.option_id]
            if others:
                summary = ", ".join(
                    f"{opt.label} {opt.total_quantity:,}개({won(opt.total_amount)})"
                    for opt in others
                )
                lines.append(f"다른 추천안 합계: {summary}")
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        if follow_up == "why":
            lines = [
                f"{options.target_date.isoformat()} 발주 추천안의 계산 근거입니다.",
                formula_line,
            ]
            for evidence in evidences:
                lines.append(self._format_evidence_line(evidence, average))
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        lines = [
            f"{options.target_date.isoformat()} 발주 추천안의 근거입니다 "
            f"(4주 같은 요일 평균 {average:,.0f}개, 같은 요일 실제 판매량 기준)."
        ]
        for evidence in evidences:
            lines.append(self._format_evidence_line(evidence, average))
        return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

    async def _needed_items(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        ignored = collect_unused_params(intent.params or {}, {"follow_up"})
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
                "현재 재고가 하루 평균 판매량의 절반에 못 미치는 발주 품목은 없습니다.",
                ignored_params=ignored,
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
                    # The quantities are last week's: that option is the risk baseline.
                    "option_id": "option_last_week",
                    "quantities": {item.product_id: item.quantity for item in needed},
                }
            ],
            ignored_params=ignored,
        )

    async def _adjust(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        ignored = collect_unused_params(
            params, {"active_draft_id", "product_name", "quantity_change", "follow_up"}
        )

        draft_id = str(params.get("active_draft_id") or "").strip() or None
        product_name = str(params.get("product_name") or "").strip() or None
        raw_change = params.get("quantity_change")
        delta = _parse_int(raw_change)
        if raw_change is not None and raw_change != "" and delta is None:
            ignored.append(
                ignored_param(
                    "quantity_change",
                    raw_change,
                    f"수량 변화({raw_change})를 숫자로 해석하지 못했습니다",
                )
            )

        order = (
            await catalog.get_order_for_store(session, draft_id, store_id)
            if draft_id is not None
            else None
        )

        if order is None:
            target_hint = ""
            if product_name and delta is not None:
                target_hint = f" 요청하신 {product_name} {delta:+d}개 조정은"
            elif product_name:
                target_hint = f" 요청하신 {product_name} 수량 조정은"
            elif delta is not None:
                target_hint = f" 요청하신 {delta:+d}개 수량 조정은"

            prefix = (
                "현재 점포에서 해당 발주 초안을 찾을 수 없습니다."
                if draft_id is not None
                else "현재 열려 있는 발주 초안이 없습니다."
            )
            answer = (
                f"{prefix}{target_hint} 먼저 추천안으로 초안을 만든 뒤 가운데 발주 화면에서 "
                "수량을 고치고 위험 재계산을 진행해 주세요. "
                "채팅에서는 주문 수량을 직접 바꾸지 않습니다."
            )
            return AgentReply(
                answer,
                data={
                    "has_active_draft": False,
                    "active_draft_id": draft_id,
                    "product_name": product_name,
                    "quantity_change": delta,
                },
                actions=[{"type": "open_order_options", "label": "추천안 열기"}],
                ignored_params=ignored,
            )

        if order.status == OrderStatus.CONFIRMED.value:
            answer = (
                f"초안({order.id[:8]})은 이미 확정된 주문이라 수량을 바꿀 수 없습니다. "
                "새 초안을 만든 뒤 가운데 발주 화면에서 수량을 조정해 주세요. "
                "채팅에서는 주문 수량을 직접 바꾸지 않습니다."
            )
            return AgentReply(
                answer,
                data={
                    "has_active_draft": True,
                    "draft_order_id": order.id,
                    "status": order.status,
                },
                actions=[{"type": "open_order_options", "label": "추천안 열기"}],
                ignored_params=ignored,
            )

        data: dict[str, Any] = {
            "has_active_draft": True,
            "draft_order_id": order.id,
            "status": order.status,
            "total_quantity": order.total_quantity,
            "total_amount": order.total_amount,
        }

        if product_name is not None:
            item = _find_draft_item(order.items, product_name)
            if item is None:
                ignored.append(
                    ignored_param(
                        "product_name",
                        product_name,
                        f"'{product_name}'{josa(product_name, '은', '는')} "
                        "현재 초안에 없는 품목입니다",
                    )
                )
                answer = (
                    f"현재 초안({len(order.items)}개 품목, 합계 {order.total_quantity:,}개)에는 "
                    f"'{product_name}' 품목이 없습니다. "
                    "채팅에서는 주문 수량을 직접 바꾸지 않으므로, 가운데 발주 화면에서 "
                    "품목별 수량을 확인·수정한 뒤 위험 재계산을 진행해 주세요."
                )
            else:
                data["product_id"] = item.product_id
                data["product_name"] = item.product_name
                data["current_quantity"] = item.quantity
                if delta is not None:
                    proposed = max(item.quantity + delta, 0)
                    data["quantity_change"] = delta
                    data["proposed_quantity"] = proposed
                    clamp_note = " (0개 미만은 불가하므로 0개)" if item.quantity + delta < 0 else ""
                    answer = (
                        f"현재 초안에서 {item.product_name}의 수량은 {item.quantity}개입니다. "
                        f"요청하신 변화({delta:+d}개 -> {proposed}개{clamp_note})는 채팅에서 직접 "
                        "수량을 바꾸지 않으므로, 가운데 발주 화면에서 수량을 고친 뒤 "
                        "위험 재계산(기준 수량의 80% 미만은 품절, 130% 초과는 폐기 위험)을 "
                        "다시 진행해 주세요."
                    )
                else:
                    answer = (
                        f"현재 초안에서 {item.product_name}의 수량은 {item.quantity}개입니다. "
                        "채팅에서는 주문 수량을 직접 바꾸지 않으므로, 가운데 발주 화면에서 "
                        "수량을 고친 뒤 위험 재계산을 다시 진행해 주세요."
                    )
        elif delta is not None:
            data["quantity_change"] = delta
            answer = (
                f"현재 초안({len(order.items)}개 품목, 합계 {order.total_quantity:,}개)에서 "
                f"어느 품목을 {delta:+d}개 조정할지 지정되지 않았습니다. "
                "채팅에서는 주문 수량을 직접 바꾸지 않으므로, 가운데 발주 화면에서 "
                "해당 품목 수량을 고친 뒤 위험 재계산을 다시 진행해 주세요."
            )
        else:
            answer = (
                f"현재 초안({len(order.items)}개 품목, 합계 {order.total_quantity:,}개)의 수량은 "
                "채팅에서 직접 바꾸지 않습니다. 가운데 발주 화면에서 품목별로 수량을 고치면 "
                "초안은 DRAFT로 돌아가고, 위험 재계산(기준 수량의 80% 미만은 품절, "
                "130% 초과는 폐기 위험)을 다시 거쳐야 확정됩니다."
            )

        action = {
            "type": "open_order_draft",
            "label": "초안에서 수량 수정",
            "draft_order_id": order.id,
        }
        if data.get("product_id"):
            action["product_id"] = data["product_id"]
        return AgentReply(answer, data=data, actions=[action], ignored_params=ignored)

    async def _confirm_request(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        ignored = collect_unused_params(
            params,
            {
                "follow_up",
                "reference_date",
                "base_option",
                "exclude_items",
                "active_draft_id",
                "period_name",
            },
        )

        # 1. Existing draft in this store (read-only).
        draft_id = str(params.get("active_draft_id") or "").strip() or None
        if draft_id is not None:
            order = await catalog.get_order_for_store(session, draft_id, store_id)
            if order is not None:
                data: dict[str, Any] = {
                    "has_active_draft": True,
                    "draft_order_id": order.id,
                    "status": order.status,
                    "total_quantity": order.total_quantity,
                    "total_amount": order.total_amount,
                }
                summary = (
                    f"초안({order.id[:8]}, {order.total_quantity:,}개 · {won(order.total_amount)})"
                )
                if order.status == OrderStatus.CONFIRMED.value:
                    answer = (
                        f"채팅으로는 주문을 확정하지 않습니다. 현재 {summary}은 이미 확정된 "
                        "주문입니다. 추가 발주가 필요하면 새 초안을 만들어 진행해 주세요."
                    )
                elif order.status == OrderStatus.RISK_CHECKED.value:
                    risk_note = f"(위험도 {order.risk_level})" if order.risk_level else ""
                    answer = (
                        f"채팅으로는 주문을 확정하지 않습니다. 현재 {summary}은 위험 재계산이 "
                        f"완료된 상태입니다{risk_note}. 발주 화면에서 내용을 확인한 뒤 직접 "
                        "확정해 주세요."
                    )
                else:
                    answer = (
                        f"채팅으로는 주문을 확정하지 않습니다. 현재 {summary}은 DRAFT 상태입니다. "
                        "발주 화면에서 위험 재계산을 거친 뒤 직접 확정해 주세요."
                    )
                return AgentReply(
                    answer,
                    data=data,
                    actions=[
                        {
                            "type": "open_order_draft",
                            "label": "발주 화면에서 초안 열기",
                            "draft_order_id": order.id,
                        }
                    ],
                    ignored_params=ignored,
                )

        # 2. Carried-over reference date proposal.
        raw_ref = params.get("reference_date")
        if raw_ref:
            try:
                reference = date.fromisoformat(str(raw_ref))
            except ValueError:
                ignored.append(
                    ignored_param(
                        "reference_date",
                        raw_ref,
                        f"기준일({raw_ref}) 형식이 올바르지 않습니다",
                    )
                )
            else:
                option = await self.option_for_date(session, store_id, reference)
                if option is None or not option.items or option.total_quantity <= 0:
                    return AgentReply(
                        f"채팅으로는 주문을 확정하지 않습니다. {reference.isoformat()}의 판매 이력이 "
                        "없어 초안 제안을 만들 수 없습니다.",
                        ignored_params=ignored,
                    )
                return AgentReply(
                    f"채팅으로는 주문을 확정하지 않습니다. {reference.isoformat()} 판매량 기준안"
                    f"({option.total_quantity:,}개 · {won(option.total_amount)})은 아래 버튼으로 "
                    "초안을 만든 뒤 위험 재계산을 거쳐 발주 화면에서 직접 확정해 주세요.",
                    data={"option": option.as_dict()},
                    actions=[self._draft_action(option)],
                    ignored_params=ignored,
                )

        # 3. Carried-over exclusion proposal.
        raw_excludes = [
            str(name).strip() for name in (params.get("exclude_items") or []) if str(name).strip()
        ]
        if raw_excludes:
            options = await self.build_options(session, store_id)
            base_id = self._resolve_base_option_id(params, ignored)
            base = options.find(base_id)
            if base is None:
                return AgentReply(
                    "채팅으로는 주문을 확정하지 않습니다. 기준으로 삼을 추천안이 없어 초안을 "
                    "제안할 수 없습니다.",
                    ignored_params=ignored,
                )
            kept, removed, unmatched = _match_exclude_names(base.items, raw_excludes)
            for name in unmatched:
                ignored.append(
                    ignored_param(
                        "exclude_items",
                        name,
                        f"'{name}'{josa(name, '은', '는')} {base.label} 추천안에 없어 "
                        "제외하지 않았습니다",
                    )
                )
            if not removed:
                return AgentReply(
                    f"채팅으로는 주문을 확정하지 않습니다. {base.label} 안에 "
                    f"'{', '.join(raw_excludes)}'에 해당하는 품목이 없어 제외 제안을 만들 수 "
                    "없습니다.",
                    data={"base_option_id": base.option_id, "removed": []},
                    actions=[],
                    ignored_params=ignored,
                )
            quantity = sum(item.quantity for item in kept)
            amount = sum(item.quantity * item.unit_price for item in kept)
            removed_text = ", ".join(removed)
            if not kept or quantity <= 0:
                return AgentReply(
                    f"채팅으로는 주문을 확정하지 않습니다. {base.label} 안에서 "
                    f"{removed_text}{josa(removed_text, '을', '를')} 빼면 남는 품목이 없어 "
                    "초안을 만들 수 없습니다. 제외 품목을 줄이거나 다른 기준안을 선택해 주세요.",
                    data={
                        "base_option_id": base.option_id,
                        "removed": removed,
                        "total_quantity": 0,
                        "total_amount": 0,
                    },
                    actions=[],
                    ignored_params=ignored,
                )
            return AgentReply(
                f"채팅으로는 주문을 확정하지 않습니다. {base.label} 안에서 "
                f"{removed_text}{josa(removed_text, '을', '를')} 뺀 주문안"
                f"({quantity:,}개 · {won(amount)})은 아래 버튼으로 초안을 만든 뒤 위험 재계산을 "
                "거쳐 발주 화면에서 직접 확정해 주세요.",
                data={
                    "base_option_id": base.option_id,
                    "removed": removed,
                    "total_quantity": quantity,
                    "total_amount": amount,
                    "items": [asdict(item) for item in kept],
                },
                actions=[
                    {
                        "type": "create_draft",
                        "label": "이 안으로 초안 만들기",
                        "option_id": base.option_id,
                        "quantities": {item.product_id: item.quantity for item in kept},
                    }
                ],
                ignored_params=ignored,
            )

        return AgentReply(
            "채팅으로는 주문을 확정하지 않습니다. 추천안으로 초안을 만들고 위험 재계산을 확인한 뒤 "
            "발주 화면에서 직접 확정해 주세요.",
            actions=[{"type": "open_order_options", "label": "추천안 열기"}],
            ignored_params=ignored,
        )

    async def _like_reference(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        ignored = collect_unused_params(params, {"reference_date", "follow_up"})
        raw = params.get("reference_date")
        if not raw:
            return AgentReply(
                "어느 날짜를 기준으로 할지 알 수 없습니다. 예: 지난주 화요일처럼 주문해줘",
                ignored_params=ignored,
            )
        try:
            reference = date.fromisoformat(str(raw))
        except ValueError:
            ignored.append(
                ignored_param(
                    "reference_date",
                    raw,
                    f"기준일({raw}) 형식이 올바르지 않습니다",
                )
            )
            return AgentReply(
                "기준 날짜 형식을 해석할 수 없습니다. 예: 지난주 화요일처럼 주문해줘",
                ignored_params=ignored,
            )
        option = await self.option_for_date(session, store_id, reference)
        if option is None or not option.items or option.total_quantity <= 0:
            return AgentReply(
                f"{reference.isoformat()}의 판매 이력이 없어 주문안을 만들 수 없습니다.",
                ignored_params=ignored,
            )
        return AgentReply(
            f"{reference.isoformat()} 판매량 기준 주문안입니다: {option.total_quantity:,}개 · "
            f"{won(option.total_amount)}. 초안으로 만든 뒤 수량을 확인하고 확정하세요.",
            data={"option": option.as_dict()},
            actions=[self._draft_action(option)],
            ignored_params=ignored,
        )

    async def _exclude_item(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        ignored = collect_unused_params(params, {"base_option", "exclude_items", "follow_up"})
        options = await self.build_options(session, store_id)
        base_id = self._resolve_base_option_id(params, ignored)
        base = options.find(base_id)
        if base is None:
            return AgentReply("기준으로 삼을 추천안이 없습니다.", ignored_params=ignored)

        names = [
            str(name).strip() for name in (params.get("exclude_items") or []) if str(name).strip()
        ]
        if not names:
            return AgentReply(
                "제외할 품목을 찾지 못했습니다. 예: 전주 주문안에서 냅킨만 빼고",
                ignored_params=ignored,
            )

        kept, removed, unmatched = _match_exclude_names(base.items, names)
        for name in unmatched:
            ignored.append(
                ignored_param(
                    "exclude_items",
                    name,
                    f"'{name}'{josa(name, '은', '는')} {base.label} 추천안에 없어 제외하지 않았습니다",
                )
            )

        if not removed:
            return AgentReply(
                f"{base.label} 안에 '{', '.join(names)}'에 해당하는 품목이 없습니다.",
                data={"base_option_id": base.option_id, "removed": []},
                ignored_params=ignored,
            )

        quantity = sum(item.quantity for item in kept)
        amount = sum(item.quantity * item.unit_price for item in kept)
        removed_text = ", ".join(removed)
        if not kept or quantity <= 0:
            return AgentReply(
                f"{base.label} 안에서 {removed_text}{josa(removed_text, '을', '를')} 빼면 "
                "남는 품목이 없어 초안을 만들 수 없습니다. 제외 품목을 줄이거나 다른 기준안을 "
                "선택해 주세요.",
                data={
                    "base_option_id": base.option_id,
                    "removed": removed,
                    "total_quantity": 0,
                    "total_amount": 0,
                },
                actions=[],
                ignored_params=ignored,
            )

        return AgentReply(
            f"{base.label} 안에서 {removed_text}{josa(removed_text, '을', '를')} 뺀 주문안입니다: "
            f"{quantity:,}개 · {won(amount)}. 초안으로 만든 뒤 확정하세요.",
            data={
                "base_option_id": base.option_id,
                "removed": removed,
                "total_quantity": quantity,
                "total_amount": amount,
                "items": [asdict(item) for item in kept],
            },
            actions=[
                {
                    "type": "create_draft",
                    "label": "이 안으로 초안 만들기",
                    "option_id": base.option_id,
                    "quantities": {item.product_id: item.quantity for item in kept},
                }
            ],
            ignored_params=ignored,
        )

    async def _compare_special(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        ignored = collect_unused_params(params, {"period_name", "follow_up", "active_draft_id"})
        follow_up = resolve_follow_up(params, ignored)
        period_name = str(params.get("period_name") or "").strip()
        target = await self.target_date(session, store_id)
        period = await sales.holiday_period(session, period_name, target) if period_name else None
        if period is None:
            return AgentReply(
                f"'{period_name or '해당'}' 기간의 판매 이력이 없어 비교할 수 없습니다.",
                ignored_params=ignored,
            )
        length = (period.end_date - period.start_date).days + 1
        days = [period.start_date + timedelta(days=offset) for offset in range(length)]
        totals = await sales.orderable_qty_by_date(session, store_id, days)
        if not totals:
            return AgentReply(
                f"{period.name} 기간의 판매 이력이 없어 비교할 수 없습니다.",
                ignored_params=ignored,
            )
        period_avg = sum(totals.values()) / len(totals)
        options = await self.build_options(session, store_id, target)
        current = options.find("option_last_week")
        if current is None:
            return AgentReply("비교할 최근 추천안이 없습니다.", ignored_params=ignored)
        diff = pct_change(period_avg, current.total_quantity)
        span = f"{period.start_date.isoformat()}~{period.end_date.isoformat()}"
        data = {
            "period": period.name,
            "period_avg_quantity": round(period_avg, 1),
            "current_quantity": current.total_quantity,
            "difference_pct": diff,
        }
        if follow_up == "why":
            answer = "\n".join(
                [
                    f"{period.name} 비교의 계산 근거입니다.",
                    f"- 비교 구간: {span} 중 판매 이력이 있는 {len(totals)}일",
                    f"- 산식: 하루 평균 = 구간 판매량 합계 {sum(totals.values()):,}개 ÷ "
                    f"{len(totals)}일 = {period_avg:,.0f}개 (발주 가능 품목 기준)",
                    f"- 비교 대상: 최근 추천안 {current.label}"
                    f"({current.reference_date.isoformat()}) {current.total_quantity:,}개, "
                    f"차이 = (하루 평균 - 추천안) ÷ 추천안 × 100 = {signed_pct(diff)}",
                ]
            )
        elif follow_up == "detail":
            data["daily_quantities"] = {day.isoformat(): qty for day, qty in sorted(totals.items())}
            answer = "\n".join(
                [
                    f"{period.name}({span}) 일자별 판매량입니다 (발주 가능 품목 기준).",
                    *(f"- {day.isoformat()}: {qty:,}개" for day, qty in sorted(totals.items())),
                    f"하루 평균 {period_avg:,.0f}개 · 최근 추천안({current.label}) "
                    f"{current.total_quantity:,}개",
                ]
            )
        else:
            answer = (
                f"{period.name}({span})의 "
                f"하루 평균 판매는 {period_avg:,.0f}개로, 최근 추천안({current.label}, "
                f"{current.total_quantity:,}개)보다 {signed_pct(diff)}입니다. "
                "연휴 전 주문은 이 차이를 참고해 초안에서 수량을 조정하세요."
            )
        return AgentReply(answer, data=data, ignored_params=ignored)

    @staticmethod
    def _draft_action(option: OrderOption) -> dict[str, Any]:
        """A proposal the UI can turn into a draft. It carries quantities, not an order."""

        return {
            "type": "create_draft",
            "label": "이 안으로 초안 만들기",
            # The day the quantities were sold on: the draft keeps them as its risk baseline.
            "reference_date": option.reference_date.isoformat(),
            "quantities": {item.product_id: item.quantity for item in option.items},
        }
