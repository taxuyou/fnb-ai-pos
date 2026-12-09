"""Conversation turns: what was said and what each turn resolved to.

A session belongs to one store. Reads are always scoped to that store, so a
session id reused for another store never carries context across.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChatMessage, OrderStatus
from app.repositories import catalog

RECENT_MESSAGE_LIMIT = 12


async def recent_messages(
    session: AsyncSession, session_id: str, store_id: str, limit: int = RECENT_MESSAGE_LIMIT
) -> list[dict[str, Any]]:
    """The last ``limit`` turns of this session in this store, oldest first."""

    statement = (
        select(ChatMessage)
        .where(ChatMessage.session_id == session_id, ChatMessage.store_id == store_id)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    rows = list((await session.scalars(statement)).all())
    return [
        {
            "role": row.role,
            "content": row.content,
            "intent": row.intent,
            "source": row.source,
            "sub_intent": row.sub_intent,
            "params": row.params_json,
            "trace": row.trace_json,
        }
        for row in reversed(rows)
    ]


async def read_active_draft(session: AsyncSession, store_id: str, draft_id: str) -> dict | None:
    """Read a still-editable order and its items only within the current store."""

    order = await catalog.get_order_for_store(session, draft_id, store_id)
    if order is None or order.status not in {OrderStatus.DRAFT, OrderStatus.RISK_CHECKED}:
        return None
    return {
        "id": order.id,
        "status": order.status,
        "version": order.version,
        "total_quantity": order.total_quantity,
        "items": [
            {"product_id": item.product_id, "name": item.product_name, "quantity": item.quantity}
            for item in order.items
        ],
    }


def add_message(
    session: AsyncSession,
    *,
    session_id: str,
    store_id: str,
    role: str,
    content: str,
    intent: str | None = None,
    source: str | None = None,
    sub_intent: str | None = None,
    params: dict[str, Any] | None = None,
    trace: dict[str, Any] | None = None,
) -> None:
    session.add(
        ChatMessage(
            session_id=session_id,
            store_id=store_id,
            role=role,
            content=content,
            intent=intent,
            source=source,
            sub_intent=sub_intent,
            params_json=params,
            trace_json=trace,
        )
    )
