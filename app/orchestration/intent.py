"""Intent classification as an explicit pipeline of stages.

Each stage either decides the intent or passes. The first decision wins:

    SESSION -> RULE -> CONTEXT -> LLM (+ GUARD) -> FALLBACK

* SESSION  - a short follow-up ("왜?") inherits the intent of the previous turn.
* RULE     - ordered regular expressions (``rules.py``).
* CONTEXT  - the page the user is on settles a query that fits it.
* LLM      - asked only if nothing above decided; its reply must pass the guard.
* FALLBACK - keyword defaults, used when the LLM is off, fails or is blocked.

Every stage writes what it saw to the decision trace, so the path a query
took can be read back from the response.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Protocol

from app.orchestration import rules
from app.orchestration.llm_guard import ALLOWED_LLM_INTENTS, validate_intent_reply
from app.orchestration.trace import DecisionTrace, IntentResult

STAGE_ORDER = ("SESSION", "RULE", "CONTEXT", "LLM", "FALLBACK")

WEEKDAYS = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}

LLM_SYSTEM_PROMPT = (
    "당신은 베이커리 카페 매장 운영 도우미의 질의 분류기입니다.\n"
    "사용자 질의를 아래 의도 중 하나로 분류하고 필요한 파라미터만 추출하세요.\n"
    f"의도: {', '.join(sorted(ALLOWED_LLM_INTENTS))}\n"
    "params에 쓸 수 있는 키: relative_period, metric, channel, reference_date, "
    "base_option, exclude_items, period_name, product_name\n"
    '반드시 JSON 객체 하나로만 답하세요: {"intent": "...", "params": {...}}'
)


class LLMClient(Protocol):
    """What the classifier needs from an LLM gateway."""

    enabled: bool
    mode: str

    async def complete(self, *, purpose: str, system_prompt: str, user_prompt: str) -> str: ...


@dataclass
class ClassifyRequest:
    """Everything a stage may look at."""

    query: str
    context: dict[str, Any] | None = None
    recent_messages: list[dict[str, Any]] = field(default_factory=list)
    today: date = field(default_factory=date.today)
    resolved_query: str = ""


class IntentClassifier:
    """Rule-first classifier with conversation context and a guarded LLM fallback."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm
        self._stages = {
            "SESSION": self._session_stage,
            "RULE": self._rule_stage,
            "CONTEXT": self._context_stage,
            "LLM": self._llm_stage,
            "FALLBACK": self._fallback_stage,
        }

    async def classify(
        self,
        query: str,
        *,
        context: dict[str, Any] | None = None,
        recent_messages: list[dict[str, Any]] | None = None,
        today: date | None = None,
    ) -> IntentResult:
        request = ClassifyRequest(
            query=query,
            context=context,
            recent_messages=list(recent_messages or []),
            today=today or date.today(),
            resolved_query=query,
        )
        trace = DecisionTrace(query=query)
        for stage in STAGE_ORDER:
            result = await self._stages[stage](request, trace)
            if result is not None:
                result.resolved_query = request.resolved_query
                trace.resolved_query = request.resolved_query
                result.trace = trace
                return result
        raise RuntimeError("FALLBACK stage must always decide")  # pragma: no cover

    # ── stages ───────────────────────────────────────────────────────────

    async def _session_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        if not rules.is_follow_up(request.query):
            trace.step("SESSION", "skip", "후속 질의 표현이 아님")
            return None
        anchor_query, anchor_intent = self._find_anchor(request.recent_messages)
        if not anchor_intent:
            trace.step("SESSION", "skip", "후속 질의지만 이전 대화에 기준 의도가 없음")
            return None
        request.resolved_query = anchor_query or request.query
        trace.step("SESSION", "match", f"직전 의도 {anchor_intent} 승계")
        return self._finalize(anchor_intent, "SESSION", request, follow_up=True)

    async def _rule_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        rule = rules.match_rule(request.query)
        if rule is None:
            trace.step("RULE", "skip", f"일치하는 규칙 없음 ({len(rules.RULES)}개 검사)")
            return None
        trace.step("RULE", "match", f"규칙 {rule.name}")
        return self._finalize(rule.intent, "RULE", request)

    async def _context_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        hint = rules.context_hint(request.context)
        if hint is None:
            trace.step("CONTEXT", "skip", "화면 맥락 없음")
            return None
        page = (request.context or {}).get("current_page")
        fits = (hint == "ORDER" and rules.looks_like_order(request.query)) or (
            hint == "PRODUCTION" and rules.looks_like_production(request.query)
        )
        if fits or rules.is_follow_up(request.query):
            trace.step("CONTEXT", "match", f"화면 {page} -> {hint}")
            return self._finalize(
                hint, "CONTEXT", request, follow_up=rules.is_follow_up(request.query)
            )
        trace.step("CONTEXT", "skip", f"화면 {page}의 맥락과 질의가 맞지 않음")
        return None

    async def _llm_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        if rules.is_opaque_token(request.query):
            trace.step("LLM", "skip", "의미 없는 토큰이라 LLM에 보내지 않음")
            return None
        if self.llm is None or not self.llm.enabled:
            trace.step("LLM", "skip", "LLM 비활성")
            return None

        user_prompt = (
            f"context={json.dumps(request.context or {}, ensure_ascii=False)}\n"
            f"recent_intents={[m.get('intent') for m in request.recent_messages[-4:]]}\n"
            f"질의: {request.query}"
        )
        trace.llm = {"called": True, "mode": self.llm.mode, "raw_output": None, "guard": None}
        try:
            raw = await self.llm.complete(
                purpose="intent_classification",
                system_prompt=LLM_SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
        except Exception as error:  # network, timeout, upstream error
            trace.llm["error"] = f"{type(error).__name__}: {error}"[:200]
            trace.step("LLM", "block", "LLM 호출 실패")
            return None

        trace.llm["raw_output"] = raw[:1000]
        verdict = validate_intent_reply(raw)
        trace.llm["guard"] = verdict.as_dict()
        if not verdict.passed:
            trace.step("LLM", "block", f"가드레일 차단: {verdict.reason}")
            return None
        trace.step("LLM", "match", f"가드레일 통과: {verdict.intent}")
        result = self._finalize(verdict.intent or "FAQ", "LLM", request)
        result.params = {**result.params, **verdict.params}
        return result

    async def _fallback_stage(self, request: ClassifyRequest, trace: DecisionTrace) -> IntentResult:
        query = request.query
        if rules.is_opaque_token(query):
            intent, why = "FAQ", "의미 없는 토큰"
        elif rules.looks_like_order(query):
            intent, why = "ORDER", "발주 관련 단어"
        elif rules.looks_like_production(query):
            intent, why = "PRODUCTION", "재고·생산 관련 단어"
        else:
            intent, why = "FAQ", "기본값"
        trace.step("FALLBACK", "match", f"{why} -> {intent}")
        return self._finalize(intent, "FALLBACK", request)

    # ── helpers ──────────────────────────────────────────────────────────

    def _finalize(
        self, intent: str, source: str, request: ClassifyRequest, *, follow_up: bool = False
    ) -> IntentResult:
        sub_intent = None
        if intent == "ORDER":
            if follow_up and rules.is_follow_up(request.query):
                # "이대로" asks to go ahead; every other follow-up asks for the reasoning.
                proceed = rules.compact(request.query) in {"이대로", "그대로", "그거기준으로"}
                sub_intent = "ORDER_CONFIRM_REQUEST" if proceed else "ORDER_RATIONALE"
            else:
                sub_intent = rules.order_sub_intent(request.resolved_query)
        elif intent.startswith("order_"):
            sub_intent = intent.upper()
        return IntentResult(
            intent=intent,
            source=source,
            sub_intent=sub_intent,
            params=extract_params(request.resolved_query, intent, request.today),
        )

    @staticmethod
    def _find_anchor(recent_messages: list[dict[str, Any]]) -> tuple[str | None, str | None]:
        """Return the last substantive user query and the intent it resolved to."""

        for message in reversed(recent_messages):
            if str(message.get("role")) != "user":
                continue
            content = str(message.get("content") or "").strip()
            if not content or rules.is_follow_up(content):
                continue
            intent = message.get("intent")
            if not intent:
                rule = rules.match_rule(content)
                intent = rule.intent if rule else None
            if intent in rules.NEW_TOPIC_INTENTS or intent == "FAQ":
                return None, None
            return content, intent
        return None, None


def extract_params(query: str, intent: str, today: date) -> dict[str, Any]:
    """Pull the few parameters the agents use out of the query text."""

    params: dict[str, Any] = {}

    if intent in {"SALES_COMPARISON", "CHANNEL_ANALYSIS", "TREND", "DAILY_SUMMARY", "RANKING"}:
        if re.search(r"(전월|지난\s*달|저번\s*달|이번\s*달|월간)", query):
            params["relative_period"] = "this_month"
        elif re.search(r"어제", query):
            params["relative_period"] = "yesterday"
        elif re.search(r"(오늘|금일)", query):
            params["relative_period"] = "today"
        else:
            params["relative_period"] = "this_week"
        if re.search(r"(건\s*수|주문\s*수(?!량)|객수)", query):
            params["metric"] = "order_count"
        if re.search(r"(배달|딜리버리)", query):
            params["channel"] = "delivery"
        elif re.search(r"(포장|테이크아웃)", query):
            params["channel"] = "takeout"

    if intent == "order_like_reference":
        match = re.search(r"(월|화|수|목|금|토|일)요일", query)
        if match:
            params["reference_date"] = _last_week_weekday(
                today, WEEKDAYS[match.group(1)]
            ).isoformat()

    if intent == "order_exclude_item":
        params["base_option"] = _base_option(query)
        before = re.split(r"(빼고|제외|빼\s*줘)", query, maxsplit=1)[0]
        tokens = [t for t in re.split(r"[\s,]+|(?:랑|이랑|하고)\s", before) if t]
        items = []
        for token in tokens[-2:]:
            cleaned = re.sub(r"(만|은|는|을|를|도|랑|이랑)$", "", token)
            if cleaned and not re.search(r"(주문|발주|주문안|에서|기준|옵션|전주|지난주)", cleaned):
                items.append(cleaned)
        params["exclude_items"] = items[-1:] if items else []

    if intent == "order_compare_special":
        match = re.search(r"(추석|설날|설|명절|크리스마스|연말)", query)
        if match:
            params["period_name"] = "설" if match.group(1) == "설날" else match.group(1)

    return params


def _base_option(query: str) -> str:
    if re.search(r"(2\s*주|전전주|이주\s*전)", query):
        return "two_weeks"
    if re.search(r"(4\s*주|한\s*달\s*전|지난\s*달|전월)", query):
        return "four_weeks"
    return "last_week"


def _last_week_weekday(today: date, weekday: int) -> date:
    """The given weekday in the calendar week before ``today``'s week."""

    this_monday = today - timedelta(days=today.weekday())
    return this_monday - timedelta(days=7) + timedelta(days=weekday)
