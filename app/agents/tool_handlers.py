"""Read/propose tool handlers exposed to the registry."""

from __future__ import annotations

import math
from datetime import timedelta
from typing import TYPE_CHECKING

from app.agents import tool_schemas as schemas
from app.agents.production_agent import (
    LEAD_TIME_HOURS,
    NON_PRODUCTION_CATEGORIES,
    RESTOCK_COVER_HOURS,
    URGENT_HOURS,
    assess_cover,
)
from app.agents.tool_handlers_drafts import get_active_draft, propose_draft_patch
from app.agents.tool_handlers_orders import (
    compare_holiday_sales,
    get_order_options,
    propose_order_draft,
)
from app.agents.tool_handlers_sales import (
    get_channel_breakdown,
    get_product_ranking,
    get_sales_comparison,
    get_sales_trend,
    get_waste_summary,
)
from app.db.models import Product
from app.repositories import catalog, hq, sales

if TYPE_CHECKING:
    from app.agents.tools import ToolContext

__all__ = [
    "resolve_products",
    "get_sales_comparison",
    "get_channel_breakdown",
    "get_sales_trend",
    "get_product_ranking",
    "get_waste_summary",
    "get_inventory_cover",
    "get_order_options",
    "compare_holiday_sales",
    "get_active_draft",
    "propose_order_draft",
    "propose_draft_patch",
    "get_hq_summary",
    "get_hq_store_ranking",
]


def _product_ref(product: Product) -> schemas.ProductRef:
    return schemas.ProductRef(
        product_id=product.id,
        name=product.name,
        category=product.category,
        is_orderable=product.is_orderable,
    )


def _resolve_names(names: list[str], products: list[Product]) -> schemas.ResolveProductsOutput:
    result = schemas.ResolveProductsOutput(matched=[], ambiguous=[], unmatched=[])
    normalized = [("".join(product.name.split()), product) for product in products]
    seen = set()
    for query in names:
        key = "".join(query.split())
        if key in seen:
            continue
        seen.add(key)
        exact = [p for name, p in normalized if name == key]
        matches = exact or [p for name, p in normalized if key and key in name]
        if len(matches) == 1 and (exact or len(key) >= 2):
            result.matched.append(
                schemas.ResolvedProduct(query=query, **_product_ref(matches[0]).model_dump())
            )
        elif len(matches) > 1:
            result.ambiguous.append(
                schemas.AmbiguousProduct(query=query, candidates=[_product_ref(p) for p in matches])
            )
        else:
            result.unmatched.append(query)
    return result


async def resolve_products(
    context: ToolContext, payload: schemas.ResolveProductsInput
) -> schemas.ResolveProductsOutput:
    return _resolve_names(payload.names, await catalog.list_products(context.session))


async def get_inventory_cover(
    context: ToolContext, payload: schemas.InventoryCoverInput
) -> schemas.InventoryCoverOutput:
    latest = context.latest_biz_date
    result = schemas.InventoryCoverOutput(
        status="no_data",
        as_of=latest,
        lead_time_hours=LEAD_TIME_HOURS,
        excluded_categories=sorted(NON_PRODUCTION_CATEGORIES),
    )
    inventory = await catalog.inventory_with_products(context.session, context.store_id)
    eligible = {
        product.id for _, product in inventory if product.category not in NON_PRODUCTION_CATEGORIES
    }
    requested = set(payload.product_ids or [])
    unmatched = [pid for pid in payload.product_ids or [] if pid not in eligible]
    if payload.product_names:
        resolved = _resolve_names(
            payload.product_names, await catalog.list_products(context.session)
        )
        for row in resolved.matched:
            if row.product_id in eligible:
                requested.add(row.product_id)
            else:
                unmatched.append(row.query)
        unmatched.extend(row.query for row in resolved.ambiguous)
        unmatched.extend(resolved.unmatched)
    result.unmatched = list(dict.fromkeys(unmatched))
    filtered = payload.product_ids is not None or payload.product_names is not None
    averages = (
        await sales.average_daily_sold(
            context.session, context.store_id, latest - timedelta(days=27), latest
        )
        if latest
        else {}
    )
    rows = []
    for snapshot, product in inventory:
        if product.id not in eligible or (filtered and product.id not in requested):
            continue
        daily = averages.get(product.id, 0.0)
        pace, hours = assess_cover(snapshot.on_hand_qty, daily)
        recommended = 0
        if hours < LEAD_TIME_HOURS:
            risk = "HIGH" if hours < URGENT_HOURS else "MEDIUM"
            recommended = max(math.ceil(pace * RESTOCK_COVER_HOURS - snapshot.on_hand_qty), 1)
            result.risk_count += 1
        else:
            risk = "NO_DATA" if math.isinf(hours) else "NONE"
        rows.append(
            (
                hours,
                schemas.CoverRow(
                    **_product_ref(product).model_dump(),
                    on_hand_qty=snapshot.on_hand_qty,
                    daily_avg_sold=round(daily, 1),
                    hourly_pace=round(pace, 1),
                    hours_of_cover=None if math.isinf(hours) else round(hours, 1),
                    risk=risk,
                    recommended_qty=recommended,
                ),
            )
        )
    if result.risk_count:
        result.status = "risk"
    elif any(row.risk == "NONE" for _, row in rows):
        result.status = "no_risk"
    rows.sort(key=lambda pair: (pair[0], pair[1].product_id))
    result.items = [
        row for _, row in rows if not payload.only_risk or row.risk in {"HIGH", "MEDIUM"}
    ]
    return result


async def get_hq_summary(
    context: ToolContext, payload: schemas.HqSummaryInput
) -> schemas.HqSummaryOutput:
    return schemas.HqSummaryOutput(**hq.summarize(await hq.store_rows(context.session)))


async def get_hq_store_ranking(
    context: ToolContext, payload: schemas.HqStoreRankingInput
) -> schemas.HqStoreRankingOutput:
    rows = await hq.store_rows(context.session)
    metric = (
        "sales_change_vs_last_week_pct" if payload.metric == "sales_change_pct" else payload.metric
    )
    sign = -1 if payload.order == "top" else 1
    rows.sort(key=lambda row: (row[metric] is None, sign * (row[metric] or 0), row["store_id"]))
    result = schemas.HqStoreRankingOutput(metric=payload.metric, order=payload.order)
    for rank, row in enumerate(rows[: payload.limit], 1):
        fields = {
            key: value for key, value in row.items() if key in schemas.HqStoreRow.model_fields
        }
        result.rows.append(schemas.HqStoreRow(rank=rank, **fields))
    return result
