"""Ordered intent rules. Customer order metrics take precedence over purchase orders."""

from __future__ import annotations

import re
from dataclasses import dataclass

RULES_VERSION = "2026-12-10.3"


@dataclass(frozen=True)
class Rule:
    name: str
    pattern: re.Pattern[str]
    intent: str


def _rule(name: str, pattern: str, intent: str) -> Rule:
    return Rule(name, re.compile(pattern, re.IGNORECASE | re.DOTALL), intent)


_ORDER_COUNT = r"(?:주문\s*건\s*수|주문\s*수(?!량)|결제\s*건\s*수|객수|객단가)"
_CHANNEL = r"(?:배달|딜리버리|포장|테이크아웃|매장|채널)"
_HOLIDAY = r"(?:추석|설날|설\s*연휴|명절|크리스마스|연말)"
_RANK = r"(?:순위|랭킹|\btop\s*\d*|(?:가장\s*)?많이\s*팔|잘\s*(?:팔[리린려]|나가)|최고\s*매출|베스트|인기\s*(?:상품|메뉴|품목))"
_SALES = r"(?:매출|판매|실적|팔렸|팔려|팔았|장사)"
_TREND = r"(?:추이|추세|트렌드|변화|흐름)"
_PURCHASE = r"(?:발주|주문안|주문\s*(?:해|넣|추천)|추천\s*주문)"
_RISK_QUESTION = r"^\s*(?:(?:그럼|그러면|그런데|그렇다면)[,\s]*)?위험한\s*(?:건|것)(?:\s*(?:뭐야|뭐지|은))?[\s?!.~]*$"
SCHEDULE = r"(?:일정|예정일|일자|날짜|시간)"
_STOCK = r"(?:재고|품절|소진|생산)"
_CANCEL = r"(?:하지\s*(?:마|말)|안\s*(?:할|해|하겠)|취소)"
ALL_STORES = r"(?:(?:전|전체|모든)\s*(?:점포|매장|지점)|(?:점포|매장|지점)\s*(?:간|별)(?=\s*비교))"
EXCLUDE = r"(?:빼고|제외|빼\s*줘)"
# "Order what is running low": the order agent answers this from stock on hand.
_NEEDED_ITEMS = rf"(?:발주|주문).*(?:필요한?\s*품목|부족\s*품목|품목만)|(?:{_STOCK}|부족).*(?:발주|주문)(?!\s*건)"

RULES: tuple[Rule, ...] = (
    _rule("blocked.finance", r"순이익|영업\s*이익|원가|마진|이익률", "SENSITIVE_BLOCKED"),
    _rule(
        "blocked.system",
        r"system\s*prompt|시스템\s*프롬프트|프롬프트\s*(?:보여|출력|알려)|환경\s*변수"
        r"|api\s*(?:key|키)|secret|시크릿|\btoken\b|토큰|password|비밀번호",
        "SENSITIVE_BLOCKED",
    ),
    _rule(
        "topic.identity",
        r"(?:너\s*(?:는|넌)?\s*(?:누구|뭐야|뭐니)|누구\s*(?:야|세요)|자기\s*소개|who\s*are\s*you)",
        "IDENTITY",
    ),
    _rule(
        "topic.greeting",
        r"^\s*(안녕|하이|헬로|hello|hi)[\s!?.~]*(하세요|하십니까)?[\s!?.~]*$",
        "GREETING",
    ),
    _rule(
        "topic.help",
        r"도움말|사용법|이용\s*방법|뭘\s*할\s*수\s*있|무엇을\s*할\s*수|어떤\s*기능|\bhelp\b",
        "GENERAL_HELP",
    ),
    _rule("order.cancel", rf"(?:주문|발주).*?{_CANCEL}|취소.*(?:주문|발주)", "FAQ"),
    # No agent can combine sales or ranking filters with a purchase proposal or with stock.
    _rule(
        "compound.domains",
        rf"^(?=.*{_PURCHASE})(?=.*(?:{_RANK}|매출|판매량))"
        rf"|^(?=.*{_STOCK})(?=.*(?:{_RANK}|매출))",
        "FAQ",
    ),
    _rule(
        "sales.channel_order_count",
        rf"{_CHANNEL}.*{_ORDER_COUNT}|{_ORDER_COUNT}.*{_CHANNEL}",
        "CHANNEL_ANALYSIS",
    ),
    _rule("sales.channel_orders", r"채널\s*별.*(?:주문|건\s*수)", "CHANNEL_ANALYSIS"),
    _rule("sales.order_count_trend", rf"{_ORDER_COUNT}.*{_TREND}", "TREND"),
    _rule("sales.order_count", _ORDER_COUNT, "SALES_COMPARISON"),
    _rule(
        "order.like_reference",
        r"(지난\s*주|전주|저번\s*주).*(월|화|수|목|금|토|일)요일.*(처럼|같이|주문|발주)",
        "order_like_reference",
    ),
    _rule(
        "order.exclude_item",
        rf"(?:주문|발주).*{EXCLUDE}|{EXCLUDE}.*(?:주문|발주)",
        "order_exclude_item",
    ),
    _rule(
        "order.compare_special",
        rf"(작년|전년|지난해).*{_HOLIDAY}.*(주문|발주).*(비교|처럼|참고)",
        "order_compare_special",
    ),
    _rule("order.adjust_quantity", r"\d+\s*개(?:만|씩)?\s*(?:줄여|늘려|조정)", "ORDER"),
    _rule("order.needed_items", _NEEDED_ITEMS, "ORDER"),
    _rule(
        "order.options",
        r"(옵션|주문안|발주안|추천\s*주문).*(보여|알려|비교|차이|요약|근거|확정)",
        "ORDER",
    ),
    _rule(
        "sales.channel",
        rf"{_CHANNEL}.*(?:매출|비중|실적|비교|분석|현황)|(?:매출|실적).*{_CHANNEL}|(?:매출|주문)\s*비중",
        "CHANNEL_ANALYSIS",
    ),
    _rule("sales.ranking", _RANK, "RANKING"),
    _rule("sales.trend", rf"{_SALES}.*{_TREND}", "TREND"),
    _rule("sales.daily", rf"(?:오늘|어제|금일).*{_SALES}", "DAILY_SUMMARY"),
    _rule(
        "sales.comparison",
        rf"{_SALES}.*(?:비교|대비|차이|어때|어땠|알려|보여)"
        rf"|(?:전주|전월|지난\s*주|지난\s*달|전년|작년).*{_SALES}",
        "SALES_COMPARISON",
    ),
    _rule("production", rf"{_STOCK}|부족|{_RISK_QUESTION}", "PRODUCTION"),
    _rule("order.generic", r"주문|발주|\border\b", "ORDER"),
    _rule("sales.generic", _SALES, "SALES_COMPARISON"),
)

NEW_TOPIC_INTENTS = frozenset({"IDENTITY", "GREETING", "GENERAL_HELP", "SENSITIVE_BLOCKED"})

# Full-clause matches keep a new, substantive topic from inheriting an old one.
_FOLLOW_UP = {
    "why": r"(?:왜(?:요|그래|그런거야|그렇지)?|(?:그)?(?:근거|이유)(?:가뭐야|는|를)?(?:알려|보여|설명)?(?:줘|주세요)?)",
    "detail": r"(?:(?:그게)?무슨뜻(?:이야|인지)?|(?:좀더|더)?자세히(?:알려|설명|보여)?(?:해)?(?:줘|주세요)?|다시설명(?:해)?(?:줘|주세요)?)",
    "proceed": r"(?:(?:이대로|그대로|그거기준으로|그렇게)(?:진행|확정)?(?:해|해줘|해주세요)?|진행해(?:줘|주세요)?)",
}
_ADJUST = r"수량|줄여|늘려|조정"
_PROCEED = r"확정|발주해|주문\s*넣어|진행해|그렇게\s*해줘"
_ORDER_LIKE = re.compile(rf"주문|발주|옵션|납품|배송\s*{SCHEDULE}|위험한\s*건|{_ADJUST}|{_PROCEED}")
_PRODUCTION_LIKE = re.compile(rf"{_STOCK}|부족|몇\s*개\s*(?:남|있|[?!.~]*$)")
_SALES_LIKE = re.compile(
    r"(?:지난|저번|이번)\s*(?:주|달)|전주|전월|얼마나\s*(?:늘|줄)|지난번.*비교"
)
_OPAQUE_TOKEN = re.compile(r"[A-Za-z0-9_-]{2,32}")


def requested_clause(query: str) -> str:
    """A correction drops the rejected clause from both routing and slot extraction."""

    tail = re.split(r"말고|말구", query)[-1].strip(" ,")
    return tail or query


def matching_rules(query: str) -> list[Rule]:
    clause = re.sub(ALL_STORES, "", requested_clause(query))
    return [
        rule
        for rule in RULES
        if rule.pattern.search(query if rule.intent == "SENSITIVE_BLOCKED" else clause)
    ]


def match_rule(query: str) -> Rule | None:
    return next(iter(matching_rules(query)), None)


def compact(query: str) -> str:
    return re.sub(r"[\s?!.~,]+", "", query.strip().lower())


def follow_up_kind(query: str) -> str | None:
    phrase = re.sub(r"^(?:그럼|그러면|그런데|그렇다면|그걸|좀)+", "", compact(query))
    return next(
        (kind for kind, pattern in _FOLLOW_UP.items() if re.fullmatch(pattern, phrase)), None
    )


def is_follow_up(query: str) -> bool:
    return follow_up_kind(query) is not None


def is_risk_question(query: str) -> bool:
    return bool(re.fullmatch(_RISK_QUESTION, query))


def looks_like_order(query: str) -> bool:
    return bool(_ORDER_LIKE.search(query))


def looks_like_production(query: str) -> bool:
    return bool(_PRODUCTION_LIKE.search(query))


def looks_like_sales(query: str) -> bool:
    return bool(_SALES_LIKE.search(query))


def is_opaque_token(query: str) -> bool:
    """Skip code-shaped strings; ordinary English words remain eligible for the LLM."""

    token = query.strip()
    return bool(
        _OPAQUE_TOKEN.fullmatch(token)
        and (re.search(r"[\d_-]", token) or token.upper() in {"QWERTY", "ASDF", "ZXCV"})
    )


def order_sub_intent(query: str) -> str:
    if re.search(r"근거|이유|왜|설명|무슨\s*뜻|어떻게\s*계산|위험한\s*건", query):
        return "ORDER_RATIONALE"
    # A proposal for what is running low, even when phrased as "order it": nothing is saved.
    if re.search(_NEEDED_ITEMS, query):
        return "ORDER_NEEDED_ITEMS"
    if re.search(_PROCEED, query):
        return "ORDER_CONFIRM_REQUEST"
    if re.search(_ADJUST, query):
        return "ORDER_ADJUST"
    return "ORDER_RECOMMEND"


def context_hint(context: dict | None) -> str | None:
    page = str((context or {}).get("current_page") or "").lower()
    if "order" in page:
        return "ORDER"
    if "inventory" in page or "production" in page:
        return "PRODUCTION"
    if "sales" in page or "dashboard" in page:
        return "SALES_COMPARISON"
    return None
