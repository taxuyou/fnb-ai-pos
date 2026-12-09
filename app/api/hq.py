"""Head-office API: a read-only summary across stores."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import pct_change
from app.api.deps import Actor, get_session, require_hq
from app.api.formatting import iso
from app.db.models import OrderStatus
from app.repositories import catalog, sales

router = APIRouter(prefix="/api/hq", tags=["hq"])


async def _store_rows(session: AsyncSession) -> list[dict[str, Any]]:
    order_counts = await catalog.order_status_counts(session)
    confirmed_at = await catalog.latest_confirmed_at(session)
    alert_counts = await catalog.open_alert_counts(session)
    rows = []
    for store in await catalog.list_stores(session):
        latest = await sales.latest_biz_date(session, store.id)
        today = before = sales.Totals(0, 0)
        if latest:
            week_ago = latest - timedelta(days=7)
            today = await sales.channel_totals(session, store.id, latest, latest)
            before = await sales.channel_totals(session, store.id, week_ago, week_ago)
        counts = order_counts.get(store.id, {})
        rows.append(
            {
                "store_id": store.id,
                "store_name": store.name,
                "region": store.region,
                "biz_date": latest.isoformat() if latest else None,
                "sales_amount": today.sales_amount,
                "order_count": today.order_count,
                "sales_change_vs_last_week_pct": pct_change(
                    today.sales_amount, before.sales_amount
                ),
                "orders_in_progress": counts.get(OrderStatus.DRAFT.value, 0)
                + counts.get(OrderStatus.RISK_CHECKED.value, 0),
                "orders_confirmed": counts.get(OrderStatus.CONFIRMED.value, 0),
                "last_confirmed_at": iso(confirmed_at.get(store.id)),
                "open_alerts": alert_counts.get(store.id, 0),
            }
        )
    return rows


@router.get("/stores")
async def hq_stores(
    _actor: Actor = Depends(require_hq), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Per-store sales, purchase-order progress and open alerts."""

    return {"stores": await _store_rows(session)}


@router.get("/summary")
async def hq_summary(
    _actor: Actor = Depends(require_hq), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Totals across all stores."""

    rows = await _store_rows(session)
    sales_total = sum(row["sales_amount"] for row in rows)
    return {
        "store_count": len(rows),
        "sales_amount": sales_total,
        "customer_order_count": sum(row["order_count"] for row in rows),
        "orders_in_progress": sum(row["orders_in_progress"] for row in rows),
        "orders_confirmed": sum(row["orders_confirmed"] for row in rows),
        "open_alerts": sum(row["open_alerts"] for row in rows),
        "stores_with_alerts": sum(1 for row in rows if row["open_alerts"]),
        "top_store": max(rows, key=lambda row: row["sales_amount"])["store_name"] if rows else None,
    }
