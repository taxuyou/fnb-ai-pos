"""Prompt for the LLM classification stage.

The classifier builds a ``PromptContext`` from the request and this module
turns it into the two messages sent to the model. Keeping the wording here,
with a version, lets a trace say which prompt produced a reply.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.orchestration.llm_guard import (
    ALLOWED_LLM_INTENTS,
    ALLOWED_PARAMS_BY_INTENT,
    IntentParams,
)

# Bump when the wording or the structure of either message changes.
PROMPT_VERSION = "2026-12-10.2"

MAX_USER_PROMPT_CHARS = 2400
MAX_RECENT_TURNS = 4
MAX_TURN_TEXT_CHARS = 100
MAX_DRAFT_ITEMS_PREVIEW = 8

_WEEKDAY_KO = ("월", "화", "수", "목", "금", "토", "일")

_INTENT_DESCRIPTIONS: dict[str, str] = {
    "SALES_COMPARISON": "기간 대비 매출·고객 주문 건수·객단가 비교(예: 전주 대비, 전월 대비, 지난주/지난달 매출)",
    "CHANNEL_ANALYSIS": "매장·포장·배달 채널별 매출·비중·고객 주문 건수 분석",
    "TREND": "최근 매출·고객 주문 건수·객단가의 증감 추세·흐름·손님 반응",
    "RANKING": "판매 수량·매출 기준 인기 품목 순위",
    "DAILY_SUMMARY": "하루(오늘·어제·최신 영업일) 매출·고객 주문 건수 요약",
    "PRODUCTION": "현재 재고·소진 예상 시간·품절 위험·추가 생산 필요 품목 확인",
    "ORDER": "공급처 발주 추천안 조회·근거 설명·부족 품목 발주·초안 수량 조정·확정 절차 안내",
    "order_like_reference": "과거 특정 날짜 판매량 기준으로 발주안을 만들 때",
    "order_exclude_item": "기준 발주안에서 특정 품목을 제외한 발주안을 만들 때",
    "order_compare_special": "작년 추석·설·크리스마스 등 특수 기간과 발주량을 비교할 때",
    "SENSITIVE_BLOCKED": "원가·마진·순이익·영업이익 등 민감 재무 정보나 시스템 프롬프트·비밀정보 요청",
    "FAQ": "매장 운영과 무관하거나 위 의도에 해당하지 않는 일반 질문",
}

_PARAM_HINTS: dict[str, str] = {
    "relative_period": "질의에 기간 표현이 있을 때만 지정(전주 대비=this_week, 전월 대비=this_month, 지난주=last_week, 지난달=last_month)",
    "metric": "매출=sales, 고객 주문 건수=order_count, 객단가=avg_ticket",
    "channel": "매장=in_store, 포장=takeout, 배달=delivery",
    "reference_date": "발주 기준 과거 날짜(ISO 형식 YYYY-MM-DD)",
    "base_option": "기준 발주안(1주 전=last_week, 2주 전=two_weeks, 4주 전=four_weeks)",
    "exclude_items": "발주에서 제외할 정식 상품명 목록",
    "period_name": "비교할 특수 기간명(예: 추석, 설, 크리스마스)",
    "product_name": "특정 품목 질문 시 정식 상품명",
}

FEW_SHOT_EXAMPLES: tuple[tuple[str, str], ...] = (
    (
        "전월 대비 객단가 어때?",
        '{"intent": "SALES_COMPARISON", "params": {"relative_period": "this_month", "metric": "avg_ticket"}}',
    ),
    (
        "지난주 배달 주문 건수 알려줘",
        '{"intent": "CHANNEL_ANALYSIS", "params": {"relative_period": "last_week", "metric": "order_count", "channel": "delivery"}}',
    ),
    (
        "요즘 손님 반응 흐름 어때?",
        '{"intent": "TREND", "params": {"metric": "sales"}}',
    ),
    (
        "잘 나가는 인기 메뉴 알려줘",
        '{"intent": "RANKING", "params": {}}',
    ),
    (
        "지난주 화요일 판매량처럼 발주해줘",
        '{"intent": "order_like_reference", "params": {"reference_date": "2025-03-04"}}',
    ),
    (
        "2주 전 추천안에서 종이 냅킨 200매랑 브라우니 빼고 주문안 만들어줘",
        '{"intent": "order_exclude_item", "params": {"base_option": "two_weeks", "exclude_items": ["종이 냅킨 200매", "브라우니"]}}',
    ),
    (
        "작년 추석 연휴 때랑 발주량 비교해줘",
        '{"intent": "order_compare_special", "params": {"period_name": "추석"}}',
    ),
    (
        "소금빵 지금 얼마나 남았어?",
        '{"intent": "PRODUCTION", "params": {"product_name": "소금빵"}}',
    ),
)


def _unwrap_property_schema(prop: Mapping[str, Any]) -> Mapping[str, Any]:
    """Return the non-null branch of a Pydantic JSON-schema property."""

    any_of = prop.get("anyOf")
    if isinstance(any_of, list):
        for branch in any_of:
            if isinstance(branch, Mapping) and branch.get("type") != "null":
                return branch
    return prop


def _describe_param_type(prop: Mapping[str, Any]) -> str:
    """Format one ``IntentParams`` property directly from its JSON schema."""

    core = _unwrap_property_schema(prop)
    if "enum" in core:
        values = " | ".join(f'"{v}"' for v in core["enum"])
        return f"string ({values})"
    if core.get("format") == "date":
        return "string (ISO 날짜 YYYY-MM-DD)"
    if core.get("type") == "array":
        items = core.get("items") or {}
        item_type = items.get("type", "string")
        limits: list[str] = []
        if "maxItems" in core:
            limits.append(f"최대 {core['maxItems']}개")
        if "minLength" in items or "maxLength" in items:
            limits.append(f"항목 {items.get('minLength', 0)}~{items.get('maxLength', '')}자")
        suffix = f" ({', '.join(limits)})" if limits else ""
        return f"array[{item_type}]{suffix}"
    if core.get("type") == "string":
        if "maxLength" in core:
            min_len = core.get("minLength")
            bound = f"{min_len}~{core['maxLength']}자" if min_len else f"최대 {core['maxLength']}자"
            return f"string ({bound})"
        return "string"
    return str(core.get("type", "any"))


def _build_system_prompt() -> str:
    """Generate ``SYSTEM_PROMPT`` from ``ALLOWED_LLM_INTENTS`` and ``IntentParams``."""

    schema = IntentParams.model_json_schema()
    properties: Mapping[str, Mapping[str, Any]] = schema.get("properties", {})

    intent_lines = []
    for name in sorted(ALLOWED_LLM_INTENTS):
        desc = _INTENT_DESCRIPTIONS.get(name, "")
        allowed = sorted(ALLOWED_PARAMS_BY_INTENT.get(name, ()))
        allowed_text = ", ".join(allowed) if allowed else "없음"
        intent_lines.append(f"- {name}: {desc} [허용 params: {allowed_text}]")

    param_lines = []
    for key, prop in properties.items():
        type_desc = _describe_param_type(prop)
        hint = _PARAM_HINTS.get(key, "")
        suffix = f" — {hint}" if hint else ""
        param_lines.append(f"- {key}: {type_desc}{suffix}")

    example_lines = [f"질의: {q}\n응답: {a}" for q, a in FEW_SHOT_EXAMPLES]

    return "\n".join(
        [
            "당신은 베이커리 카페 매장 운영 도우미의 질의 분류기입니다.",
            "사용자 질의를 아래 허용 의도 12개 중 하나로 분류하고 필요한 params만 추출하세요.",
            "",
            "[의도 목록과 경계]",
            *intent_lines,
            "",
            "[분류 경계 규칙]",
            "- 고객이 매장에서 결제한 '주문 건수·객수·객단가'는 매출 계열(SALES_COMPARISON, CHANNEL_ANALYSIS, TREND, DAILY_SUMMARY)입니다.",
            "- 공급처에 물건을 넣는 '발주·주문안·수량'은 발주 계열(ORDER, order_like_reference, order_exclude_item, order_compare_special)입니다.",
            "- 질의에 기간 표현이 없으면 relative_period를 넣지 마세요.",
            "- product_name과 exclude_items는 사용자 메시지의 상품 목록에 있는 정식 상품명을 그대로 쓰세요.",
            "- 허용되지 않은 params 키나 추측 값은 넣지 마세요.",
            "",
            "[params 스키마]",
            *param_lines,
            "",
            "[출력 형식]",
            '반드시 JSON 객체 하나로만 답하세요: {"intent": "...", "params": {...}}',
            "JSON 앞뒤에 설명 문장, 배열, 마크다운 설명을 붙이지 마세요.",
            "",
            "[예시]",
            *example_lines,
        ]
    )


SYSTEM_PROMPT = _build_system_prompt()


@dataclass(frozen=True)
class PromptContext:
    """Everything the user message may draw on. All of it comes from the request."""

    query: str
    # The day an order is being planned for (the classifier's ``today``).
    today: date
    # The last day that has sales data, if any.
    latest_biz_date: date | None = None
    current_page: str | None = None
    # ``{"name": str, "is_orderable": bool}`` for the store's active products.
    products: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    # Earlier turns, oldest first: ``{"role": "user"|"assistant", "content": str, "intent": str|None}``.
    recent_turns: Sequence[Mapping[str, Any]] = field(default_factory=tuple)
    # ``{"id", "status", "total_quantity", "items": [{"name", "quantity"}]}`` or ``None``.
    active_draft: Mapping[str, Any] | None = None


def _format_date(day: date) -> str:
    return f"{day.isoformat()} ({_WEEKDAY_KO[day.weekday()]})"


def _compact_text(text: Any, limit: int) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(limit - 1, 1)].rstrip() + "…"


def _format_products(products: Sequence[Mapping[str, Any]]) -> list[str]:
    orderable: list[str] = []
    non_orderable: list[str] = []
    for item in products:
        name = " ".join(str(item.get("name") or "").split())
        if not name:
            continue
        if item.get("is_orderable", True):
            orderable.append(name)
        else:
            non_orderable.append(name)
    lines: list[str] = []
    if orderable:
        lines.append(f"상품 목록(발주가능): {', '.join(orderable)}")
    if non_orderable:
        lines.append(f"상품 목록(발주불가): {', '.join(non_orderable)}")
    return lines


def _format_active_draft(draft: Mapping[str, Any] | None) -> str | None:
    if not draft:
        return None
    parts: list[str] = []
    if draft.get("id"):
        parts.append(f"id={draft['id']}")
    if draft.get("status"):
        parts.append(f"상태={draft['status']}")
    if draft.get("total_quantity") is not None:
        parts.append(f"총수량={draft['total_quantity']}개")
    items = draft.get("items") or []
    item_labels: list[str] = []
    for entry in items[:MAX_DRAFT_ITEMS_PREVIEW]:
        name = " ".join(str(entry.get("name") or "").split())
        qty = entry.get("quantity")
        if name and qty is not None:
            item_labels.append(f"{name} {qty}개")
        elif name:
            item_labels.append(name)
    if len(items) > MAX_DRAFT_ITEMS_PREVIEW:
        item_labels.append(f"외 {len(items) - MAX_DRAFT_ITEMS_PREVIEW}종")
    summary = ", ".join(parts)
    if item_labels:
        summary = f"{summary} ({', '.join(item_labels)})" if summary else ", ".join(item_labels)
    return f"진행 중인 초안: {summary}" if summary else None


def _format_recent_turns(turns: Sequence[Mapping[str, Any]]) -> list[str]:
    """Pair user/assistant turns so the same intent is not repeated, capped to 4 turns."""

    exchanges: list[str] = []
    index = 0
    total = len(turns)
    while index < total:
        current = turns[index]
        role = str(current.get("role") or "")
        content = _compact_text(current.get("content"), MAX_TURN_TEXT_CHARS)
        intent = current.get("intent")
        if role == "user":
            assistant_text = ""
            if index + 1 < total and str(turns[index + 1].get("role") or "") == "assistant":
                nxt = turns[index + 1]
                assistant_text = _compact_text(nxt.get("content"), MAX_TURN_TEXT_CHARS)
                if not intent:
                    intent = nxt.get("intent")
                index += 2
            else:
                index += 1
            if not content and not assistant_text:
                continue
            tag = f"[{intent}] " if intent else ""
            if assistant_text:
                exchanges.append(f"- {tag}사용자: {content} / 도우미: {assistant_text}")
            else:
                exchanges.append(f"- {tag}사용자: {content}")
        else:
            index += 1
            if not content:
                continue
            tag = f"[{intent}] " if intent else ""
            exchanges.append(f"- {tag}도우미: {content}")

    recent = exchanges[-MAX_RECENT_TURNS:]
    if not recent:
        return []
    return ["최근 대화:", *recent]


def build_user_prompt(context: PromptContext) -> str:
    """The user message. Its last line is always ``질의: <query>``."""

    single_line_query = context.query.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    query_line = f"질의: {single_line_query}"
    if len(query_line) >= MAX_USER_PROMPT_CHARS:
        return query_line[:MAX_USER_PROMPT_CHARS]

    header_lines: list[str] = [f"오늘: {_format_date(context.today)}"]
    if context.latest_biz_date is not None:
        header_lines.append(f"최신 영업일: {_format_date(context.latest_biz_date)}")
    if context.current_page:
        header_lines.append(f"현재 화면: {context.current_page}")

    header_lines.extend(_format_products(context.products))
    draft_line = _format_active_draft(context.active_draft)
    if draft_line:
        header_lines.append(draft_line)
    header_lines.extend(_format_recent_turns(context.recent_turns))

    prefix = "\n".join(header_lines)
    budget = MAX_USER_PROMPT_CHARS - len(query_line) - 1
    if len(prefix) > budget:
        prefix = prefix[: max(budget - 1, 0)].rstrip() + "…" if budget > 1 else ""
    return f"{prefix}\n{query_line}" if prefix else query_line
