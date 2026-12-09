"""Operational tables: stores, products, sales facts, inventory, orders, alerts, chat.

Column types are portable so the same models run on PostgreSQL (Docker) and
SQLite (tests, quick local run). Amounts are integer KRW.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class OrderStatus(StrEnum):
    """Order approval states. An order row is a draft until it is confirmed."""

    DRAFT = "DRAFT"
    RISK_CHECKED = "RISK_CHECKED"
    CONFIRMED = "CONFIRMED"


class AlertStatus(StrEnum):
    OPEN = "OPEN"
    ACKNOWLEDGED = "ACKNOWLEDGED"


class SalesChannel(StrEnum):
    IN_STORE = "in_store"
    TAKEOUT = "takeout"
    DELIVERY = "delivery"


class Store(Base):
    __tablename__ = "stores"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    region: Mapped[str] = mapped_column(String(40))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(20), index=True)
    unit_price: Mapped[int] = mapped_column(Integer)
    # Orderable items arrive through the daily purchase order to the supplier.
    is_orderable: Mapped[bool] = mapped_column(Boolean, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class DailyProductSales(Base):
    """One row per store, business date and product."""

    __tablename__ = "daily_product_sales"
    __table_args__ = (
        UniqueConstraint("store_id", "biz_date", "product_id", name="uq_product_sales_day"),
        Index("ix_product_sales_store_date", "store_id", "biz_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    biz_date: Mapped[date] = mapped_column(Date)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    sold_qty: Mapped[int] = mapped_column(Integer, default=0)
    sales_amount: Mapped[int] = mapped_column(Integer, default=0)
    waste_qty: Mapped[int] = mapped_column(Integer, default=0)
    stockout_minutes: Mapped[int] = mapped_column(Integer, default=0)


class DailyChannelSales(Base):
    """One row per store, business date and sales channel (customer orders)."""

    __tablename__ = "daily_channel_sales"
    __table_args__ = (
        UniqueConstraint("store_id", "biz_date", "channel", name="uq_channel_sales_day"),
        Index("ix_channel_sales_store_date", "store_id", "biz_date"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    biz_date: Mapped[date] = mapped_column(Date)
    channel: Mapped[str] = mapped_column(String(16))
    order_count: Mapped[int] = mapped_column(Integer, default=0)
    sales_amount: Mapped[int] = mapped_column(Integer, default=0)


class SalesEvent(Base):
    """A dated period that distorts normal sales: a promotion or a holiday week."""

    __tablename__ = "sales_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(16))  # promotion | holiday
    name: Mapped[str] = mapped_column(String(80))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)


class InventorySnapshot(Base):
    """Current on-hand quantity per store and product."""

    __tablename__ = "inventory_snapshots"
    __table_args__ = (
        UniqueConstraint("store_id", "product_id", name="uq_inventory_store_product"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    on_hand_qty: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Order(Base):
    """A purchase order to the supplier, from draft to confirmation."""

    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "status in ('DRAFT', 'RISK_CHECKED', 'CONFIRMED')", name="ck_orders_status"
        ),
        Index("ix_orders_store_created", "store_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    option_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    option_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default=OrderStatus.DRAFT.value)
    risk_level: Mapped[str | None] = mapped_column(String(10), nullable=True)
    risk_summary: Mapped[str | None] = mapped_column(String(200), nullable=True)
    total_quantity: Mapped[int] = mapped_column(Integer, default=0)
    total_amount: Mapped[int] = mapped_column(Integer, default=0)
    created_by: Mapped[str] = mapped_column(String(40))
    confirmed_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    risk_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Optimistic-concurrency counter. Every write that changes the order bumps it,
    # and each write is conditional on the version it read.
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # The version whose quantities the stored risk result was computed for.
    risk_checked_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Where ``baseline_quantity`` came from: "recommendation" (the quantities of a
    # recommended option) or "manual" (typed in, so there is no demand estimate).
    baseline_source: Mapped[str] = mapped_column(
        String(16), default="recommendation", server_default="recommendation"
    )

    items: Mapped[list[OrderItem]] = relationship(
        back_populates="order",
        cascade="all, delete-orphan",
        order_by="OrderItem.product_id",
        lazy="selectin",
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "product_id", name="uq_order_item_product"),
        CheckConstraint("quantity >= 0", name="ck_order_items_quantity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"))
    product_name: Mapped[str] = mapped_column(String(80))
    quantity: Mapped[int] = mapped_column(Integer)
    # Quantity when the draft was created; the reference for the risk check.
    baseline_quantity: Mapped[int] = mapped_column(Integer)
    unit_price: Mapped[int] = mapped_column(Integer)

    order: Mapped[Order] = relationship(back_populates="items")


class Alert(Base):
    __tablename__ = "alerts"
    __table_args__ = (Index("ix_alerts_store_status", "store_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    alert_type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))
    product_id: Mapped[str | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    title: Mapped[str] = mapped_column(String(120))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default=AlertStatus.OPEN.value)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(40), nullable=True)


class ChatMessage(Base):
    """Conversation turns; the intent of earlier turns is the session context."""

    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_session_created", "session_id", "id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(64))
    store_id: Mapped[str] = mapped_column(String(16))
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    intent: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source: Mapped[str | None] = mapped_column(String(10), nullable=True)
    # What the turn resolved to, kept so a later turn can continue from it.
    sub_intent: Mapped[str | None] = mapped_column(String(40), nullable=True)
    params_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    trace_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
