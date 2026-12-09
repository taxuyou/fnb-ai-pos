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

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from time import perf_counter
from typing import Any, Protocol

from app.agents.base import collect_unused_params, josa
from app.orchestration import rules
from app.orchestration.llm_guard import validate_intent_reply
from app.orchestration.prompt import PROMPT_VERSION, SYSTEM_PROMPT, PromptContext, build_user_prompt
from app.orchestration.trace import DecisionTrace, IntentResult
from app.services.llm import LLMNoDecision

STAGE_ORDER = ("SESSION", "RULE", "CONTEXT", "LLM", "FALLBACK")

WEEKDAYS = {"월": 0, "화": 1, "수": 2, "목": 3, "금": 4, "토": 5, "일": 6}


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
    # Context for the LLM prompt and for slot extraction; all optional.
    latest_biz_date: date | None = None
    products: list[dict[str, Any]] = field(default_factory=list)
    active_draft: dict[str, Any] | None = None


@dataclass
class ClassificationRun:
    """One classification in progress: the request and the trace being written."""

    request: ClassifyRequest
    trace: DecisionTrace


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

    async def classify(self, query: str, **kwargs: Any) -> IntentResult:
        """Run every stage in order. FALLBACK always decides."""

        result = await self.run_stages(self.begin(query, **kwargs), STAGE_ORDER)
        if result is None:  # pragma: no cover
            raise RuntimeError("FALLBACK stage must always decide")
        return result

    def begin(
        self,
        query: str,
        *,
        context: dict[str, Any] | None = None,
        recent_messages: list[dict[str, Any]] | None = None,
        today: date | None = None,
        latest_biz_date: date | None = None,
        products: list[dict[str, Any]] | None = None,
        active_draft: dict[str, Any] | None = None,
    ) -> ClassificationRun:
        """Open one classification. ``run_stages`` may then be called in parts."""

        request = ClassifyRequest(
            query=query,
            context=context,
            recent_messages=list(recent_messages or []),
            today=today or date.today(),
            resolved_query=rules.requested_clause(query),
            latest_biz_date=latest_biz_date,
            products=list(products or []),
            active_draft=active_draft,
        )
        trace = DecisionTrace(
            query=query,
            model=getattr(self.llm, "model", None),
            prompt_version=PROMPT_VERSION,
            rules_version=rules.RULES_VERSION,
            active_draft_id=active_draft["id"] if active_draft else None,
        )
        return ClassificationRun(request, trace)

    async def run_stages(
        self, run: ClassificationRun, stages: Sequence[str]
    ) -> IntentResult | None:
        """Run ``stages`` in order and return the first decision, if any.

        The router runs SESSION and RULE first, may hand the turn to the tool
        agent, and continues with the remaining stages only when it has to.
        """

        request, trace = run.request, run.trace
        for stage in stages:
            started = perf_counter()
            result = await self._stages[stage](request, trace)
            trace.stage_durations_ms[stage] = round((perf_counter() - started) * 1000, 3)
            if result is not None:
                result.resolved_query = request.resolved_query
                trace.resolved_query = request.resolved_query
                if trace.active_draft_id and result.sub_intent in {
                    "ORDER_ADJUST",
                    "ORDER_RATIONALE",
                    "ORDER_CONFIRM_REQUEST",
                }:
                    result.params["active_draft_id"] = trace.active_draft_id
                trace.ignored_params = result.ignored_params
                if result.intent == "order_exclude_item" and not result.params.get("exclude_items"):
                    trace.response_reason = "missing_exclude_items"
                if result.intent == "FAQ" and not trace.response_reason:
                    trace.response_reason = (
                        "unsupported_condition" if result.ignored_params else "out_of_domain"
                    )
                result.trace = trace
                return result
        return None

    # ── stages ───────────────────────────────────────────────────────────

    async def _session_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        risk_question = rules.is_risk_question(request.query)
        follow_up = "detail" if risk_question else rules.follow_up_kind(request.query)
        if follow_up is None:
            trace.step("SESSION", "skip", "후속 질의 표현이 아님")
            return None
        anchor = self._find_anchor(request.recent_messages)
        if anchor is None:
            if not risk_question:
                trace.response_reason = "missing_anchor"
            trace.step("SESSION", "skip", "후속 질의지만 이전 대화에 기준 의도가 없음")
            return None
        anchor_query, previous_intent, previous_params = anchor
        order = previous_intent == "ORDER" or previous_intent.startswith("order_")
        if risk_question and not order and previous_intent != "PRODUCTION":
            trace.step("SESSION", "skip", "재고 위험을 독립적으로 조회")
            return None
        request.resolved_query = anchor_query
        # Old turns may predate slot persistence. Reconstruct only those turns,
        # using the original intent, and never carry their diagnostics forward.
        if previous_params is None:
            previous_params = extract_params(
                request.resolved_query, previous_intent, request.today, request.products
            )
        intent, sub_intent = previous_intent, None
        if order:
            intent = "ORDER"
            sub_intent = "ORDER_CONFIRM_REQUEST" if follow_up == "proceed" else "ORDER_RATIONALE"
            slots = ("reference_date", "base_option", "exclude_items", "period_name")
            if risk_question:
                # The risk flags of a proposal (stockout, promotion) are part of its rationale.
                follow_up = "why"
        elif intent == "PRODUCTION":
            slots = ("product_name",)
        else:
            slots = ("relative_period", "metric", "channel")
        params = {key: previous_params[key] for key in slots if key in previous_params}
        params["follow_up"] = follow_up
        result = IntentResult(intent, "SESSION", sub_intent, params)
        trace.step("SESSION", "match", f"직전 의도 {previous_intent} 승계")
        return result

    async def _rule_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        candidates = rules.matching_rules(request.query)
        trace.matched_rules = [rule.name for rule in candidates]
        if not candidates:
            trace.step("RULE", "skip", f"일치하는 규칙 없음 ({len(rules.RULES)}개 검사)")
            return None
        rule = candidates[0]
        trace.response_reason = {
            "order.cancel": "order_cancelled",
            "compound.domains": "compound_request",
        }.get(rule.name)
        trace.step("RULE", "match", f"규칙 {rule.name}")
        return self._finalize(rule.intent, "RULE", request)

    async def _context_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        hint = rules.context_hint(request.context)
        checks = {
            "ORDER": rules.looks_like_order,
            "PRODUCTION": rules.looks_like_production,
            "SALES_COMPARISON": rules.looks_like_sales,
        }
        if (
            hint
            and trace.response_reason != "missing_anchor"
            and checks[hint](request.resolved_query)
        ):
            page = (request.context or {}).get("current_page")
            trace.step("CONTEXT", "match", f"화면 {page} -> {hint}")
            return self._finalize(hint, "CONTEXT", request)
        trace.step("CONTEXT", "skip", "적용할 화면 맥락 없음")
        return None

    async def _llm_stage(
        self, request: ClassifyRequest, trace: DecisionTrace
    ) -> IntentResult | None:
        if trace.response_reason == "missing_anchor":
            trace.step("LLM", "skip", "후속 질의의 대상이 필요함")
            return None
        if rules.is_opaque_token(request.resolved_query):
            trace.step("LLM", "skip", "의미 없는 토큰이라 LLM에 보내지 않음")
            return None
        if self.llm is None or not self.llm.enabled:
            trace.step("LLM", "skip", "LLM 비활성")
            return None

        user_prompt = build_user_prompt(
            PromptContext(
                query=request.resolved_query,
                today=request.today,
                latest_biz_date=request.latest_biz_date,
                current_page=(request.context or {}).get("current_page"),
                products=request.products,
                recent_turns=request.recent_messages,
                active_draft=request.active_draft,
            )
        )
        trace.llm = {
            "called": True,
            "mode": self.llm.mode,
            "prompt_version": PROMPT_VERSION,
            "raw_output": None,
            "guard": None,
        }
        try:
            raw = await self.llm.complete(
                purpose="intent_classification",
                system_prompt=SYSTEM_PROMPT,
                user_prompt=user_prompt,
            )
        except LLMNoDecision:
            trace.step("LLM", "skip", "LLM이 분류를 내지 않음")
            return None
        except Exception as error:  # network, timeout, upstream error
            trace.llm["error"] = type(error).__name__
            trace.step("LLM", "block", "LLM 호출 실패")
            return None

        trace.llm["raw_output"] = raw[:1000]
        verdict = validate_intent_reply(raw, today=request.today)
        trace.llm["guard"] = verdict.as_dict()
        if not verdict.passed:
            trace.step("LLM", "block", f"가드레일 차단: {verdict.reason}")
            return None
        trace.step("LLM", "match", f"가드레일 통과: {verdict.intent}")
        result = self._finalize(verdict.intent or "FAQ", "LLM", request)
        # The guard checked types and enums. A product name additionally has to be one the
        # store sells; a name that does not resolve is kept out of routing and shown in the trace.
        model_params = dict(verdict.params)
        ungrounded: dict[str, Any] = {}
        if (name := model_params.pop("product_name", None)) is not None:
            if resolved := _catalog_name(name, request.products):
                model_params["product_name"] = resolved
            else:
                ungrounded["product_name"] = name
        if items := model_params.pop("exclude_items", None):
            resolved_items = [_catalog_name(item, request.products) for item in items]
            if kept := [item for item in resolved_items if item]:
                model_params["exclude_items"] = list(dict.fromkeys(kept))
            if missing := [
                item for item, hit in zip(items, resolved_items, strict=True) if not hit
            ]:
                ungrounded["exclude_items"] = missing
        if ungrounded:
            trace.llm["ungrounded_params"] = ungrounded
        result.ignored_params.extend(collect_unused_params(verdict.dropped_params, set()))
        # What the query states explicitly wins over what the model inferred.
        stated = {key: value for key, value in result.params.items() if value not in (None, [], "")}
        result.params = {**result.params, **model_params, **stated}
        return result

    async def _fallback_stage(self, request: ClassifyRequest, trace: DecisionTrace) -> IntentResult:
        query = request.resolved_query
        if trace.response_reason == "missing_anchor":
            intent, why = "FAQ", "후속 질의 대상 필요"
        elif rules.is_opaque_token(query):
            intent, why = "FAQ", "의미 없는 토큰"
        elif rules.looks_like_order(query):
            intent, why = "ORDER", "발주 관련 단어"
        elif rules.looks_like_production(query) or re.search(
            r"\b(?:inventory|stock)\b", query, re.I
        ):
            intent, why = "PRODUCTION", "재고·생산 관련 단어"
        elif re.search(r"\btrend\b", query, re.I):
            intent, why = "TREND", "추이 관련 단어"
        elif re.search(r"\bdaily\s+(?:sales|revenue)\b", query, re.I):
            intent, why = "DAILY_SUMMARY", "일별 매출 관련 단어"
        elif re.search(r"\b(?:sales|revenue)\b", query, re.I):
            intent, why = "SALES_COMPARISON", "매출 관련 단어"
        else:
            intent, why = "FAQ", "기본값"
        if intent == "FAQ" and trace.llm:
            if trace.llm.get("error"):
                trace.response_reason = "llm_unavailable"
            elif (trace.llm.get("guard") or {}).get("verdict") == "BLOCK":
                trace.response_reason = "guard_blocked"
        trace.step("FALLBACK", "match", f"{why} -> {intent}")
        return self._finalize(intent, "FALLBACK", request)

    # ── helpers ──────────────────────────────────────────────────────────

    def _finalize(self, intent: str, source: str, request: ClassifyRequest) -> IntentResult:
        query = request.resolved_query
        ignored = unsupported_conditions(query)
        params = extract_params(query, intent, request.today, request.products, ignored=ignored)
        sub_intent = None
        if intent == "ORDER":
            sub_intent = rules.order_sub_intent(query)
        elif intent.startswith("order_"):
            sub_intent = intent.upper()
        return IntentResult(intent, source, sub_intent, params, ignored_params=ignored)

    @staticmethod
    def _find_anchor(messages: list[dict[str, Any]]) -> tuple[str, str, dict | None] | None:
        """Use persisted slots, including LLM decisions, even after the original turn ages out."""

        for message in reversed(messages):
            intent = message.get("intent")
            if intent in rules.NEW_TOPIC_INTENTS or intent == "FAQ":
                return None
            if message.get("role") == "assistant":
                decision = message.get("trace") or {}
                # A tool-agent turn is answered from several lookups at once: it has no
                # single intent and slots that a bare follow-up could inherit.
                if decision.get("response_reason") or decision.get("mode") == "tool_agent":
                    return None
                query = decision.get("resolved_query")
            else:
                query = message.get("content")
            if not query or rules.is_follow_up(query):
                continue
            if not intent:
                rule = rules.match_rule(query)
                intent = rule.intent if rule else None
            if intent and intent not in rules.NEW_TOPIC_INTENTS and intent != "FAQ":
                return query, intent, message.get("params")
            return None
        return None


_PERIODS = (
    ("yesterday", r"어제|전일|\byesterday\b"),
    ("today", r"오늘|금일|\btoday\b"),
    ("this_week", r"(?:전주|지난\s*주|저번\s*주)\s*대비|이번\s*주|금주|주간|\bthis week\b"),
    ("last_week", r"지난\s*주|저번\s*주|전주|\blast week\b"),
    ("this_month", r"(?:전월|지난\s*달|저번\s*달)\s*대비|이번\s*달|이달|금월|월간|\bthis month\b"),
    ("last_month", r"지난\s*달|저번\s*달|전월|\blast month\b"),
)
_UNSUPPORTED = (
    ("날씨", r"날씨|기온|강수|(?:비|눈)\s*(?:오는(?:\s*날)?|오면)"),
    ("오전", r"오전"),
    ("오후", r"오후"),
    ("시간대", r"시간대"),
    ("전 점포", rules.ALL_STORES),
    ("납품 일정", rf"납품\s*{rules.SCHEDULE}"),
    ("배송 일정", rf"배송\s*{rules.SCHEDULE}"),
)
_SALES_INTENTS = {"SALES_COMPARISON", "CHANNEL_ANALYSIS", "TREND", "DAILY_SUMMARY", "RANKING"}


def relative_period_in(query: str) -> str | None:
    """The relative period the query names, in the vocabulary of the agents and tools."""

    return next((period for period, pattern in _PERIODS if re.search(pattern, query, re.I)), None)


def unsupported_conditions(query: str) -> list[dict[str, str]]:
    return [
        {"name": "condition", "value": label, "reason": f"{label} 조건은 지원하지 않습니다"}
        for label, pattern in _UNSUPPORTED
        if re.search(pattern, query)
    ]


def _unknown_product(ignored: list, value: str, *, ambiguous: bool = False) -> None:
    if any(entry["name"] == "product_name" and entry["value"] == value for entry in ignored):
        return
    if ambiguous:
        reason = f"‘{value}’에 해당하는 상품이 여러 개입니다"
    elif "가" <= value[-1] <= "힣":
        particle = josa(value, "은", "는")
        reason = f"‘{value}’{particle} 상품 목록에 없습니다"
    else:
        reason = f"상품 목록에서 ‘{value}’ 항목을 찾을 수 없습니다"
    ignored.append({"name": "product_name", "value": value, "reason": reason})


def _catalog_name(value: str, products: list[dict]) -> str | None:
    """The one catalog product ``value`` names, or None if it names none or several."""

    names, _remaining = _catalog_mentions(str(value), products, [])
    return names[0] if len(names) == 1 else None


def product_mentions(query: str, products: list[dict]) -> tuple[list[str], list[str]]:
    """Product nouns written in ``query``: catalog names first, then other nouns.

    The first list holds the catalog names the text resolves to. The second
    holds what was written but does not resolve to one product, either because
    several match or because none does. Both are for a caller that will look
    the names up itself and report what it finds.
    """

    ignored: list[dict[str, str]] = []
    names, remaining = _catalog_mentions(query, products, ignored)
    _unknown_in_slots(remaining, "order_exclude_item", ignored)
    others = [entry["value"] for entry in ignored if entry["name"] == "product_name"]
    return names, others


def _catalog_mentions(query: str, products: list[dict], ignored: list) -> tuple[list[str], str]:
    """Match canonical names and noun heads longest-first. Tied aliases require clarification."""

    aliases: dict[str, set[str]] = {}
    canonical: dict[str, set[str]] = {}
    for product in products:
        name = product["name"]
        full = "".join(name.split())
        canonical.setdefault(full, set()).add(name)
        words = [word for word in name.split() if not re.fullmatch(r"\d+\D*", word)]
        if words:
            for alias in (full, "".join(words), words[-1]):
                aliases.setdefault(alias, set()).add(name)
    if not aliases:
        return [], query
    alternatives = [
        r"\s*".join(map(re.escape, alias)) for alias in sorted(aliases, key=len, reverse=True)
    ]
    # Match the noun, leaving Korean particles and list separators outside the span.
    pattern = re.compile(
        r"(?<![\w])(?:" + "|".join(alternatives) + r")"
        r"(?=$|[\s,./!?·]|이랑|하고|랑|와|과|만|은|는|을|를|도|의|이|가|재고|순위|매출)"
    )
    names = []

    def resolve(match: re.Match) -> str:
        term = match.group()
        alias = "".join(term.split())
        choices = canonical.get(alias) or aliases[alias]
        if term in choices or len(choices) == 1:
            name = term if term in choices else next(iter(choices))
            if name not in names:
                names.append(name)
        else:
            _unknown_product(ignored, term, ambiguous=True)
        return "◇"

    # A list conjunction may have no space before the following noun.
    query = re.sub(r"(이랑|랑|하고)(?=\w)", r"\1 ", query)
    remaining = pattern.sub(resolve, query)
    return names, remaining


# An unknown noun is only actionable in an explicit inventory, ranking,
# adjustment or exclusion slot. Known catalog names can occur more freely.
_LOOKUP = re.compile(r"재고|품절|순위|랭킹|몇\s*개|\d+\s*개(?:만|씩)?\s*(?:줄여|늘려|조정)")
_LIST_SEPARATOR = re.compile(r"(?:이랑|랑|하고|[,+·/]|[와과](?=\s))")
_SLOT_MODIFIERS = re.compile(
    r"(?<!\w)(?:"
    + "|".join(pattern for _, pattern in (*_UNSUPPORTED, *_PERIODS))
    + r"|주말|평일|주중|내일|모레|올해|작년|최근|요즘|요새|근래|방금|아까|이번|지난|저번|다음"
    r"|[월화수목금토일]요일|\d+\s*(?:일|주|개월)(?:\s*전)?"
    r"|(?:주문|발주)(?:안)?|채널(?:\s*별)?|매장|포장|배달|딜리버리|테이크아웃"
    r"|객단가|매출|판매(?:량)?|실적|객수|(?:결제|주문)?\s*건\s*수|주문\s*수|지표"
    r"|현재|지금|추천|옵션|기준|대비|전체|인기|베스트|최고|가장|많이|잘\s*팔린"
    r"|부족한?|위험한?|남은|어떤|무슨|모든|해당|제일|우리|상품|품목|메뉴|제품"
    r"|현황|상태|비교|추이|분석|상위|위험|수량|정도|기간|조건|일정|요일|평균|합계|언제|얼마|얼마나|날|때|량|양|수|좀|◇"
    r")(?:에서|으로|이랑|하고|랑|와|과|만|은|는|을|를|에|의|도|이|가|별)?(?!\w)",
    re.I,
)


_REQUEST_VERB = re.compile(r"알려|보여|어때|있어|얼마|확인")


def _unknown_in_slots(
    text: str, intent: str, ignored: list, categories: frozenset[str] = frozenset()
) -> None:
    if intent == "order_exclude_item":
        slot = text
    elif match := _LOOKUP.search(text):
        if intent == "ORDER" and not re.search(r"\d", match[0]):
            # In an order request only a quantity change names a product slot.
            return
        slot = text[: match.start()]
        tail = text[match.end() :]
        if not slot.strip() and match[0] in {"재고", "순위", "랭킹"} and _REQUEST_VERB.search(tail):
            # Inverted lookup, e.g. "재고 <name> 알려줘".
            slot = _REQUEST_VERB.split(tail)[0]
    else:
        return
    for part in _LIST_SEPARATOR.split(slot):
        value = _SLOT_MODIFIERS.sub(" ", part).strip(" '\"‘’")
        value = re.sub(r"(?:만|은|는|을|를|도|의)$", "", value)
        if value in categories:
            # A category is not a product: say the filter was not applied.
            if not any(entry["name"] == "category" for entry in ignored):
                ignored.append(
                    {
                        "name": "category",
                        "value": value,
                        "reason": f"‘{value}’ 분류로 좁히는 조건은 지원하지 않습니다",
                    }
                )
            continue
        # A remaining clause is not evidence of a product name, and neither is the one
        # syllable left over from an adjective ("높은", "많은").
        if re.fullmatch(r"[가-힣A-Za-z0-9]{2,40}", value) and not value.isdigit():
            _unknown_product(ignored, value)


def extract_params(
    query: str,
    intent: str,
    today: date,
    products: list[dict] | None = None,
    *,
    ignored: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Extract only explicit slots. Product values must resolve in the supplied catalog."""

    ignored = ignored if ignored is not None else []
    params: dict[str, Any] = {}
    product_intent = intent in _SALES_INTENTS or intent in {
        "PRODUCTION",
        "order_exclude_item",
        "ORDER",
    }
    if product_intent:
        scope = query
        if intent == "order_exclude_item":
            clauses = re.split(rules.EXCLUDE, query)
            if len(clauses) > 1:
                scope = ", ".join(
                    re.split(r"넣고|포함하고|담고|추가하고", clause)[-1] for clause in clauses[:-1]
                )
        names, remaining = _catalog_mentions(scope, products or [], ignored)
        if products is not None:
            categories = frozenset(
                str(product["category"]) for product in products if product.get("category")
            )
            _unknown_in_slots(remaining, intent, ignored, categories)
        if intent == "order_exclude_item":
            params.update(base_option=_base_option(query), exclude_items=names)
        elif names:
            params["product_name"] = names[0]
            for name in names[1:]:
                ignored.append(
                    {
                        "name": "product_name",
                        "value": name,
                        "reason": f"‘{name}’까지 함께 조회할 수 없습니다",
                    }
                )
    if intent in _SALES_INTENTS or intent == "PRODUCTION":
        if period := relative_period_in(query):
            params["relative_period"] = period
        if "객단가" in query:
            params["metric"] = "avg_ticket"
        elif re.search(r"건\s*수|주문\s*수(?!량)|객수", query):
            params["metric"] = "order_count"
        elif re.search(r"매출|\b(?:sales|revenue)\b", query, re.I):
            params["metric"] = "sales"
        if re.search(r"배달|딜리버리", query):
            params["channel"] = "delivery"
        elif re.search(r"포장|테이크아웃", remaining):
            params["channel"] = "takeout"
        elif re.search(r"매장(?!\s*(?:간|별))", query) and not any(
            e["value"] == "전 점포" for e in ignored
        ):
            params["channel"] = "in_store"
    if intent == "ORDER" and rules.order_sub_intent(query) == "ORDER_ADJUST":
        quantity = re.search(r"(\d+)\s*개(?:만|씩)?\s*(줄여|늘려)", query)
        if quantity:
            params["quantity_change"] = int(quantity[1]) * (-1 if quantity[2] == "줄여" else 1)
    if intent == "order_like_reference":
        match = re.search(r"(월|화|수|목|금|토|일)요일", query)
        if match:
            params["reference_date"] = _last_week_weekday(today, WEEKDAYS[match[1]]).isoformat()
    if intent == "order_compare_special":
        match = re.search(r"(추석|설날|설|명절|크리스마스|연말)", query)
        if match:
            params["period_name"] = "설" if match[1] == "설날" else match[1]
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
