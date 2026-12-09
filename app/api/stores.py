"""Store-side read API: stores, products, inventory, alerts, sales summary."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import pct_change
from app.agents.production_agent import (
    LEAD_TIME_HOURS,
    NON_PRODUCTION_CATEGORIES,
    assess_cover,
)
from app.agents.sales_agent import CHANNEL_LABELS
from app.api.deps import Actor, get_actor, get_session, require_store, require_store_owner
from app.api.formatting import iso
from app.db.models import Alert, AlertStatus, Store
from app.repositories import catalog, sales

router = APIRouter(prefix="/api/v1", tags=["stores"])


def _alert_view(alert: Alert) -> dict[str, Any]:
    return {
        "id": alert.id,
        "store_id": alert.store_id,
        "alert_type": alert.alert_type,
        "severity": alert.severity,
        "product_id": alert.product_id,
        "title": alert.title,
        "message": alert.message,
        "status": alert.status,
        "created_at": iso(alert.created_at),
        "acknowledged_at": iso(alert.acknowledged_at),
        "acknowledged_by": alert.acknowledged_by,
    }


@router.get("/stores")
async def list_stores(
    _actor: Actor = Depends(get_actor), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    stores = await catalog.list_stores(session)
    return {"stores": [{"id": s.id, "name": s.name, "region": s.region} for s in stores]}


@router.get("/stores/{store_id}")
async def get_store(
    store: Store = Depends(require_store), _actor: Actor = Depends(get_actor)
) -> dict[str, Any]:
    return {"id": store.id, "name": store.name, "region": store.region}


@router.get("/stores/{store_id}/products")
async def list_products(
    category: str | None = None,
    orderable: bool = False,
    _store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    products = await catalog.list_products(session, category=category, orderable_only=orderable)
    return {
        "products": [
            {
                "id": p.id,
                "name": p.name,
                "category": p.category,
                "unit_price": p.unit_price,
                "is_orderable": p.is_orderable,
            }
            for p in products
        ]
    }


@router.get("/stores/{store_id}/inventory")
async def get_inventory(
    store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """On-hand quantity per product with hours of cover at the recent sales pace."""

    latest = await sales.latest_biz_date(session, store.id)
    averages = (
        await sales.average_daily_sold(session, store.id, latest - timedelta(days=27), latest)
        if latest
        else {}
    )
    items = []
    for snapshot, product in await catalog.inventory_with_products(session, store.id):
        pace, cover = assess_cover(snapshot.on_hand_qty, averages.get(product.id, 0.0))
        items.append(
            {
                "product_id": product.id,
                "product_name": product.name,
                "category": product.category,
                "on_hand_qty": snapshot.on_hand_qty,
                "hourly_pace": round(pace, 1),
                "hours_of_cover": None if cover == float("inf") else round(cover, 1),
                # Stock needed to last through the restock lead time at the recent pace.
                "safety_stock_qty": math.ceil(pace * LEAD_TIME_HOURS),
                # Supplies are not produced in store, so they carry no production risk.
                "at_risk": product.category not in NON_PRODUCTION_CATEGORIES
                and cover < LEAD_TIME_HOURS,
                "updated_at": iso(snapshot.updated_at),
            }
        )
    return {"store_id": store.id, "lead_time_hours": LEAD_TIME_HOURS, "items": items}


@router.get("/stores/{store_id}/alerts")
async def list_alerts(
    status: str | None = Query(default=None, pattern="^(OPEN|ACKNOWLEDGED)$"),
    store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    alerts = await catalog.list_alerts(session, store.id, status=status)
    return {"store_id": store.id, "alerts": [_alert_view(alert) for alert in alerts]}


@router.post("/stores/{store_id}/alerts/scan")
async def scan_alerts(
    request: Request,
    _actor: Actor = Depends(require_store_owner),
    store: Store = Depends(require_store),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Check stock-out risk now and open alerts for newly at-risk products."""

    created = await request.app.state.production_agent.scan_and_alert(session, store.id)
    await session.commit()
    return {"store_id": store.id, "created": [_alert_view(alert) for alert in created]}


@router.post("/alerts/{alert_id}/ack")
async def acknowledge_alert(
    alert_id: int,
    actor: Actor = Depends(require_store_owner),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    alert = await session.get(Alert, alert_id)
    if alert is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "alert_not_found", "message": "알림을 찾을 수 없습니다."},
        )
    if alert.status == AlertStatus.ACKNOWLEDGED.value:
        raise HTTPException(
            status_code=409,
            detail={"code": "already_acknowledged", "message": "이미 확인한 알림입니다."},
        )
    alert.status = AlertStatus.ACKNOWLEDGED.value
    alert.acknowledged_at = datetime.now(UTC)
    alert.acknowledged_by = actor.user_id
    await session.commit()
    return _alert_view(alert)


@router.get("/stores/{store_id}/sales/summary")
async def sales_summary(
    store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Latest business day against the same weekday a week earlier."""

    latest = await sales.latest_biz_date(session, store.id)
    if latest is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "no_sales_data", "message": "매출 데이터가 없습니다."},
        )
    week_ago = latest - timedelta(days=7)
    today = await sales.channel_totals(session, store.id, latest, latest)
    before = await sales.channel_totals(session, store.id, week_ago, week_ago)
    return {
        "store_id": store.id,
        "biz_date": latest.isoformat(),
        "sales_amount": today.sales_amount,
        "order_count": today.order_count,
        "sales_change_vs_last_week_pct": pct_change(today.sales_amount, before.sales_amount),
        "order_count_change_vs_last_week_pct": pct_change(today.order_count, before.order_count),
    }


@router.get("/stores/{store_id}/sales/overview")
async def sales_overview(
    days: int = Query(default=14, ge=7, le=28),
    store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Daily sales, channel mix and best sellers for the last ``days`` business days."""

    latest = await sales.latest_biz_date(session, store.id)
    if latest is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "no_sales_data", "message": "매출 데이터가 없습니다."},
        )
    start = latest - timedelta(days=days - 1)
    series = await sales.daily_series(session, store.id, start, latest)
    channels = await sales.channel_breakdown(session, store.id, start, latest)
    total_orders = sum(totals.order_count for totals in channels.values()) or 1
    return {
        "store_id": store.id,
        "start_date": start.isoformat(),
        "end_date": latest.isoformat(),
        "sales_amount": sum(totals.sales_amount for _day, totals in series),
        "order_count": sum(totals.order_count for _day, totals in series),
        "series": [
            {
                "date": day.isoformat(),
                "sales_amount": totals.sales_amount,
                "order_count": totals.order_count,
            }
            for day, totals in series
        ],
        "channels": [
            {
                "channel": channel,
                "label": label,
                "order_count": channels[channel].order_count,
                "sales_amount": channels[channel].sales_amount,
                "share_pct": round(channels[channel].order_count / total_orders * 100, 1),
            }
            for channel, label in CHANNEL_LABELS.items()
            if channel in channels
        ],
        "top_products": [
            {"name": name, "quantity": quantity, "sales_amount": amount}
            for name, quantity, amount in await sales.top_products(session, store.id, start, latest)
        ],
        "promotions": [
            {
                "name": event.name,
                "start_date": event.start_date.isoformat(),
                "end_date": event.end_date.isoformat(),
            }
            for event in await sales.promotions_between(session, start, latest)
        ],
    }
