"""Decides whether a message goes to the tool agent or stays on the older path.

The SESSION and RULE stages run first. This gate then looks at what they
decided and at the message itself, and names a reason when the request needs
more than one lookup or an edit of the open draft. No reason means the older
path answers: the blocked topics, greetings, help, cancellation and every
single-intent utterance stay where they were.

The gate is deterministic in both LLM modes. What differs is who plans after
it: fixed patterns in mock mode, the model in live mode. ``unmatched`` is the
only reason the mock planner usually declines.
"""

from __future__ import annotations

import re
from typing import Any

from app.orchestration import rules
from app.orchestration.trace import DecisionTrace, IntentResult

# These rules always answer on the older path, whatever else the message says.
ALWAYS_FAST_RULES = frozenset(
    {
        "blocked.finance",
        "blocked.system",
        "topic.identity",
        "topic.greeting",
        "topic.help",
        "order.cancel",
    }
)

DRAFT_EDIT = "draft_edit"
DRAFT_RISK = "draft_risk"
COMPOUND = "compound"
MULTI_STEP_ORDER = "multi_step_order"
WEEKEND_PREP = "weekend_prep"
WASTE = "waste"
REVERSE_RANKING = "reverse_ranking"
CATEGORY_RANKING = "category_ranking"
HQ_OVERVIEW = "hq_overview"
UNMATCHED = "unmatched"

# The sub-intents a tool-agent turn about the open draft is stored with.
DRAFT_SUB_INTENTS = frozenset({"ORDER_DRAFT_PATCH", "ORDER_DRAFT_RISK"})

EXCLUDE = re.compile(r"빼고|빼\s*줘|빼\s*주세요|제외")
DELTA = re.compile(r"(\d+)\s*개\s*(?:만|씩|를|을)?\s*(?:더\s*)?(줄여|줄이|빼|늘려|늘리|더|추가)")
SET = re.compile(r"(\d+)\s*개로")
CLAMP = re.compile(r"안전\s*범위|적정\s*범위|권장\s*범위")
_DRAFT_WORD = re.compile(r"초안")
_PURCHASE = re.compile(r"주문|발주")
_RISK_WORD = re.compile(r"위험|품절|폐기")
_PROMOTION = re.compile(r"프로모션|행사|할인")
_WEEKEND = re.compile(r"주말.*(?:추천|발주|주문)")
_WASTE = re.compile(r"폐기")
_WASTE_RISK = re.compile(r"폐기\s*위험")
_REVERSE = re.compile(
    r"안\s*팔[리린려]|안\s*나가|덜\s*팔[리린려]|적게\s*팔[리린려]|판매\s*(?:부진|저조)|꼴찌|최하위"
)
# A category word standing on its own, not the tail of a product name such as 소금빵.
_CATEGORY_WORDS = {
    "빵": "베이커리",
    "베이커리": "베이커리",
    "음료": "음료",
    "음료수": "음료",
    "푸드": "푸드",
    "식사": "푸드",
    "소모품": "소모품",
}
_CATEGORY = re.compile(
    r"(?<![가-힣])(" + "|".join(sorted(_CATEGORY_WORDS, key=len, reverse=True)) + r")"
    r"(?=$|[\s,.!?]|은|는|이|가|중|류|만|도)"
)
_ALL_STORES = re.compile(rules.ALL_STORES)
_SALES_INTENTS = frozenset(
    {"SALES_COMPARISON", "CHANNEL_ANALYSIS", "TREND", "RANKING", "DAILY_SUMMARY"}
)


def category_in(message: str) -> str | None:
    """The product category the message names with a word of its own, if any."""

    match = _CATEGORY.search(message)
    return _CATEGORY_WORDS[match.group(1)] if match else None


def edit_operation_count(message: str) -> int:
    """How many draft edits the message asks for: exclusions, changes, targets, clamps."""

    return (
        len(EXCLUDE.findall(message))
        + len(DELTA.findall(message))
        + len(SET.findall(message))
        + len(CLAMP.findall(message))
    )


def _previous_turn_was_about_draft(recent_messages: list[dict[str, Any]]) -> bool:
    for message in reversed(recent_messages):
        if message.get("role") != "assistant":
            continue
        trace = message.get("trace") or {}
        return trace.get("mode") == "tool_agent" and trace.get("sub_intent") in DRAFT_SUB_INTENTS
    return False


def _draft_reason(
    message: str, rule: str | None, recent_messages: list[dict[str, Any]]
) -> str | None:
    """A reason when the message is about the draft open on the screen."""

    names_draft = bool(_DRAFT_WORD.search(message))
    if rules.is_risk_question(message) and _previous_turn_was_about_draft(recent_messages):
        return DRAFT_RISK
    if names_draft and _RISK_WORD.search(message) and not edit_operation_count(message):
        return DRAFT_RISK
    if CLAMP.search(message) or SET.search(message):
        return DRAFT_EDIT
    if rule == "order.adjust_quantity":
        return DRAFT_EDIT
    if EXCLUDE.search(message) and (names_draft or not _PURCHASE.search(message)):
        return DRAFT_EDIT
    if names_draft and DELTA.search(message):
        return DRAFT_EDIT
    return None


def gate_reason(
    message: str,
    *,
    pre: IntentResult | None,
    trace: DecisionTrace,
    active_draft: dict[str, Any] | None,
    recent_messages: list[dict[str, Any]],
) -> str | None:
    """Why this message goes to the tool agent, or None to stay on the older path.

    ``pre`` is the decision of the SESSION and RULE stages, if either matched,
    and ``trace`` is what those stages recorded.
    """

    if trace.response_reason == "missing_anchor" or rules.is_opaque_token(message):
        return None
    rule = trace.matched_rules[0] if trace.matched_rules else None
    if rule in ALWAYS_FAST_RULES:
        return None

    if active_draft is not None:
        reason = _draft_reason(message, rule, recent_messages)
        if reason:
            return reason
    if pre is not None and pre.source == "SESSION":
        return None

    if trace.response_reason == "compound_request":
        return COMPOUND
    if _ALL_STORES.search(message) and (pre is None or pre.intent in _SALES_INTENTS):
        return HQ_OVERVIEW
    if (
        pre is not None
        and pre.intent in {"order_like_reference", "order_exclude_item"}
        and _PROMOTION.search(message)
    ):
        return MULTI_STEP_ORDER
    if (
        _WASTE.search(message)
        and not _WASTE_RISK.search(message)
        and (pre is None or pre.intent in _SALES_INTENTS)
    ):
        return WASTE
    if _REVERSE.search(message) and (pre is None or pre.intent == "RANKING"):
        return REVERSE_RANKING
    if pre is not None and pre.intent == "RANKING" and category_in(message):
        return CATEGORY_RANKING
    if pre is None:
        return WEEKEND_PREP if _WEEKEND.search(message) else UNMATCHED
    return None
