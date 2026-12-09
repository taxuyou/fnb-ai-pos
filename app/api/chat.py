"""Chat API: one message in, an answer plus the decision trace out."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Actor,
    get_actor,
    get_agent_router,
    get_session,
    get_settings,
    require_store,
)
from app.config import Settings
from app.orchestration.router import AgentRouter
from app.services.llm import mock_reply_override

router = APIRouter(prefix="/api/v1", tags=["chat"])


class ChatContext(BaseModel):
    # The screen the message was sent from, e.g. "orders", "sales", "inventory".
    current_page: str | None = Field(default=None, max_length=40)
    active_draft_id: str | None = Field(default=None, max_length=36)


class ChatDebug(BaseModel):
    """Demo-only: script what the mock LLM returns for this one request."""

    mock_llm_reply: str = Field(max_length=2000)


class ChatRequest(BaseModel):
    store_id: str
    message: str = Field(min_length=1, max_length=500)
    session_id: str | None = Field(default=None, max_length=64)
    context: ChatContext | None = None
    debug: ChatDebug | None = None


@router.post("/chat")
async def chat(
    body: ChatRequest,
    actor: Actor = Depends(get_actor),
    settings: Settings = Depends(get_settings),
    agent_router: AgentRouter = Depends(get_agent_router),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    await require_store(body.store_id, session)
    if not body.message.strip():
        raise HTTPException(
            status_code=422, detail={"code": "empty_message", "message": "메시지가 비어 있습니다."}
        )

    override_token = None
    if body.debug is not None:
        if not settings.demo_tools or settings.llm_mode.lower() != "mock":
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "debug_not_available",
                    "message": "debug.mock_llm_reply는 DEMO_TOOLS=true, LLM_MODE=mock에서만 쓸 수 있습니다.",
                },
            )
        override_token = mock_reply_override.set(body.debug.mock_llm_reply)

    session_id = body.session_id or uuid4().hex
    try:
        result = await agent_router.handle(
            session,
            store_id=body.store_id,
            message=body.message.strip(),
            session_id=session_id,
            context=body.context.model_dump(exclude_unset=True) if body.context else None,
            role=actor.role,
        )
    finally:
        if override_token is not None:
            mock_reply_override.reset(override_token)

    return {"session_id": session_id, **result.as_dict()}
