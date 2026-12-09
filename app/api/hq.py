"""Head-office API: a read-only summary across stores."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Actor, get_session, require_hq
from app.repositories import hq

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
