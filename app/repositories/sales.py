"""Read queries over the sales fact tables."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import DailyChannelSales, DailyProductSales, Product, SalesEvent


@dataclass(frozen=True)
class Totals:
    order_count: int
    sales_amount: int


@dataclass(frozen=True)
class ProductDay:
    product_id: str
    product_name: str
    category: str
    unit_price: int
    sold_qty: int
    waste_qty: int
    stockout_minutes: int


async def latest_biz_date(session: AsyncSession, store_id: str) -> date | None:
    return await session.scalar(
        select(func.max(DailyProductSales.biz_date)).where(DailyProductSales.store_id == store_id)
    )


async def orderable_sales_on(
    session: AsyncSession, store_id: str, biz_date: date
) -> list[ProductDay]:
    """Per-product sales of orderable items on one business date."""

    statement = (
        select(DailyProductSales, Product)
        .join(Product, Product.id == DailyProductSales.product_id)
        .where(
            DailyProductSales.store_id == store_id,
            DailyProductSales.biz_date == biz_date,
            Product.is_orderable.is_(True),
        )
        .order_by(Product.id)
    )
    return [
        ProductDay(
            product_id=product.id,
            product_name=product.name,
            category=product.category,
            unit_price=product.unit_price,
            sold_qty=sales.sold_qty,
            waste_qty=sales.waste_qty,
            stockout_minutes=sales.stockout_minutes,
        )
        for sales, product in (await session.execute(statement)).all()
    ]


async def orderable_qty_by_date(
    session: AsyncSession, store_id: str, dates: list[date]
) -> dict[date, int]:
    statement = (
        select(DailyProductSales.biz_date, func.sum(DailyProductSales.sold_qty))
        .join(Product, Product.id == DailyProductSales.product_id)
        .where(
            DailyProductSales.store_id == store_id,
            DailyProductSales.biz_date.in_(dates),
            Product.is_orderable.is_(True),
        )
        .group_by(DailyProductSales.biz_date)
    )
    return {biz_date: int(qty or 0) for biz_date, qty in (await session.execute(statement)).all()}


async def average_daily_sold(
    session: AsyncSession, store_id: str, start: date, end: date
) -> dict[str, float]:
    """Average units sold per day and product over ``[start, end]``."""

    days = max((end - start).days + 1, 1)
    statement = (
        select(DailyProductSales.product_id, func.sum(DailyProductSales.sold_qty))
        .where(
            DailyProductSales.store_id == store_id,
            DailyProductSales.biz_date.between(start, end),
        )
        .group_by(DailyProductSales.product_id)
    )
    return {
        product_id: float(qty or 0) / days
        for product_id, qty in (await session.execute(statement)).all()
    }


async def channel_totals(
    session: AsyncSession,
    store_id: str | None,
    start: date,
    end: date,
    channel: str | None = None,
) -> Totals:
    """Customer order count and sales amount. ``store_id=None`` sums all stores."""

    statement = select(
        func.coalesce(func.sum(DailyChannelSales.order_count), 0),
        func.coalesce(func.sum(DailyChannelSales.sales_amount), 0),
    ).where(DailyChannelSales.biz_date.between(start, end))
    if store_id:
        statement = statement.where(DailyChannelSales.store_id == store_id)
    if channel:
        statement = statement.where(DailyChannelSales.channel == channel)
    order_count, amount = (await session.execute(statement)).one()
    return Totals(int(order_count), int(amount))


async def channel_breakdown(
    session: AsyncSession, store_id: str, start: date, end: date
) -> dict[str, Totals]:
    statement = (
        select(
            DailyChannelSales.channel,
            func.sum(DailyChannelSales.order_count),
            func.sum(DailyChannelSales.sales_amount),
        )
        .where(
            DailyChannelSales.store_id == store_id,
            DailyChannelSales.biz_date.between(start, end),
        )
        .group_by(DailyChannelSales.channel)
    )
    return {
        channel: Totals(int(count or 0), int(amount or 0))
        for channel, count, amount in (await session.execute(statement)).all()
    }


async def daily_series(
    session: AsyncSession,
    store_id: str,
    start: date,
    end: date,
    channel: str | None = None,
) -> list[tuple[date, Totals]]:
    statement = (
        select(
            DailyChannelSales.biz_date,
            func.sum(DailyChannelSales.order_count),
            func.sum(DailyChannelSales.sales_amount),
        )
        .where(
            DailyChannelSales.store_id == store_id,
            DailyChannelSales.biz_date.between(start, end),
        )
        .group_by(DailyChannelSales.biz_date)
        .order_by(DailyChannelSales.biz_date)
    )
    if channel:
        statement = statement.where(DailyChannelSales.channel == channel)
    return [
        (biz_date, Totals(int(count or 0), int(amount or 0)))
        for biz_date, count, amount in (await session.execute(statement)).all()
    ]


async def top_products(
    session: AsyncSession,
    store_id: str,
    start: date,
    end: date,
    limit: int = 5,
    *,
    order_by: str = "quantity",
) -> list[tuple[str, int, int]]:
    """``(product name, units sold, sales amount)`` ordered by units sold or sales amount."""

    sold = func.sum(DailyProductSales.sold_qty)
    amount = func.sum(DailyProductSales.sales_amount)
    rank_expr = amount if order_by == "sales" else sold
    statement = (
        select(Product.name, sold, amount)
        .join(Product, Product.id == DailyProductSales.product_id)
        .where(
            DailyProductSales.store_id == store_id,
            DailyProductSales.biz_date.between(start, end),
        )
        .group_by(Product.id, Product.name)
        .order_by(rank_expr.desc(), Product.id)
        .limit(limit)
    )
    return [
        (name, int(qty or 0), int(sales_amt or 0))
        for name, qty, sales_amt in (await session.execute(statement)).all()
    ]


async def promotion_on(session: AsyncSession, biz_date: date) -> str | None:
    """Name of a promotion running on ``biz_date``, if any."""

    return await session.scalar(
        select(SalesEvent.name)
        .where(
            SalesEvent.kind == "promotion",
            SalesEvent.start_date <= biz_date,
            SalesEvent.end_date >= biz_date,
        )
        .order_by(SalesEvent.id)
        .limit(1)
    )


async def promotions_between(session: AsyncSession, start: date, end: date) -> list[SalesEvent]:
    """Promotions that overlap ``[start, end]``."""

    statement = (
        select(SalesEvent)
        .where(
            SalesEvent.kind == "promotion",
            SalesEvent.start_date <= end,
            SalesEvent.end_date >= start,
        )
        .order_by(SalesEvent.start_date)
    )
    return list((await session.scalars(statement)).all())


async def holiday_period(session: AsyncSession, name: str, before: date) -> SalesEvent | None:
    """The most recent holiday period whose name contains ``name`` and ended before ``before``."""

    return await session.scalar(
        select(SalesEvent)
        .where(
            SalesEvent.kind == "holiday",
            SalesEvent.name.contains(name, autoescape=True),
            SalesEvent.end_date < before,
        )
        .order_by(SalesEvent.start_date.desc())
        .limit(1)
    )


@dataclass(frozen=True)
class ProductTotals:
    product_id: str
    name: str
    category: str
    sold_qty: int
    sales_amount: int
    waste_qty: int


async def product_totals(
    session: AsyncSession, store_id: str, start: date, end: date
) -> dict[str, ProductTotals]:
    """Aggregate only recorded products, so missing history is distinguishable from zero."""

    statement = (
        select(
            Product.id,
            Product.name,
            Product.category,
            func.sum(DailyProductSales.sold_qty),
            func.sum(DailyProductSales.sales_amount),
            func.sum(DailyProductSales.waste_qty),
        )
        .join(DailyProductSales, DailyProductSales.product_id == Product.id)
        .where(
            DailyProductSales.store_id == store_id, DailyProductSales.biz_date.between(start, end)
        )
        .group_by(Product.id, Product.name, Product.category)
    )
    return {row[0]: ProductTotals(*row) for row in await session.execute(statement)}


async def stockout_names_on(session: AsyncSession, store_id: str, day: date) -> list[str]:
    statement = (
        select(Product.name)
        .join(DailyProductSales, DailyProductSales.product_id == Product.id)
        .where(
            DailyProductSales.store_id == store_id,
            DailyProductSales.biz_date == day,
            DailyProductSales.stockout_minutes > 0,
        )
        .order_by(Product.id)
    )
    return list(await session.scalars(statement))
