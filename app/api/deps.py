"""FastAPI dependencies: database session, caller identity, shared services."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Store
from app.orchestration.router import AgentRouter
from app.workflows.order_approval import OrderApprovalService

VALID_ROLES = frozenset({"store_owner", "hq_admin"})


@dataclass(frozen=True)
class Actor:
    """Caller identity taken from request headers.

    Header-based identity is enough to show role checks in a demo. It is not
    authentication: a deployment would put a real identity provider in front.
    """

    user_id: str
    role: str


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_actor(request: Request) -> Actor:
    role = request.headers.get("X-User-Role")
    if role not in VALID_ROLES:
        raise HTTPException(
            status_code=403,
            detail={"code": "role_required", "message": "X-User-Role 헤더가 필요합니다."},
        )
    user_id = request.headers.get("X-User-Id") or "anonymous"
    if len(user_id) > 40:
        raise HTTPException(
            status_code=422,
            detail={"code": "user_id_too_long", "message": "사용자 ID는 40자 이하여야 합니다."},
        )
    return Actor(user_id=user_id, role=role)


def require_store_owner(actor: Actor = Depends(get_actor)) -> Actor:
    if actor.role != "store_owner":
        raise HTTPException(
            status_code=403,
            detail={"code": "store_owner_only", "message": "점포 운영자 권한이 필요합니다."},
        )
    return actor


def require_hq(actor: Actor = Depends(get_actor)) -> Actor:
    if actor.role != "hq_admin":
        raise HTTPException(
            status_code=403,
            detail={"code": "hq_only", "message": "본사 권한이 필요합니다."},
        )
    return actor


def get_approval(request: Request) -> OrderApprovalService:
    return request.app.state.approval


def get_agent_router(request: Request) -> AgentRouter:
    return request.app.state.agent_router


async def require_store(store_id: str, session: AsyncSession = Depends(get_session)) -> Store:
    store = await session.get(Store, store_id)
    if store is None or not store.is_active:
        raise HTTPException(
            status_code=404,
            detail={"code": "store_not_found", "message": "점포를 찾을 수 없습니다."},
        )
    return store
