"""Expose selected read tools as store and head-office reports."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tools import InvalidArguments, ToolContext
from app.api.deps import Actor, get_actor, get_session, require_store
from app.db.models import Store
from app.repositories import sales

router = APIRouter(prefix="/api/v1/stores", tags=["reports"])

STORE_REPORTS = {
    "sales-comparison": "get_sales_comparison",
    "channels": "get_channel_breakdown",
    "sales-trend": "get_sales_trend",
    "product-ranking": "get_product_ranking",
    "waste": "get_waste_summary",
    "inventory-cover": "get_inventory_cover",
    "holiday-comparison": "compare_holiday_sales",
}


class ReadQueryRoute(APIRoute):
    """Report invalid query fields using the API's error envelope."""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as error:
                issues = error.errors()
                if not all(issue["loc"][0] == "query" for issue in issues):
                    raise
                message = "; ".join(f"{issue['loc'][-1]}: {issue['msg']}" for issue in issues)
                raise HTTPException(
                    422, detail={"code": "invalid_arguments", "message": message}
                ) from error

        return handle


async def run_report(
    request: Request,
    report: str,
    reports: dict[str, str],
    actor: Actor,
    session: AsyncSession,
    store: Store | None = None,
) -> dict[str, Any]:
    tool = reports.get(report)
    if tool is None:
        raise HTTPException(
            404, detail={"code": "report_not_found", "message": "리포트를 찾을 수 없습니다."}
        )

    arguments = {}
    for field in request.query_params:
        values = request.query_params.getlist(field)
        arguments[field] = (
            values if field in {"product_ids", "product_names"} or len(values) > 1 else values[0]
        )

    if store is None:
        # HQ reports span all stores. Anchor the context to the first active store, if any.
        store_id = (
            await session.scalar(
                select(Store.id).where(Store.is_active.is_(True)).order_by(Store.id).limit(1)
            )
            or ""
        )
    else:
        store_id = store.id
    context = ToolContext(
        session=session,
        store_id=store_id,
        role=actor.role,
        today=await request.app.state.order_agent.target_date(session, store_id),
        latest_biz_date=await sales.latest_biz_date(session, store_id),
    )
    try:
        output = await request.app.state.tool_registry.execute(context, tool, arguments)
    except InvalidArguments as error:
        raise HTTPException(422, detail={"code": error.reason, "message": error.detail}) from error
    result = {"report": report, "tool": tool, "data": output.model_dump(mode="json")}
    if store is not None:
        result["store_id"] = store.id
    return result


@router.get("/{store_id}/reports/{report}")
async def store_report(
    report: str,
    request: Request,
    actor: Actor = Depends(get_actor),
    store: Store = Depends(require_store),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    return await run_report(request, report, STORE_REPORTS, actor, session, store)
