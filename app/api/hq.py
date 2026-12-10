"""Head-office API: a read-only summary across stores."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Actor, get_approval, get_session, require_hq
from app.api.orders import order_view
from app.api.reports import ReadQueryRoute, run_report
from app.api.stores import alert_view
from app.db.models import Alert, AlertStatus, Order, OrderStatus, Store
from app.repositories import hq
from app.workflows.order_approval import OrderApprovalService

router = APIRouter(prefix="/api/hq", tags=["hq"])


@router.get("/stores")
async def hq_stores(
    _actor: Actor = Depends(require_hq), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Per-store sales, purchase-order progress and open alerts."""

    return {"stores": await hq.store_rows(session)}


@router.get("/summary")
async def hq_summary(
    _actor: Actor = Depends(require_hq), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Totals across all stores."""

    return hq.summarize(await hq.store_rows(session))


HQ_REPORTS = {"summary": "get_hq_summary", "store-ranking": "get_hq_store_ranking"}


@router.get("/reports/{report}")
async def hq_report(
    report: str,
    request: Request,
    actor: Actor = Depends(require_hq),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return await run_report(request, report, HQ_REPORTS, actor, session)


feeds = APIRouter(route_class=ReadQueryRoute)


@feeds.get("/alerts")
async def hq_alerts(
    status: Literal["open", "acknowledged", "all"] = "open",
    limit: int = Query(50, ge=1, le=200),
    _actor: Actor = Depends(require_hq),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    statement = (
        select(Alert, Store.name)
        .join(Store, Store.id == Alert.store_id)
        .order_by(Alert.created_at.desc(), Alert.id.desc())
        .limit(limit)
    )
    if status != "all":
        statement = statement.where(Alert.status == AlertStatus(status.upper()).value)
    rows = await session.execute(statement)
    return {"alerts": [{**alert_view(alert), "store_name": name} for alert, name in rows]}


@feeds.get("/orders")
async def hq_orders(
    status: OrderStatus | None = None,
    limit: int = Query(50, ge=1, le=200),
    _actor: Actor = Depends(require_hq),
    approval: OrderApprovalService = Depends(get_approval),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    statement = (
        select(Order, Store.name)
        .join(Store, Store.id == Order.store_id)
        .order_by(Order.created_at.desc(), Order.id)
        .limit(limit)
    )
    if status is not None:
        statement = statement.where(Order.status == status.value)
    rows = await session.execute(statement)
    return {"orders": [{**order_view(order, approval), "store_name": name} for order, name in rows]}


router.include_router(feeds)
