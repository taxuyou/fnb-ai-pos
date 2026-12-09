"""Agent router: classify a message, hand it to one agent, return the trace.

The SESSION and RULE stages run first. A request that needs several lookups,
or an edit of the open draft, then goes to the tool agent; everything else is
dispatched by the routing table below, as before. Neither path writes an
order: the order agent and the tools can only read and propose.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import AgentReply
from app.agents.order_agent import OrderAgent
from app.agents.production_agent import ProductionAgent
from app.agents.sales_agent import SalesAgent
from app.agents.tools import HQ_ADMIN, STORE_OWNER, ToolContext
from app.orchestration import tool_gate
from app.orchestration.intent import ClassificationRun, IntentClassifier, unsupported_conditions
from app.orchestration.tool_types import ToolOutcome, ToolPlanner, TurnState
from app.orchestration.trace import IntentResult
from app.repositories import catalog, conversation, sales
from app.services.llm import mock_reply_override

logger = logging.getLogger(__name__)

ORDER_INTENTS = frozenset(
    {"ORDER", "order_like_reference", "order_exclude_item", "order_compare_special"}
)
SALES_INTENTS = frozenset(
    {"SALES_COMPARISON", "CHANNEL_ANALYSIS", "TREND", "RANKING", "DAILY_SUMMARY"}
)

# How an answer was produced, by the stage that decided it.
MODE_BY_SOURCE = {
    "SESSION": "fast_path",
    "RULE": "fast_path",
    "CONTEXT": "fast_path",
    "LLM": "legacy_classifier",
    "FALLBACK": "fallback",
    "TOOL_AGENT": "tool_agent",
}
ALL_STORES_OWNER_NOTICE = (
    "전 점포 비교는 본사 권한에서만 조회할 수 있어 현재 점포 기준으로 답했습니다"
)

STATIC_REPLIES = {
    "GREETING": "안녕하세요. 매출, 발주, 재고에 대해 물어보세요.",
    "IDENTITY": "매장 운영을 돕는 POS 도우미입니다. 매출 분석, 발주 추천, 재고 위험 확인을 합니다.",
    "GENERAL_HELP": (
        "이렇게 물어볼 수 있습니다.\n"
        "- 전주 대비 매출 비교해줘\n- 전월 대비 배달 주문 건수 비교해줘\n"
        "- 추천 주문 보여줘 / 지난주 화요일처럼 주문해줘\n- 재고 부족한 품목 알려줘"
    ),
    "SENSITIVE_BLOCKED": "원가·이익 정보와 시스템 설정은 이 도우미에서 제공하지 않습니다.",
    "FAQ": "매장 매출, 재고, 발주에 관한 질문을 도와드릴 수 있습니다.",
}

GUIDANCE = {
    "missing_anchor": "어떤 결과를 말씀하시나요? 확인할 매출, 재고 또는 발주안을 알려 주세요.",
    "missing_exclude_items": "발주안에서 제외할 상품명을 알려 주세요.",
    "compound_request": "매출·재고·발주 조건을 함께 계산할 수 없습니다. 먼저 확인할 항목을 하나 골라 주세요.",
    "unsupported_condition": "이 조건으로는 조회할 수 없습니다. 확인할 매출, 재고 또는 발주 항목을 알려 주세요.",
    "guard_blocked": "질문 분류 결과가 검증을 통과하지 못했습니다. 확인할 항목을 다시 말씀해 주세요.",
    "llm_unavailable": "질문 분류 서비스에 일시적으로 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.",
    "order_cancelled": "발주를 진행하지 않았습니다. 기존 주문 상태는 발주 화면에서 확인해 주세요.",
}


def ignored_notice(ignored: list[dict[str, Any]]) -> str:
    """One closing line naming every condition that was not applied."""

    if not ignored:
        return ""
    parts = [str(entry.get("reason") or entry.get("name")) for entry in ignored]
    return "\n적용하지 않은 조건: " + " / ".join(parts)


@dataclass
class ChatResult:
    answer: str
    intent: IntentResult
    agent: str
    data: dict[str, Any]
    actions: list[dict[str, Any]]
    elapsed_ms: float
    ignored_params: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        trace = self.intent.trace.as_dict() if self.intent.trace else {}
        trace["ignored_params"] = self.ignored_params
        trace.update(
            {
                "intent": self.intent.intent,
                "sub_intent": self.intent.sub_intent,
                "source": self.intent.source,
                "params": self.intent.params,
                "agent": self.agent,
                "elapsed_ms": self.elapsed_ms,
            }
        )
        return {
            "answer": self.answer,
            "intent": self.intent.intent,
            "sub_intent": self.intent.sub_intent,
            "source": self.intent.source,
            "execution_mode": trace.get("mode"),
            "data": self.data,
            "actions": self.actions,
            "trace": trace,
        }


class ToolRunner(Protocol):
    async def run(
        self, planner: ToolPlanner, state: TurnState, context: ToolContext
    ) -> ToolOutcome: ...


@dataclass
class ToolAgent:
    """The bounded tool loop and the planner that drives it."""

    orchestrator: ToolRunner
    planner: ToolPlanner

    @property
    def live(self) -> bool:
        return self.planner.name == "live"


class AgentRouter:
    def __init__(
        self,
        classifier: IntentClassifier,
        order_agent: OrderAgent,
        sales_agent: SalesAgent,
        production_agent: ProductionAgent,
        tool_agent: ToolAgent | None = None,
    ) -> None:
        self.classifier = classifier
        self.order_agent = order_agent
        self.sales_agent = sales_agent
        self.production_agent = production_agent
        self.tool_agent = tool_agent

    async def handle(
        self,
        session: AsyncSession,
        *,
        store_id: str,
        message: str,
        session_id: str,
        context: dict[str, Any] | None = None,
        role: str = STORE_OWNER,
    ) -> ChatResult:
        started = perf_counter()
        recent = await conversation.recent_messages(session, session_id, store_id)
        previous_trace = (recent[-1].get("trace") or {}) if recent else {}
        draft_id = (context or {}).get("active_draft_id", previous_trace.get("active_draft_id"))
        draft = (
            await conversation.read_active_draft(session, store_id, draft_id) if draft_id else None
        )
        catalog_products = await catalog.list_products(session)
        products = [
            {
                "name": product.name,
                "is_orderable": product.is_orderable,
                "category": product.category,
            }
            for product in catalog_products
        ]
        today = await self.order_agent.target_date(session, store_id)
        latest_biz_date = await sales.latest_biz_date(session, store_id)
        run = self.classifier.begin(
            message,
            context=context,
            recent_messages=recent,
            products=products,
            active_draft=draft,
            today=today,
            latest_biz_date=latest_biz_date,
        )
        decided = await self.classifier.run_stages(run, ("SESSION", "RULE"))
        remaining: tuple[str, ...] = ("CONTEXT", "LLM", "FALLBACK")
        reason = self._gate(message, decided, run, draft, recent)
        if reason == tool_gate.UNMATCHED:
            # Nothing matched so far. The page context is cheaper than a model call, so it
            # goes first; the fixed planner has no pattern for what is left.
            decided = await self.classifier.run_stages(run, ("CONTEXT",))
            remaining = ("LLM", "FALLBACK")
            if decided is not None or not (self.tool_agent and self.tool_agent.live):
                reason = None

        outcome: ToolOutcome | None = None
        if reason and self.tool_agent:
            tool_started = perf_counter()
            state = TurnState(
                message=message,
                store_id=store_id,
                role=role,
                today=today,
                latest_biz_date=latest_biz_date,
                products=[
                    {"product_id": product.id, **entry}
                    for product, entry in zip(catalog_products, products, strict=True)
                ],
                active_draft=draft,
                recent_messages=recent,
                gate_reason=reason,
                pre_intent=decided,
            )
            outcome = await self.tool_agent.orchestrator.run(
                self.tool_agent.planner,
                state,
                ToolContext(session, store_id, role, today, latest_biz_date),
            )
            run.trace.tool_calls = outcome.tool_calls()
            run.trace.tool_agent = {
                **outcome.as_trace(),
                "gate_reason": reason,
                "handled": outcome.handled,
            }
            run.trace.stage_durations_ms["TOOL"] = round((perf_counter() - tool_started) * 1000, 3)

        if outcome is not None and outcome.handled and outcome.reply is not None:
            agent_name = "tool_agent"
            intent, reply = self._tool_reply(message, run, outcome, reason, role, draft)
        else:
            intent = decided or await self.classifier.run_stages(run, remaining)
            if intent is None:  # pragma: no cover
                raise RuntimeError("FALLBACK stage must always decide")
            agent_name, reply = await self._dispatch(session, store_id, intent)
        if intent.trace:
            intent.trace.mode = MODE_BY_SOURCE.get(intent.source, "fast_path")

        # A condition that was recognised but not applied is never dropped silently:
        # it is named in the answer and recorded in the trace.
        ignored = [*intent.ignored_params, *reply.ignored_params]
        if intent.trace:
            intent.trace.ignored_params = ignored
        answer = reply.answer + ignored_notice(ignored)
        result = ChatResult(
            answer=answer,
            intent=intent,
            agent=agent_name,
            data=reply.data,
            actions=reply.actions,
            elapsed_ms=round((perf_counter() - started) * 1000, 1),
            ignored_params=ignored,
        )

        conversation.add_message(
            session,
            session_id=session_id,
            store_id=store_id,
            role="user",
            content=message,
            intent=intent.intent,
            source=intent.source,
            sub_intent=intent.sub_intent,
            params=intent.params,
        )
        conversation.add_message(
            session,
            session_id=session_id,
            store_id=store_id,
            role="assistant",
            content=answer,
            intent=intent.intent,
            source=intent.source,
            sub_intent=intent.sub_intent,
            params=intent.params,
            trace=result.as_dict()["trace"],
        )
        await session.commit()
        logger.info(
            json.dumps(
                {
                    "event": "chat_request",
                    "store_id": store_id,
                    "session_id": session_id,
                    "intent": intent.intent,
                    "source": intent.source,
                    "mode": intent.trace.mode if intent.trace else None,
                    "stages": [step["stage"] for step in intent.trace.steps]
                    if intent.trace
                    else [],
                    "tools": [call["tool"] for call in intent.trace.tool_calls]
                    if intent.trace
                    else [],
                    "elapsed_ms": result.elapsed_ms,
                },
                ensure_ascii=False,
            )
        )
        return result

    def _gate(
        self,
        message: str,
        decided: IntentResult | None,
        run: ClassificationRun,
        draft: dict[str, Any] | None,
        recent: list[dict[str, Any]],
    ) -> str | None:
        # A scripted model reply is a request to show the guarded classification itself.
        if self.tool_agent is None or mock_reply_override.get() is not None:
            return None
        return tool_gate.gate_reason(
            message, pre=decided, trace=run.trace, active_draft=draft, recent_messages=recent
        )

    @staticmethod
    def _tool_reply(
        message: str,
        run: ClassificationRun,
        outcome: ToolOutcome,
        reason: str | None,
        role: str,
        draft: dict[str, Any] | None,
    ) -> tuple[IntentResult, AgentReply]:
        """Turn what the tool agent produced into the reply and the stored decision."""

        composed = outcome.reply
        assert composed is not None
        trace = run.trace
        # Whatever the rules concluded about this message no longer describes the answer.
        trace.response_reason = None
        trace.nlg = outcome.nlg
        passed = sum(1 for call in trace.tool_calls if call["status"] == "PASS")
        trace.step(
            "TOOL",
            "match",
            f"{reason} · 계획 {outcome.steps}회 · 도구 {passed}/{len(trace.tool_calls)}건 통과"
            f" · {outcome.stop_reason}",
        )
        # Conditions no tool takes are still named, as on the older path.
        ignored = [
            entry
            for entry in unsupported_conditions(message)
            if not (reason == tool_gate.HQ_OVERVIEW and entry["value"] == "전 점포")
        ]
        if reason == tool_gate.HQ_OVERVIEW and role != HQ_ADMIN:
            ignored.append({"name": "scope", "value": "전 점포", "reason": ALL_STORES_OWNER_NOTICE})
        params: dict[str, Any] = {}
        if draft is not None and composed.sub_intent in tool_gate.DRAFT_SUB_INTENTS:
            params["active_draft_id"] = draft["id"]
        intent = IntentResult(
            intent=composed.intent,
            source="TOOL_AGENT",
            sub_intent=composed.sub_intent,
            params=params,
            resolved_query=message,
            trace=trace,
            ignored_params=ignored,
        )
        reply = AgentReply(
            composed.answer,
            data=composed.data,
            actions=composed.actions,
            ignored_params=composed.ignored_params,
        )
        return intent, reply

    async def _dispatch(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> tuple[str, AgentReply]:
        reason = intent.trace.response_reason if intent.trace else None
        if reason in GUIDANCE:
            return "static", AgentReply(GUIDANCE[reason])
        if intent.intent in ORDER_INTENTS:
            return "order_agent", await self.order_agent.answer(session, store_id, intent)
        if intent.intent in SALES_INTENTS:
            return "sales_agent", await self.sales_agent.answer(session, store_id, intent)
        if intent.intent == "PRODUCTION":
            return "production_agent", await self.production_agent.answer(session, store_id, intent)
        return "static", AgentReply(STATIC_REPLIES.get(intent.intent, STATIC_REPLIES["FAQ"]))
