"""Agent router: classify a message, hand it to one agent, return the trace.

The routing table below is the whole dispatch logic. Purchase-order intents
go to the order agent, which can only propose; nothing on this path writes
an order.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.base import AgentReply
from app.agents.order_agent import OrderAgent
from app.agents.production_agent import ProductionAgent
from app.agents.sales_agent import SalesAgent
from app.orchestration.intent import IntentClassifier
from app.orchestration.trace import IntentResult
from app.repositories import catalog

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
    "FAQ": (
        "질문을 이해하지 못했습니다. 매출, 발주, 재고 중 무엇에 대한 것인지 알려 주세요. "
        "예: 추천 주문 보여줘"
    ),
}


@dataclass
class ChatResult:
    answer: str
    intent: IntentResult
    agent: str
    data: dict[str, Any]
    actions: list[dict[str, Any]]
    elapsed_ms: float

    def as_dict(self) -> dict[str, Any]:
        trace = self.intent.trace.as_dict() if self.intent.trace else {}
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
        recent = await catalog.recent_messages(session, session_id)
        intent = await self.classifier.classify(
            message,
            context=context,
            recent_messages=recent,
            today=await self.order_agent.target_date(session, store_id),
        )
        agent_name, reply = await self._dispatch(session, store_id, intent)

        catalog.add_message(
            session,
            session_id=session_id,
            store_id=store_id,
            role="user",
            content=message,
            intent=intent.intent,
            source=intent.source,
        )
        catalog.add_message(
            session,
            session_id=session_id,
            store_id=store_id,
            role="assistant",
            content=reply.answer,
            intent=intent.intent,
            source=intent.source,
        )
        await session.commit()
        return ChatResult(
            answer=reply.answer,
            intent=intent,
            agent=agent_name,
            data=reply.data,
            actions=reply.actions,
            elapsed_ms=round((perf_counter() - started) * 1000, 1),
        )

    async def _dispatch(
        self, session: AsyncSession, store_id: str, intent: IntentResult
    ) -> tuple[str, AgentReply]:
        if intent.intent in ORDER_INTENTS:
            return "order_agent", await self.order_agent.answer(session, store_id, intent)
        if intent.intent in SALES_INTENTS:
            return "sales_agent", await self.sales_agent.answer(session, store_id, intent)
        if intent.intent == "PRODUCTION":
            return "production_agent", await self.production_agent.answer(session, store_id, intent)
        return "static", AgentReply(STATIC_REPLIES.get(intent.intent, STATIC_REPLIES["FAQ"]))
