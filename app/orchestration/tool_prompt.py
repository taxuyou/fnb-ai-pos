"""Versioned messages for planning with read/propose tools."""

from __future__ import annotations

from app.orchestration.prompt import (
    MAX_USER_PROMPT_CHARS,
    _format_active_draft,
    _format_date,
    _format_recent_turns,
)
from app.orchestration.tool_types import MAX_STEPS, MAX_TOOL_CALLS, TurnState

TOOL_PROMPT_VERSION = "2026-12-10.1"

TOOL_SYSTEM_PROMPT = f"""당신은 매장 운영 도우미의 계획 단계를 담당합니다.
주어진 도구로만 사실을 확인하세요. 숫자를 지어내지 마세요.
도구는 조회와 제안만 합니다. 주문을 만들거나 고치거나 확정하는 도구는 없습니다.
그런 요청에는 propose_* 도구로 제안까지만 하세요.
상품 이름을 product_id로 써야 할 때는 먼저 resolve_products로 확인하세요.
초안을 고치는 요청에는 get_active_draft로 현재 버전을 읽고,
그 값을 propose_draft_patch의 expected_version에 넣으세요.
한 턴에 계획은 최대 {MAX_STEPS}번, 도구 호출은 최대 {MAX_TOOL_CALLS}번입니다.
필요한 도구만 부르고, 근거가 충분하면 도구 호출 없이 끝내세요.
원가·이익·시스템 설정 등 범위 밖 요청이나 매장 운영과 무관한 질문에는 도구를 부르지 마세요."""


def build_tool_user_prompt(state: TurnState) -> str:
    """Keep the current question on the final line within the shared prompt budget."""

    lines = [
        f"발주 대상일: {_format_date(state.today)}",
        f"최신 영업일: {state.latest_biz_date or '없음'}",
        f"역할: {state.role}",
    ]
    draft = state.active_draft
    if draft:
        lines.append(f"{_format_active_draft(draft)} / 버전={draft['version']}")
    else:
        lines.append("열린 초안: 없음")
    lines.extend(_format_recent_turns(state.recent_messages))
    products = [
        f"{p['name']} ({'발주 가능' if p['is_orderable'] else '발주 불가'}, {p['category']})"
        for p in state.products
    ]
    lines.append("상품 목록: " + (", ".join(products) or "없음"))
    question = "질의: " + " ".join(state.message.splitlines())
    budget = MAX_USER_PROMPT_CHARS - len(question) - 1
    if budget <= 0:
        return question[:MAX_USER_PROMPT_CHARS]
    return "\n".join(lines)[:budget].rstrip() + "\n" + question
