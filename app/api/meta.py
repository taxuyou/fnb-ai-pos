"""Health check and a description of the decision pipeline as configured."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_session
from app.orchestration import rules
from app.orchestration.intent import STAGE_ORDER
from app.orchestration.llm_guard import ALLOWED_LLM_INTENTS, IntentParams
from app.orchestration.router import MODE_BY_SOURCE
from app.orchestration.tool_types import MAX_STEPS, MAX_TOOL_CALLS
from app.workflows.order_approval import ALLOWED_TRANSITIONS, SHORTAGE_RATIO, WASTE_RATIO

router = APIRouter(tags=["meta"])


@router.get("/health")
async def health(request: Request, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    await session.execute(text("SELECT 1"))
    settings = request.app.state.settings
    return {
        "status": "ok",
        "database": "sqlite" if settings.is_sqlite else "postgresql",
        "llm_mode": request.app.state.llm.mode,
        "llm_enabled": request.app.state.llm.enabled,
        "demo_tools": settings.demo_tools,
    }


@router.get("/api/v1/meta/pipeline")
async def pipeline(request: Request) -> dict[str, Any]:
    """The classification stages, rules, guard and workflow exactly as the code runs them."""

    guard = request.app.state.approval.guard
    tool_agent = request.app.state.tool_agent
    return {
        "stages": list(STAGE_ORDER),
        # Where the tool agent sits: after the two deterministic stages, before the rest.
        "tool_stage_after": "RULE",
        "tools": request.app.state.tool_registry.describe(),
        "tool_agent": {
            "max_steps": MAX_STEPS,
            "max_tool_calls": MAX_TOOL_CALLS,
            # mock: fixed patterns pick the tools. live: the model does, by function calling.
            "planner": tool_agent.planner.name,
            "nlg_summary": bool(tool_agent.orchestrator.nlg and tool_agent.orchestrator.nlg.active),
            "modes": sorted(set(MODE_BY_SOURCE.values())),
        },
        "rules_version": rules.RULES_VERSION,
        "rules": [{"name": rule.name, "intent": rule.intent} for rule in rules.RULES],
        "llm_guard": {
            "allowed_intents": sorted(ALLOWED_LLM_INTENTS),
            "param_keys": sorted(IntentParams.model_fields),
        },
        "order_workflow": {
            "transitions": {
                state.value: sorted(target.value for target in targets)
                for state, targets in ALLOWED_TRANSITIONS.items()
            },
            "shortage_ratio": SHORTAGE_RATIO,
            "waste_ratio": WASTE_RATIO,
            "duplicate_ttl_seconds": guard.ttl_seconds,
        },
    }
