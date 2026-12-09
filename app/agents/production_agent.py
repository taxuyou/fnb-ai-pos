"""Production agent: finds products about to run out and raises alerts.

Risk is measured in hours of cover: on-hand quantity divided by the average
hourly sales pace of the last four weeks. A product with less cover than the
lead time needed to restock it is at risk. Consumable supplies are excluded
from production stockout risk assessment.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import (
    AgentReply,
    collect_unused_params,
    ignored_param,
    josa,
    resolve_follow_up,
)
from app.db.models import Alert, AlertStatus, InventorySnapshot, Product
from app.orchestration.trace import IntentResult
from app.repositories import catalog, sales

OPERATING_HOURS = 14  # 08:00-22:00
LEAD_TIME_HOURS = 2.0  # cover below this is a risk
URGENT_HOURS = 1.0  # cover below this is urgent
RESTOCK_COVER_HOURS = 4.0  # recommended quantity restores this much cover
STOCKOUT_ALERT = "STOCKOUT_RISK"
NON_PRODUCTION_CATEGORIES = frozenset({"소모품"})

_PROCEED_MESSAGE = (
    "재고·소진 확인은 조회 결과라 바로 진행할 작업이 없습니다. "
    "발주가 필요하면 '발주 필요한 품목만 알려줘'나 '추천 주문 보여줘'로 발주안을 확인해 보세요."
)


@dataclass(frozen=True)
class StockRisk:
    product_id: str
    product_name: str
    on_hand_qty: int
    hourly_pace: float
    hours_of_cover: float
    recommended_qty: int
    severity: str  # HIGH | MEDIUM


def assess_cover(on_hand_qty: int, average_daily_sold: float) -> tuple[float, float]:
    """Return ``(hourly pace, hours of cover)``. No sales means unlimited cover."""

    pace = average_daily_sold / OPERATING_HOURS
    if pace <= 0:
        return 0.0, math.inf
    return pace, on_hand_qty / pace


def _find_inventory_product(
    rows: list[tuple[InventorySnapshot, Product]], product_name: str
) -> tuple[InventorySnapshot, Product] | None:
    target = product_name.strip()
    if not target:
        return None
    for snapshot, product in rows:
        if product.name == target:
            return snapshot, product
    for snapshot, product in rows:
        if target in product.name:
            return snapshot, product
    return None


class ProductionAgent:
    async def assess(self, session: AsyncSession, store_id: str) -> list[StockRisk]:
        latest = await sales.latest_biz_date(session, store_id)
        if latest is None:
            return []
        averages = await sales.average_daily_sold(
            session, store_id, latest - timedelta(days=27), latest
        )
        inventory = await catalog.inventory_with_products(session, store_id)
        return self._evaluate_risks(inventory, averages)

    @staticmethod
    def _evaluate_risks(
        inventory: list[tuple[InventorySnapshot, Product]],
        averages: dict[str, float],
    ) -> list[StockRisk]:
        risks: list[StockRisk] = []
        for snapshot, product in inventory:
            if product.category in NON_PRODUCTION_CATEGORIES:
                continue
            pace, cover = assess_cover(snapshot.on_hand_qty, averages.get(product.id, 0.0))
            if cover >= LEAD_TIME_HOURS:
                continue
            recommended = max(math.ceil(pace * RESTOCK_COVER_HOURS - snapshot.on_hand_qty), 1)
            risks.append(
                StockRisk(
                    product_id=product.id,
                    product_name=product.name,
                    on_hand_qty=snapshot.on_hand_qty,
                    hourly_pace=round(pace, 1),
                    hours_of_cover=round(cover, 1),
                    recommended_qty=recommended,
                    severity="HIGH" if cover < URGENT_HOURS else "MEDIUM",
                )
            )
        return sorted(risks, key=lambda risk: risk.hours_of_cover)

    @staticmethod
    def _production_cover_rows(
        inventory: list[tuple[InventorySnapshot, Product]],
        averages: dict[str, float],
    ) -> list[tuple[float, Product, InventorySnapshot, float, float]]:
        rows: list[tuple[float, Product, InventorySnapshot, float, float]] = []
        for snapshot, product in inventory:
            if product.category in NON_PRODUCTION_CATEGORIES:
                continue
            daily_avg = averages.get(product.id, 0.0)
            pace, cover = assess_cover(snapshot.on_hand_qty, daily_avg)
            rows.append((cover, product, snapshot, daily_avg, pace))
        rows.sort(key=lambda row: (row[0], row[1].id))
        return rows

    async def scan_and_alert(self, session: AsyncSession, store_id: str) -> list[Alert]:
        """Open one alert per at-risk product. Running it again adds nothing new."""

        created = []
        for risk in await self.assess(session, store_id):
            existing = await catalog.open_alert_for_product(
                session, store_id, STOCKOUT_ALERT, risk.product_id
            )
            if existing is not None:
                continue
            alert = Alert(
                store_id=store_id,
                alert_type=STOCKOUT_ALERT,
                severity=risk.severity,
                product_id=risk.product_id,
                title=f"{risk.product_name} 품절 위험",
                message=(
                    f"재고 {risk.on_hand_qty}개, 시간당 약 {risk.hourly_pace}개 판매로 "
                    f"{risk.hours_of_cover}시간 뒤 소진 예상입니다. "
                    f"{risk.recommended_qty}개 추가 생산을 권장합니다."
                ),
                status=AlertStatus.OPEN.value,
            )
            session.add(alert)
            created.append(alert)
        await session.flush()
        return created

    async def answer(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> AgentReply:
        params = intent.params or {}
        ignored = collect_unused_params(params, {"product_name", "follow_up"})
        raw_product = str(params.get("product_name") or "").strip()
        follow_up = resolve_follow_up(params, ignored)

        latest = await sales.latest_biz_date(session, store_id)
        inventory = await catalog.inventory_with_products(session, store_id)
        period_start: date | None = None
        averages: dict[str, float] = {}
        if latest is not None:
            period_start = latest - timedelta(days=27)
            averages = await sales.average_daily_sold(session, store_id, period_start, latest)

        has_sales_data = latest is not None and any(qty > 0 for qty in averages.values())

        if raw_product:
            matched = _find_inventory_product(inventory, raw_product)
            if matched is not None:
                return self._answer_product(
                    matched[0],
                    matched[1],
                    averages=averages,
                    has_sales_data=has_sales_data,
                    period_start=period_start,
                    latest=latest,
                    follow_up=follow_up,
                    ignored=ignored,
                )
            ignored.append(
                ignored_param(
                    "product_name",
                    raw_product,
                    f"'{raw_product}'{josa(raw_product, '은', '는')} 현재 재고 목록에 없어 "
                    "전체 재고 요약으로 답했습니다",
                )
            )

        if not has_sales_data:
            data: dict[str, Any] = {"status": "no-data", "risks": []}
            if follow_up == "proceed":
                return AgentReply(_PROCEED_MESSAGE, data=data, ignored_params=ignored)
            if follow_up == "why":
                answer = (
                    "소진 예상 시간 계산 근거입니다.\n"
                    f"- 산식: 소진 예상 시간 = 현재고 ÷ 최근 4주 시간당 평균 판매량 "
                    f"(일평균 판매량 ÷ 영업 {OPERATING_HOURS}시간)\n"
                    "- 현재 판매 데이터가 없어 시간당 판매량과 소진 예상 시간을 판정할 수 없습니다."
                )
            elif follow_up == "detail":
                lines = ["현재 재고 상세 내역입니다 (판매 데이터가 없어 소진 시간은 미산정)."]
                for snapshot, product in inventory:
                    if product.category in NON_PRODUCTION_CATEGORIES:
                        continue
                    lines.append(f"- {product.name}: 현재고 {snapshot.on_hand_qty}개")
                if len(lines) == 1:
                    lines.append("- 등록된 생산 품목 재고가 없습니다.")
                answer = "\n".join(lines)
            else:
                answer = "판매 데이터가 없어 소진 예상 시간을 판정할 수 없습니다."
            return AgentReply(answer, data=data, ignored_params=ignored)

        assert period_start is not None and latest is not None
        risks = self._evaluate_risks(inventory, averages)
        if not risks:
            return self._answer_no_risk(
                inventory, averages, period_start, latest, follow_up=follow_up, ignored=ignored
            )

        data = {
            "status": "at-risk",
            "period": {"start": period_start.isoformat(), "end": latest.isoformat()},
            "risks": [asdict(risk) for risk in risks],
        }
        if follow_up == "proceed":
            return AgentReply(_PROCEED_MESSAGE, data=data, ignored_params=ignored)

        cover_rows = self._production_cover_rows(inventory, averages)
        if follow_up == "why":
            top = risks[0]
            top_daily = averages.get(top.product_id, 0.0)
            lines = [
                "소진 위험 계산 근거입니다.",
                f"- 산식: 소진 예상 시간 = 현재고 ÷ 최근 4주 시간당 평균 판매량 "
                f"(일평균 판매량 ÷ 영업 {OPERATING_HOURS}시간)",
                f"- 기준: {period_start.isoformat()} ~ {latest.isoformat()} (소모품 제외), "
                f"{LEAD_TIME_HOURS:.0f}시간 미만 위험 / {URGENT_HOURS:.0f}시간 미만 긴급 / "
                f"{RESTOCK_COVER_HOURS:.0f}시간분 기준 권장 생산량",
                f"- 판정 요약: 생산 대상 {len(cover_rows)}개 중 위험 {len(risks)}개 "
                f"(최우선 {top.product_name}: 재고 {top.on_hand_qty}개, 일평균 {top_daily:.1f}개 -> "
                f"시간당 {top.hourly_pace}개, 약 {top.hours_of_cover}시간분)",
            ]
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        if follow_up == "detail":
            risk_by_id = {risk.product_id: risk for risk in risks}
            lines = [
                f"전체 생산 품목별 재고·소진 예상 상세 내역입니다 "
                f"({period_start.isoformat()} ~ {latest.isoformat()}, 소모품 제외).",
                f"[위험 품목 {len(risks)}개]",
            ]
            for risk in risks:
                daily_avg = averages.get(risk.product_id, 0.0)
                lines.append(
                    f"- {risk.product_name}: 재고 {risk.on_hand_qty}개, "
                    f"일평균 {daily_avg:.1f}개 (시간당 {risk.hourly_pace}개), "
                    f"약 {risk.hours_of_cover}시간분 -> {risk.recommended_qty}개 추가 생산 권장"
                )
            healthy_rows = [row for row in cover_rows if row[1].id not in risk_by_id]
            if healthy_rows:
                lines.append(f"[위험 외 정상 품목 {len(healthy_rows)}개]")
                for cover, product, snapshot, daily_avg, pace in healthy_rows:
                    cover_text = (
                        "판매 이력 없음" if math.isinf(cover) else f"약 {round(cover, 1)}시간분"
                    )
                    lines.append(
                        f"- {product.name}: 재고 {snapshot.on_hand_qty}개, "
                        f"일평균 {daily_avg:.1f}개 (시간당 {round(pace, 1)}개), {cover_text} (정상)"
                    )
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        lines = [f"{LEAD_TIME_HOURS:.0f}시간 안에 소진될 수 있는 품목 {len(risks)}개입니다."]
        for risk in risks:
            lines.append(
                f"- {risk.product_name}: 재고 {risk.on_hand_qty}개, 약 {risk.hours_of_cover}시간분 "
                f"→ {risk.recommended_qty}개 추가 생산 권장"
            )
        return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

    def _answer_product(
        self,
        snapshot: InventorySnapshot,
        product: Product,
        *,
        averages: dict[str, float],
        has_sales_data: bool,
        period_start: date | None,
        latest: date | None,
        follow_up: str | None,
        ignored: list[dict[str, Any]],
    ) -> AgentReply:
        is_consumable = product.category in NON_PRODUCTION_CATEGORIES
        daily_avg = averages.get(product.id, 0.0)
        pace, cover = assess_cover(snapshot.on_hand_qty, daily_avg)
        cover_val = None if math.isinf(cover) else round(cover, 1)
        at_risk = (not is_consumable) and has_sales_data and cover < LEAD_TIME_HOURS
        recommended = (
            max(math.ceil(pace * RESTOCK_COVER_HOURS - snapshot.on_hand_qty), 1) if at_risk else 0
        )
        status = "no-data" if not has_sales_data else ("at-risk" if at_risk else "no-risk")
        product_data: dict[str, Any] = {
            "product_id": product.id,
            "product_name": product.name,
            "category": product.category,
            "on_hand_qty": snapshot.on_hand_qty,
            "average_daily_sold": round(daily_avg, 1),
            "hourly_pace": round(pace, 1),
            "hours_of_cover": cover_val,
            "at_risk": at_risk,
            "recommended_qty": recommended,
        }
        data: dict[str, Any] = {"status": status, "product": product_data}
        if period_start and latest:
            data["period"] = {"start": period_start.isoformat(), "end": latest.isoformat()}

        if follow_up == "proceed":
            return AgentReply(_PROCEED_MESSAGE, data=data, ignored_params=ignored)

        if not has_sales_data:
            if follow_up == "why":
                answer = (
                    f"{product.name} 소진 시간 계산 근거입니다.\n"
                    f"- 산식: 소진 예상 시간 = 현재고 ÷ 최근 4주 시간당 평균 판매량 "
                    f"(일평균 ÷ 영업 {OPERATING_HOURS}시간)\n"
                    f"- 현재고는 {snapshot.on_hand_qty}개이지만 판매 데이터가 없어 판정할 수 없습니다."
                )
            elif follow_up == "detail":
                answer = (
                    f"{product.name} 재고 상세 내역입니다.\n"
                    f"- 카테고리: {product.category}, 현재고: {snapshot.on_hand_qty}개\n"
                    "- 최근 4주 판매 데이터가 없어 시간당 판매량과 안전재고를 계산할 수 없습니다."
                )
            else:
                answer = (
                    f"{product.name}의 현재고는 {snapshot.on_hand_qty}개이지만, "
                    "판매 데이터가 없어 소진 예상 시간을 판정할 수 없습니다."
                )
            return AgentReply(answer, data=data, ignored_params=ignored)

        assert period_start is not None and latest is not None
        cover_text = "판매 이력 없음(계산 불가)" if cover_val is None else f"약 {cover_val}시간분"

        if follow_up == "why":
            lines = [
                f"{product.name} 재고 계산 근거입니다.",
                f"- 산식: 소진 예상 시간 = 현재고 ÷ 최근 4주 시간당 평균 판매량 "
                f"(일평균 ÷ 영업 {OPERATING_HOURS}시간)",
                f"- 기준 기간: {period_start.isoformat()} ~ {latest.isoformat()}, "
                f"위험 기준 {LEAD_TIME_HOURS:.0f}시간 미만",
                f"- 대입값: 현재고 {snapshot.on_hand_qty}개 ÷ 시간당 {round(pace, 1)}개 "
                f"(일평균 {daily_avg:.1f}개) -> {cover_text}",
            ]
            if is_consumable:
                lines.append("- 참고: 소모품은 생산 소진 위험 평가 대상에서 제외됩니다.")
            elif at_risk:
                lines.append(
                    f"- 권장량 산출: {RESTOCK_COVER_HOURS:.0f}시간분 기준 {recommended}개 추가 생산 권장"
                )
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        if follow_up == "detail":
            safety_qty = math.ceil(pace * LEAD_TIME_HOURS)
            target_qty = math.ceil(pace * RESTOCK_COVER_HOURS)
            lines = [
                f"{product.name} 재고 상세 내역입니다 ({period_start.isoformat()} ~ {latest.isoformat()}).",
                f"- 분류: {product.category} / 현재고: {snapshot.on_hand_qty}개",
                f"- 최근 4주 판매 속도: 일평균 {daily_avg:.1f}개, 시간당 약 {round(pace, 1)}개",
                f"- 예상 소진 시간: {cover_text} (2시간 안전재고 {safety_qty}개, 4시간 목표재고 {target_qty}개)",
            ]
            if is_consumable:
                lines.append("- 상태: 소모품(생산 위험 평가 제외)")
            elif at_risk:
                lines.append(f"- 상태: 위험 ({recommended}개 추가 생산 권장)")
            else:
                lines.append("- 상태: 정상")
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        if is_consumable:
            cover_note = (
                f"시간당 약 {round(pace, 1)}개 사용 기준 약 {cover_val}시간분"
                if cover_val is not None
                else "최근 4주 사용 이력이 없어 소진 예상 시간을 계산할 수 없음"
            )
            answer = (
                f"{product.name}의 현재고는 {snapshot.on_hand_qty}개입니다 ({cover_note}). "
                "소모품은 생산 소진 위험 대상에서 제외됩니다."
            )
            return AgentReply(answer, data=data, ignored_params=ignored)

        if cover_val is None:
            answer = (
                f"{product.name}의 현재고는 {snapshot.on_hand_qty}개이며, "
                "최근 4주 판매 이력이 없어 소진 예상 시간을 계산할 수 없습니다."
            )
        elif at_risk:
            answer = (
                f"{product.name}의 현재고는 {snapshot.on_hand_qty}개, "
                f"시간당 약 {round(pace, 1)}개 판매로 약 {cover_val}시간 뒤 소진 예상입니다. "
                f"{recommended}개 추가 생산을 권장합니다."
            )
        else:
            answer = (
                f"{product.name}의 현재고는 {snapshot.on_hand_qty}개, "
                f"시간당 약 {round(pace, 1)}개 판매로 약 {cover_val}시간분입니다. "
                f"현재 {LEAD_TIME_HOURS:.0f}시간 기준 소진 위험은 없습니다."
            )
        return AgentReply(answer, data=data, ignored_params=ignored)

    def _answer_no_risk(
        self,
        inventory: list[tuple[InventorySnapshot, Product]],
        averages: dict[str, float],
        period_start: date,
        latest: date,
        *,
        follow_up: str | None,
        ignored: list[dict[str, Any]],
    ) -> AgentReply:
        data: dict[str, Any] = {
            "status": "no-risk",
            "period": {"start": period_start.isoformat(), "end": latest.isoformat()},
            "risks": [],
        }
        if follow_up == "proceed":
            return AgentReply(_PROCEED_MESSAGE, data=data, ignored_params=ignored)

        if not follow_up:
            return AgentReply(
                f"현재 {LEAD_TIME_HOURS:.0f}시간 안에 소진될 것으로 보이는 품목은 없습니다.",
                data=data,
                ignored_params=ignored,
            )

        cover_rows = self._production_cover_rows(inventory, averages)
        finite_rows = [row for row in cover_rows if not math.isinf(row[0])]

        if follow_up == "why":
            lines = [
                "소진 위험이 없는 계산 근거입니다.",
                f"- 산식: 소진 예상 시간 = 현재고 ÷ 최근 4주 시간당 평균 판매량 "
                f"(일평균 ÷ 영업 {OPERATING_HOURS}시간)",
                f"- 기준: {period_start.isoformat()} ~ {latest.isoformat()} (소모품 제외), "
                f"{LEAD_TIME_HOURS:.0f}시간 미만일 때 위험 판정",
            ]
            if finite_rows:
                min_cover, min_product, min_snap, min_daily, min_pace = finite_rows[0]
                lines.append(
                    f"- 판정 요약: 생산 대상 {len(cover_rows)}개 모두 {LEAD_TIME_HOURS:.0f}시간 이상 "
                    f"(최소 여유 {min_product.name}: 재고 {min_snap.on_hand_qty}개, "
                    f"일평균 {min_daily:.1f}개 -> 시간당 {round(min_pace, 1)}개, "
                    f"약 {round(min_cover, 1)}시간분)"
                )
            return AgentReply("\n".join(lines), data=data, ignored_params=ignored)

        lines = [
            f"전체 생산 품목별 재고·소진 예상 상세 내역입니다 "
            f"({period_start.isoformat()} ~ {latest.isoformat()}, 소모품 제외)."
        ]
        for cover, product, snapshot, daily_avg, pace in cover_rows:
            cover_text = "판매 이력 없음" if math.isinf(cover) else f"약 {round(cover, 1)}시간분"
            lines.append(
                f"- {product.name}: 재고 {snapshot.on_hand_qty}개, "
                f"일평균 {daily_avg:.1f}개 (시간당 {round(pace, 1)}개), {cover_text} (정상)"
            )
        return AgentReply("\n".join(lines), data=data, ignored_params=ignored)
