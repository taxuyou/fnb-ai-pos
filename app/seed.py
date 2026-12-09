"""Synthetic seed data. Every store, product and number here is made up.

The generator is deterministic for a given ``today`` and ``rng_seed``:

* 5 fictional stores and 14 generic bakery-cafe products
* 56 days of sales ending the day before ``today`` (weekday pattern, noise)
* one promotion week two weeks back, so one recommendation is visibly inflated
* the week before last year's Chuseok, for the "compare with last year's holiday" question
* an inventory snapshot with a few products close to running out
* one confirmed order per store from the previous day

Usage:  python -m app.seed [--reset] [--if-empty]
"""

from __future__ import annotations

import argparse
import asyncio
import random
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

from sqlalchemy import delete, func, select

from app.agents.production_agent import ProductionAgent
from app.config import get_settings
from app.db.models import (
    Alert,
    Base,
    ChatMessage,
    DailyChannelSales,
    DailyProductSales,
    InventorySnapshot,
    Order,
    OrderItem,
    OrderStatus,
    Product,
    SalesEvent,
    Store,
)
from app.db.session import SessionFactory, create_engine, create_schema, create_session_factory

HISTORY_DAYS = 56
DEFAULT_RNG_SEED = 20240501

# id, name, region, sales scale
STORES = (
    ("S001", "샘플 1호점 · 도심", "가상시 중앙구", 1.30),
    ("S002", "샘플 2호점 · 강변", "가상시 강변구", 1.05),
    ("S003", "샘플 3호점 · 대학가", "가상시 학원구", 0.95),
    ("S004", "샘플 4호점 · 주택가", "가상시 동산구", 0.80),
    ("S005", "샘플 5호점 · 역세권", "가상시 역전구", 1.15),
)

# id, name, category, unit price (KRW), orderable, base daily quantity
PRODUCTS = (
    ("P001", "모닝빵", "베이커리", 1800, True, 64),
    ("P002", "브라우니", "베이커리", 2000, True, 48),
    ("P003", "마들렌", "베이커리", 2300, True, 36),
    ("P004", "휘낭시에", "베이커리", 2200, True, 28),
    ("P005", "소금빵", "베이커리", 2800, True, 42),
    ("P006", "버터 크루아상", "베이커리", 3200, True, 30),
    ("P007", "블루베리 머핀", "베이커리", 3000, True, 24),
    ("P008", "치아바타", "베이커리", 3300, True, 20),
    ("P009", "햄 치즈 토스트", "푸드", 5200, True, 18),
    ("P010", "드립 커피", "음료", 3000, False, 110),
    ("P011", "콜드브루", "음료", 3800, False, 70),
    ("P012", "레몬 티", "음료", 4200, False, 26),
    ("P013", "종이 냅킨 200매", "소모품", 1500, True, 2),
    ("P014", "테이크아웃 컵 50입", "소모품", 4000, True, 3),
)

WEEKDAY_FACTOR = (0.90, 0.94, 0.98, 1.00, 1.10, 1.28, 1.22)  # Mon..Sun
CHANNEL_SHARE = {"in_store": 0.56, "takeout": 0.27, "delivery": 0.17}
ITEMS_PER_ORDER = 2.4
PROMO_FACTOR = 1.38
HOLIDAY_FACTOR = 1.55

# Chuseok (lunar 8/15) by year; the holiday week is the seven days before its eve.
CHUSEOK = {
    2023: date(2023, 9, 29),
    2024: date(2024, 9, 17),
    2025: date(2025, 10, 6),
    2026: date(2026, 9, 25),
    2027: date(2027, 9, 15),
    2028: date(2028, 10, 3),
    2029: date(2029, 9, 22),
    2030: date(2030, 9, 12),
}

# product id -> hours of cover left in the inventory snapshot (the rest are healthy)
LOW_STOCK_COVER_HOURS = {"P003": 0.6, "P005": 1.5, "P007": 1.8}


def _day_rows(
    rng: random.Random,
    store_id: str,
    scale: float,
    biz_date: date,
    factor: float,
    delivery_bias: float,
) -> tuple[list[DailyProductSales], list[DailyChannelSales]]:
    product_rows = []
    amount = 0
    units = 0
    for product_id, _name, category, price, _orderable, base in PRODUCTS:
        boost = factor if category == "베이커리" else 1.0 + (factor - 1.0) * 0.3
        quantity = max(
            round(
                base * scale * WEEKDAY_FACTOR[biz_date.weekday()] * boost * rng.uniform(0.92, 1.08)
            ),
            0,
        )
        is_supply = category == "소모품"
        perishable = category in {"베이커리", "푸드"}
        stockout = rng.random() < 0.05 and perishable
        product_rows.append(
            DailyProductSales(
                store_id=store_id,
                biz_date=biz_date,
                product_id=product_id,
                sold_qty=quantity,
                sales_amount=0 if is_supply else quantity * price,
                waste_qty=round(quantity * rng.uniform(0.02, 0.07)) if perishable else 0,
                stockout_minutes=rng.choice((30, 45, 60, 90)) if stockout else 0,
            )
        )
        if not is_supply:
            amount += quantity * price
            units += quantity

    shares = dict(CHANNEL_SHARE)
    shares["delivery"] += delivery_bias
    shares["in_store"] -= delivery_bias
    orders = units / ITEMS_PER_ORDER
    channel_rows = [
        DailyChannelSales(
            store_id=store_id,
            biz_date=biz_date,
            channel=channel,
            order_count=round(orders * share * rng.uniform(0.96, 1.04)),
            sales_amount=round(amount * share),
        )
        for channel, share in shares.items()
    ]
    return product_rows, channel_rows


async def seed_database(
    session_factory: SessionFactory,
    *,
    today: date | None = None,
    rng_seed: int = DEFAULT_RNG_SEED,
) -> dict[str, int]:
    """Insert the synthetic dataset. Returns row counts per table."""

    today = today or date.today()
    rng = random.Random(rng_seed)
    first_day = today - timedelta(days=HISTORY_DAYS)
    promo_start, promo_end = today - timedelta(days=16), today - timedelta(days=10)
    last_year = today.year - 1
    holiday_end = CHUSEOK.get(last_year, date(last_year, 9, 20)) - timedelta(days=2)
    holiday_start = holiday_end - timedelta(days=6)

    async with session_factory() as session:
        session.add_all(Store(id=i, name=n, region=r) for i, n, r, _ in STORES)
        session.add_all(
            Product(id=i, name=n, category=c, unit_price=p, is_orderable=o)
            for i, n, c, p, o, _ in PRODUCTS
        )
        session.add_all(
            [
                SalesEvent(
                    kind="promotion",
                    name="베이커리 할인 주간",
                    start_date=promo_start,
                    end_date=promo_end,
                ),
                SalesEvent(
                    kind="holiday",
                    name="작년 추석 연휴 전 주",
                    start_date=holiday_start,
                    end_date=holiday_end,
                ),
            ]
        )
        await session.flush()

        product_rows: list[DailyProductSales] = []
        channel_rows: list[DailyChannelSales] = []
        for store_id, _name, _region, scale in STORES:
            for offset in range(HISTORY_DAYS):
                day = first_day + timedelta(days=offset)
                factor = PROMO_FACTOR if promo_start <= day <= promo_end else 1.0
                # Delivery share drifts up over the eight weeks.
                bias = 0.05 * offset / HISTORY_DAYS
                products, channels = _day_rows(rng, store_id, scale, day, factor, bias)
                product_rows += products
                channel_rows += channels
            for offset in range(7):
                day = holiday_start + timedelta(days=offset)
                products, channels = _day_rows(rng, store_id, scale, day, HOLIDAY_FACTOR, 0.0)
                product_rows += products
                channel_rows += channels
        session.add_all(product_rows)
        session.add_all(channel_rows)

        snapshot_at = datetime.now(UTC)
        yesterday = today - timedelta(days=1)
        order_count = 0
        for store_id, _name, _region, scale in STORES:
            for product_id, _pname, category, _price, _orderable, base in PRODUCTS:
                if category == "음료":
                    continue
                hourly = base * scale / 14
                healthy = (
                    rng.uniform(60.0, 120.0) if category == "소모품" else rng.uniform(8.0, 13.0)
                )
                cover = LOW_STOCK_COVER_HOURS.get(product_id, healthy)
                session.add(
                    InventorySnapshot(
                        store_id=store_id,
                        product_id=product_id,
                        on_hand_qty=max(round(hourly * cover), 1),
                        updated_at=snapshot_at,
                    )
                )

            confirmed_at = datetime.combine(yesterday, datetime.min.time(), UTC).replace(hour=5)
            order = Order(
                id=str(uuid4()),
                store_id=store_id,
                option_id="option_last_week",
                option_label="1주 전 같은 요일",
                status=OrderStatus.CONFIRMED.value,
                risk_level="LOW",
                risk_summary="현재 수량은 예상 수요 범위 안입니다.",
                created_by="seed",
                confirmed_by="seed",
                created_at=confirmed_at,
                updated_at=confirmed_at,
                risk_checked_at=confirmed_at,
                confirmed_at=confirmed_at,
                # A confirmed order: the risk check covers the version that was confirmed.
                version=1,
                risk_checked_version=1,
                baseline_source="recommendation",
            )
            for product_id, pname, _category, price, orderable, base in PRODUCTS:
                if not orderable:
                    continue
                quantity = max(round(base * scale * WEEKDAY_FACTOR[yesterday.weekday()]), 1)
                order.items.append(
                    OrderItem(
                        product_id=product_id,
                        product_name=pname,
                        quantity=quantity,
                        baseline_quantity=quantity,
                        unit_price=price,
                    )
                )
            order.total_quantity = sum(item.quantity for item in order.items)
            order.total_amount = sum(item.quantity * item.unit_price for item in order.items)
            session.add(order)
            order_count += 1
        await session.flush()

        alerts = 0
        agent = ProductionAgent()
        for store_id, *_ in STORES:
            alerts += len(await agent.scan_and_alert(session, store_id))
        await session.commit()

    return {
        "stores": len(STORES),
        "products": len(PRODUCTS),
        "daily_product_sales": len(product_rows),
        "daily_channel_sales": len(channel_rows),
        "orders": order_count,
        "alerts": alerts,
    }


async def is_empty(session_factory: SessionFactory) -> bool:
    async with session_factory() as session:
        return not await session.scalar(select(func.count(Store.id)))


async def reset(session_factory: SessionFactory) -> None:
    """Delete every row, children first."""

    async with session_factory() as session:
        for model in (
            ChatMessage,
            Alert,
            OrderItem,
            Order,
            InventorySnapshot,
            DailyChannelSales,
            DailyProductSales,
            SalesEvent,
            Product,
            Store,
        ):
            await session.execute(delete(model))
        await session.commit()


async def _main() -> None:
    parser = argparse.ArgumentParser(description="Load the synthetic demo dataset.")
    parser.add_argument("--reset", action="store_true", help="delete existing rows first")
    parser.add_argument("--if-empty", action="store_true", help="do nothing if data exists")
    args = parser.parse_args()

    settings = get_settings()
    engine = create_engine(settings.database_url)
    session_factory = create_session_factory(engine)
    try:
        if settings.is_sqlite:
            await create_schema(engine)
        if args.reset:
            await reset(session_factory)
        elif args.if_empty and not await is_empty(session_factory):
            print("seed: data already present, nothing to do")
            return
        counts = await seed_database(session_factory)
        print("seed:", ", ".join(f"{table}={count}" for table, count in counts.items()))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    assert Base.metadata.tables  # models imported
    asyncio.run(_main())
