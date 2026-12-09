"""Read and write queries for stores, products, inventory, alerts and chat turns."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Alert,
    AlertStatus,
    InventorySnapshot,
    Order,
    OrderStatus,
    Product,
    Store,
)

# ── stores and products ──────────────────────────────────────────────────


async def list_stores(session: AsyncSession) -> list[Store]:
    statement = select(Store).where(Store.is_active.is_(True)).order_by(Store.id)
    return list((await session.scalars(statement)).all())


async def get_store(session: AsyncSession, store_id: str) -> Store | None:
    return await session.get(Store, store_id)


async def list_products(
    session: AsyncSession, *, category: str | None = None, orderable_only: bool = False
) -> list[Product]:
    statement = select(Product).where(Product.is_active.is_(True)).order_by(Product.id)
    if category:
        statement = statement.where(Product.category == category)
    if orderable_only:
        statement = statement.where(Product.is_orderable.is_(True))
    return list((await session.scalars(statement)).all())


# ── inventory ────────────────────────────────────────────────────────────


async def inventory_with_products(
    session: AsyncSession, store_id: str
) -> list[tuple[InventorySnapshot, Product]]:
    statement = (
        select(InventorySnapshot, Product)
        .join(Product, Product.id == InventorySnapshot.product_id)
        .where(InventorySnapshot.store_id == store_id)
        .order_by(Product.id)
    )
    return [(row[0], row[1]) for row in (await session.execute(statement)).all()]


# ── alerts ───────────────────────────────────────────────────────────────


async def list_alerts(
    session: AsyncSession, store_id: str, *, status: str | None = None
) -> list[Alert]:
    statement = select(Alert).where(Alert.store_id == store_id).order_by(Alert.id.desc())
    if status:
        statement = statement.where(Alert.status == status)
    return list((await session.scalars(statement)).all())


async def open_alert_for_product(
    session: AsyncSession, store_id: str, alert_type: str, product_id: str
) -> Alert | None:
    return await session.scalar(
        select(Alert).where(
            Alert.store_id == store_id,
            Alert.alert_type == alert_type,
            Alert.product_id == product_id,
            Alert.status == AlertStatus.OPEN.value,
        )
    )


async def open_alert_counts(session: AsyncSession) -> dict[str, int]:
    statement = (
        select(Alert.store_id, func.count(Alert.id))
        .where(Alert.status == AlertStatus.OPEN.value)
        .group_by(Alert.store_id)
    )
    return {store_id: int(count) for store_id, count in (await session.execute(statement)).all()}


# ── orders (read side for the head-office summary) ───────────────────────


async def get_order_for_store(session: AsyncSession, order_id: str, store_id: str) -> Order | None:
    """Read one order only when it belongs to ``store_id``."""

    return await session.scalar(
        select(Order).where(Order.id == order_id, Order.store_id == store_id)
    )


async def order_status_counts(session: AsyncSession) -> dict[str, dict[str, int]]:
    """``{store_id: {status: count}}`` over all orders."""

    statement = select(Order.store_id, Order.status, func.count(Order.id)).group_by(
        Order.store_id, Order.status
    )
    counts: dict[str, dict[str, int]] = {}
    for store_id, status, count in (await session.execute(statement)).all():
        counts.setdefault(store_id, {})[status] = int(count)
    return counts


async def latest_confirmed_at(session: AsyncSession) -> dict[str, datetime]:
    statement = (
        select(Order.store_id, func.max(Order.confirmed_at))
        .where(Order.status == OrderStatus.CONFIRMED.value)
        .group_by(Order.store_id)
    )
    return {store_id: at for store_id, at in (await session.execute(statement)).all() if at}


async def product_names_by_id(session: AsyncSession, product_ids: set[str]) -> dict[str, str]:
    statement = select(Product.id, Product.name).where(Product.id.in_(product_ids))
    return {product_id: name for product_id, name in await session.execute(statement)}
