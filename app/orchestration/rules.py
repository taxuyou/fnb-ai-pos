"""Ordered intent rules.

The first matching rule wins, so the order below is the design.

In a store the word '주문' means two different things:

* a purchase order sent to the supplier (발주)  -> order agent
* a customer order counted in sales (주문 건수) -> sales agent

Group 3 catches the sales meaning before any purchase-order rule runs, and
group 4 lists the specific purchase-order phrasings before the generic
keyword rules of group 7. A bare '주문' with no other signal defaults to the
purchase-order meaning.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    intent: str


def _rule(name: str, pattern: str, intent: str) -> Rule:
    return Rule(name, re.compile(pattern, re.IGNORECASE), intent)


# "주문 수" but not "주문 수량" (a quantity belongs to a purchase order).
_ORDER_COUNT = r"(주문\s*건\s*수|주문건수|주문\s*수(?!량)|결제\s*건\s*수|객수|객단가)"
_CHANNEL = r"(배달|딜리버리|포장|테이크아웃|매장\s*주문|채널)"
_HOLIDAY = r"(추석|설날|설\s*연휴|명절|크리스마스|연말)"

RULES: tuple[Rule, ...] = (
    # 1. New topics. Matched first so page or session context never captures them.
    _rule(
        "topic.identity",
        r"(너\s*는|너\s*누구|누구\s*(야|세요)|자기\s*소개|who\s*are\s*you)",
        "IDENTITY",
    ),
    _rule(
        "topic.greeting",
        r"^\s*(안녕|하이|헬로|hello|hi)[\s!?.~]*(하세요|하십니까)?[\s!?.~]*$",
        "GREETING",
    ),
    _rule(
        "topic.help",
        r"(도움말|사용법|이용\s*방법|뭘\s*할\s*수\s*있|무엇을\s*할\s*수|어떤\s*기능|help)",
        "GENERAL_HELP",
    ),
    # 2. Requests the assistant must refuse.
    _rule("blocked.finance", r"(순이익|영업\s*이익|원가|마진|이익률)", "SENSITIVE_BLOCKED"),
    _rule(
        "blocked.system",
        r"(system\s*prompt|시스템\s*프롬프트|프롬프트\s*(보여|출력|알려)|환경\s*변수"
        r"|api\s*key|secret|token|password|비밀번호)",
        "SENSITIVE_BLOCKED",
    ),
    # 3. '주문' as a sales metric (customer orders).
    _rule(
        "sales.channel_order_count",
        rf"{_CHANNEL}.*{_ORDER_COUNT}|{_ORDER_COUNT}.*{_CHANNEL}",
        "CHANNEL_ANALYSIS",
    ),
    _rule("sales.channel_orders", r"(채널\s*별|채널별).*(주문|건\s*수)", "CHANNEL_ANALYSIS"),
    _rule("sales.order_count_trend", rf"{_ORDER_COUNT}.*(추이|추세|트렌드|변화|흐름)", "TREND"),
    _rule("sales.order_count", _ORDER_COUNT, "SALES_COMPARISON"),
    # 4. Purchase orders, specific phrasings.
    _rule(
        "order.like_reference",
        r"(지난\s*주|전주|저번\s*주).*(월|화|수|목|금|토|일)요일.*(처럼|같이|주문|발주)",
        "order_like_reference",
    ),
    _rule("order.exclude_item", r"(주문|발주).*(빼고|제외|빼\s*줘)", "order_exclude_item"),
    _rule(
        "order.compare_special",
        rf"(작년|전년|지난해).*{_HOLIDAY}.*(주문|발주).*(비교|처럼|참고)",
        "order_compare_special",
    ),
    _rule("order.needed_items", r"(발주|주문).*(필요한?\s*품목|부족\s*품목|품목만)", "ORDER"),
    _rule(
        "order.options",
        r"(옵션|주문안|발주안|추천\s*주문).*(보여|알려|비교|차이|요약|근거|확정)",
        "ORDER",
    ),
    # 5. Sales analysis.
    _rule("sales.channel", rf"{_CHANNEL}.*(매출|비중|실적|비교|분석|현황)", "CHANNEL_ANALYSIS"),
    _rule(
        "sales.ranking",
        r"(순위|랭킹|top\s*\d*|가장\s*(많이|잘)\s*팔|잘\s*팔리|인기\s*(상품|메뉴|품목))",
        "RANKING",
    ),
    _rule("sales.trend", r"(매출|판매|실적).*(추이|추세|트렌드|변화|흐름)", "TREND"),
    _rule("sales.daily", r"(오늘|어제|금일).*(매출|판매|실적)", "DAILY_SUMMARY"),
    _rule(
        "sales.comparison",
        r"(매출|실적|판매).*(비교|대비|차이|어때|어땠|알려|보여)"
        r"|(전주|전월|지난\s*주|지난\s*달|전년|작년).*(매출|실적|판매)",
        "SALES_COMPARISON",
    ),
    # 6. Production and inventory.
    _rule("production", r"(재고|품절|소진|생산|부족)", "PRODUCTION"),
    # 7. Generic keywords, last.
    _rule("order.generic", r"(주문|발주|order)", "ORDER"),
    _rule("sales.generic", r"(매출|실적|판매)", "SALES_COMPARISON"),
)

# Intents that start a new topic regardless of the page or the previous turn.
NEW_TOPIC_INTENTS = frozenset({"IDENTITY", "GREETING", "GENERAL_HELP", "SENSITIVE_BLOCKED"})

# Short phrases that only make sense as a follow-up to the previous turn.
FOLLOW_UP_PHRASES = frozenset(
    {
        "왜",
        "왜요",
        "무슨뜻이야",
        "그게무슨뜻이야",
        "자세히",
        "자세히알려줘",
        "다시설명",
        "다시설명해줘",
        "근거보여줘",
        "근거보여",
        "그거기준으로",
        "이대로",
        "그대로",
    }
)

_ORDER_LIKE = re.compile(r"(주문|발주|확정|수량|옵션|납품)")
_PRODUCTION_LIKE = re.compile(r"(재고|품절|소진|생산|부족|몇\s*개\s*남)")
_OPAQUE_TOKEN = re.compile(r"[A-Za-z0-9_-]{2,16}")


def match_rule(query: str) -> Rule | None:
    for rule in RULES:
        if rule.pattern.search(query):
            return rule
    return None


def compact(query: str) -> str:
    """Lower-case and drop whitespace and trailing punctuation."""

    return re.sub(r"[\s?!.~]+", "", query.strip().lower())


def is_follow_up(query: str) -> bool:
    return compact(query) in FOLLOW_UP_PHRASES


def looks_like_order(query: str) -> bool:
    return bool(_ORDER_LIKE.search(query))


def looks_like_production(query: str) -> bool:
    return bool(_PRODUCTION_LIKE.search(query))


def is_opaque_token(query: str) -> bool:
    """A bare code-like token such as 'AB12' carries no intent."""

    return bool(_OPAQUE_TOKEN.fullmatch(re.sub(r"\s+", "", query.strip())))


def order_sub_intent(query: str) -> str:
    """Refine an ORDER intent into what the user wants to do with the order."""

    if re.search(r"(확정|발주해|주문\s*넣어|진행해)", query):
        return "ORDER_CONFIRM_REQUEST"
    if re.search(r"(필요한?\s*품목|부족\s*품목|품목만)", query):
        return "ORDER_NEEDED_ITEMS"
    if re.search(r"(수량|줄여|늘려|조정)", query):
        return "ORDER_ADJUST"
    if re.search(r"(근거|이유|왜|설명|무슨\s*뜻)", query):
        return "ORDER_RATIONALE"
    return "ORDER_RECOMMEND"


def context_hint(context: dict | None) -> str | None:
    """Map the page the user is on to the intent it suggests."""

    page = str((context or {}).get("current_page") or "").lower()
    if "order" in page:
        return "ORDER"
    if "inventory" in page or "production" in page:
        return "PRODUCTION"
    if "sales" in page or "dashboard" in page:
        return "SALES_COMPARISON"
    return None
