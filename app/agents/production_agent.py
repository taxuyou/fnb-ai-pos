"""Production agent: finds products about to run out and raises alerts.

Risk is measured in hours of cover: on-hand quantity divided by the average
hourly sales pace of the last four weeks. A product with less cover than the
lead time needed to restock it is at risk.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import AgentReply
from app.db.models import Alert, AlertStatus
from app.orchestration.trace import IntentResult
from app.repositories import catalog, sales

OPERATING_HOURS = 14  # 08:00-22:00
LEAD_TIME_HOURS = 2.0  # cover below this is a risk
URGENT_HOURS = 1.0  # cover below this is urgent
RESTOCK_COVER_HOURS = 4.0  # recommended quantity restores this much cover
STOCKOUT_ALERT = "STOCKOUT_RISK"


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


class ProductionAgent:
    async def assess(self, session: AsyncSession, store_id: str) -> list[StockRisk]:
        latest = await sales.latest_biz_date(session, store_id)
        if latest is None:
            return []
        averages = await sales.average_daily_sold(
            session, store_id, latest - timedelta(days=27), latest
        )
        risks = []
        for snapshot, product in await catalog.inventory_with_products(session, store_id):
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
        self, session: AsyncSession, store_id: str, _intent: IntentResult
    ) -> AgentReply:
        risks = await self.assess(session, store_id)
        if not risks:
            return AgentReply(
                f"현재 {LEAD_TIME_HOURS:.0f}시간 안에 소진될 것으로 보이는 품목은 없습니다."
            )
        lines = [f"{LEAD_TIME_HOURS:.0f}시간 안에 소진될 수 있는 품목 {len(risks)}개입니다."]
        for risk in risks:
            lines.append(
                f"- {risk.product_name}: 재고 {risk.on_hand_qty}개, 약 {risk.hours_of_cover}시간분 "
                f"→ {risk.recommended_qty}개 추가 생산 권장"
            )
        return AgentReply("\n".join(lines), data={"risks": [asdict(risk) for risk in risks]})
