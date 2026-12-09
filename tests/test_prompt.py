"""Prompt contract tests: schema sync, valid few-shots, grounded user prompt."""

from __future__ import annotations

from datetime import date

from app.orchestration.llm_guard import ALLOWED_LLM_INTENTS, IntentParams, validate_intent_reply
from app.orchestration.prompt import (
    FEW_SHOT_EXAMPLES,
    MAX_RECENT_TURNS,
    MAX_USER_PROMPT_CHARS,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    PromptContext,
    build_user_prompt,
)


def _schema_enum_values() -> set[str]:
    schema = IntentParams.model_json_schema()
    values: set[str] = set()
    for prop in schema.get("properties", {}).values():
        if "enum" in prop:
            values.update(prop["enum"])
        for branch in prop.get("anyOf", []):
            if isinstance(branch, dict) and "enum" in branch:
                values.update(branch["enum"])
    return values


def test_prompt_version_is_bumped():
    assert PROMPT_VERSION
    assert PROMPT_VERSION != "2026-12-10"


def test_system_prompt_contains_all_allowed_intents_and_schema_contract():
    for intent in ALLOWED_LLM_INTENTS:
        assert intent in SYSTEM_PROMPT

    schema = IntentParams.model_json_schema()
    for param_key in schema["properties"]:
        assert param_key in SYSTEM_PROMPT

    for enum_value in _schema_enum_values():
        assert enum_value in SYSTEM_PROMPT

    assert "YYYY-MM-DD" in SYSTEM_PROMPT
    assert "주문 건수" in SYSTEM_PROMPT
    assert "발주" in SYSTEM_PROMPT
    assert "JSON 객체 하나" in SYSTEM_PROMPT


def test_few_shot_examples_are_present_and_pass_the_guard():
    assert 6 <= len(FEW_SHOT_EXAMPLES) <= 8
    reference_today = date(2025, 3, 12)
    for query, example_json in FEW_SHOT_EXAMPLES:
        assert query in SYSTEM_PROMPT
        assert example_json in SYSTEM_PROMPT
        verdict = validate_intent_reply(example_json, today=reference_today)
        assert verdict.passed, f"Few-shot example failed guard: {example_json} ({verdict})"
        assert verdict.dropped_params == {}, (
            f"Few-shot example has dropped params: {example_json} ({verdict.dropped_params})"
        )


def test_user_prompt_includes_grounding_and_ends_with_query():
    ctx = PromptContext(
        query="브라우니 빼고 발주안 만들어줘",
        today=date(2025, 3, 12),
        latest_biz_date=date(2025, 3, 11),
        current_page="orders",
        products=[
            {"name": "모닝빵", "is_orderable": True},
            {"name": "브라우니", "is_orderable": True},
            {"name": "드립 커피", "is_orderable": False},
        ],
        recent_turns=[
            {"role": "user", "content": "추천 주문 보여줘", "intent": "ORDER"},
            {"role": "assistant", "content": "1주 전 같은 요일 추천안입니다.", "intent": "ORDER"},
            {"role": "user", "content": "소금빵 재고 어때?", "intent": "PRODUCTION"},
            {"role": "assistant", "content": "소금빵 재고가 부족합니다.", "intent": "PRODUCTION"},
        ],
        active_draft={
            "id": "draft-1",
            "status": "DRAFT",
            "total_quantity": 120,
            "items": [
                {"name": "모닝빵", "quantity": 64},
                {"name": "브라우니", "quantity": 56},
            ],
        },
    )

    prompt = build_user_prompt(ctx)

    assert "2025-03-12 (수)" in prompt
    assert "2025-03-11 (화)" in prompt
    assert "현재 화면: orders" in prompt
    assert "상품 목록(발주가능): 모닝빵, 브라우니" in prompt
    assert "상품 목록(발주불가): 드립 커피" in prompt
    assert (
        "진행 중인 초안: id=draft-1, 상태=DRAFT, 총수량=120개 (모닝빵 64개, 브라우니 56개)"
        in prompt
    )
    assert "추천 주문 보여줘" in prompt
    assert "1주 전 같은 요일 추천안입니다." in prompt
    # Paired user/assistant turns carry the intent tag once, not duplicated.
    assert prompt.count("[ORDER]") == 1
    assert prompt.count("[PRODUCTION]") == 1
    assert prompt.splitlines()[-1] == "질의: 브라우니 빼고 발주안 만들어줘"


def test_user_prompt_keeps_only_recent_turns_and_caps_total_length():
    turns = []
    for i in range(8):
        turns.append(
            {
                "role": "user",
                "content": f"질문-{i} " + ("소금빵 " * 40),
                "intent": "ORDER",
            }
        )
        turns.append(
            {
                "role": "assistant",
                "content": f"답변-{i} " + ("모닝빵 " * 40),
                "intent": "ORDER",
            }
        )

    huge_products = [{"name": f"모닝빵 {i}", "is_orderable": True} for i in range(200)]
    huge_draft = {
        "id": "draft-big",
        "status": "DRAFT",
        "total_quantity": 9999,
        "items": [{"name": f"브라우니 {i}", "quantity": i + 1} for i in range(30)],
    }

    ctx = PromptContext(
        query="요즘 손님 반응 어때?",
        today=date(2025, 3, 12),
        latest_biz_date=date(2025, 3, 11),
        current_page="sales",
        products=huge_products,
        recent_turns=turns,
        active_draft=huge_draft,
    )

    prompt = build_user_prompt(ctx)

    assert len(prompt) <= MAX_USER_PROMPT_CHARS
    assert prompt.splitlines()[-1] == "질의: 요즘 손님 반응 어때?"

    # With normal products, only the latest MAX_RECENT_TURNS exchanges are kept.
    normal_ctx = PromptContext(
        query="어제 매출 어때?",
        today=date(2025, 3, 12),
        recent_turns=turns,
    )
    normal_prompt = build_user_prompt(normal_ctx)
    assert normal_prompt.count("[ORDER]") == MAX_RECENT_TURNS
    assert "질문-0" not in normal_prompt
    assert "질문-7" in normal_prompt
    assert normal_prompt.splitlines()[-1] == "질의: 어제 매출 어때?"


def test_user_prompt_flattens_multiline_query_to_last_line():
    ctx = PromptContext(query="전주 대비\n매출 알려줘", today=date(2025, 3, 12))
    prompt = build_user_prompt(ctx)
    assert prompt.splitlines()[-1] == "질의: 전주 대비 매출 알려줘"
