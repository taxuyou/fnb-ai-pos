"""Read dated promotions and holidays."""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BeforeValidator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import Actor, get_actor, get_session
from app.api.reports import ReadQueryRoute
from app.db.models import SalesEvent

router = APIRouter(prefix="/api/v1", tags=["events"], route_class=ReadQueryRoute)


def calendar_date(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("YYYY-MM-DD 형식으로 입력해 주세요.")
    return value


EventDate = Annotated[date, BeforeValidator(calendar_date)]


@router.get("/events")
async def list_events(
    from_date: EventDate | None = Query(None, alias="from"),
    to_date: EventDate | None = Query(None, alias="to"),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    if from_date is not None and to_date is not None and from_date > to_date:
        raise HTTPException(
            422, detail={"code": "invalid_arguments", "message": "from은 to보다 늦을 수 없습니다."}
        )
    statement = select(SalesEvent).order_by(SalesEvent.start_date, SalesEvent.id)
    if from_date is not None:
        statement = statement.where(SalesEvent.end_date >= from_date)
    if to_date is not None:
        statement = statement.where(SalesEvent.start_date <= to_date)
    events = await session.scalars(statement)
    return {
        "events": [
            {
                "id": event.id,
                "kind": event.kind,
                "name": event.name,
                "start_date": event.start_date,
                "end_date": event.end_date,
            }
            for event in events
        ]
    }
