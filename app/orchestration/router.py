"""Agent router: classify a message, hand it to one agent, return the trace.

The routing table below is the whole dispatch logic. Purchase-order intents
go to the order agent, which can only propose; nothing on this path writes
an order.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import AgentReply
from app.agents.order_agent import OrderAgent
from app.agents.production_agent import ProductionAgent
from app.agents.sales_agent import SalesAgent
from app.orchestration.intent import IntentClassifier
from app.orchestration.trace import IntentResult
from app.repositories import catalog, conversation, sales

logger = logging.getLogger(__name__)

ORDER_INTENTS = frozenset(
    {"ORDER", "order_like_reference", "order_exclude_item", "order_compare_special"}
)
SALES_INTENTS = frozenset(
    {"SALES_COMPARISON", "CHANNEL_ANALYSIS", "TREND", "RANKING", "DAILY_SUMMARY"}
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
            "data": self.data,
            "actions": self.actions,
            "trace": trace,
        }


class AgentRouter:
    def __init__(
        self,
        classifier: IntentClassifier,
        order_agent: OrderAgent,
        sales_agent: SalesAgent,
        production_agent: ProductionAgent,
    ) -> None:
        self.classifier = classifier
        self.order_agent = order_agent
        self.sales_agent = sales_agent
        self.production_agent = production_agent

    async def handle(
        self,
        session: AsyncSession,
        *,
        store_id: str,
        message: str,
        session_id: str,
        context: dict[str, Any] | None = None,
    ) -> ChatResult:
        started = perf_counter()
        recent = await conversation.recent_messages(session, session_id, store_id)
        previous_trace = (recent[-1].get("trace") or {}) if recent else {}
        draft_id = (context or {}).get("active_draft_id", previous_trace.get("active_draft_id"))
        draft = (
            await conversation.read_active_draft(session, store_id, draft_id) if draft_id else None
        )
        products = [
            {
                "name": product.name,
                "is_orderable": product.is_orderable,
                "category": product.category,
            }
            for product in await catalog.list_products(session)
        ]
        intent = await self.classifier.classify(
            message,
            context=context,
            recent_messages=recent,
            products=products,
            active_draft=draft,
            today=await self.order_agent.target_date(session, store_id),
            latest_biz_date=await sales.latest_biz_date(session, store_id),
        )
        agent_name, reply = await self._dispatch(session, store_id, intent)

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
                    "stages": [step["stage"] for step in intent.trace.steps]
                    if intent.trace
                    else [],
                    "elapsed_ms": result.elapsed_ms,
                },
                ensure_ascii=False,
            )
        )
        return result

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
