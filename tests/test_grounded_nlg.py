"""Tests for grounded NLG summarization, state-claim detection, and numeric verification."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.orchestration.grounded_nlg import (
    MAX_SUMMARY_CHARS,
    MAX_TOOL_OUTPUT_CHARS,
    NLG_PROMPT_VERSION,
    NLG_SYSTEM_PROMPT,
    GroundedNlg,
    find_state_claims,
    verify_grounded_numbers,
)
from app.services.llm import MockLLMGateway, OpenAICompatGateway

BASE_URL = "http://test/v1"
FAKE_BEARER = "placeholder-bearer-value"
TRACE_KEYS = {"enabled", "used", "fallback_reason", "ungrounded_tokens", "duration_ms"}

SAMPLE_FALLBACK = "지난주 매출은 986,400원으로 직전 주 대비 +12.3% 증가했습니다."
SAMPLE_OUTPUTS: list[dict[str, Any]] = [
    {
        "tool": "get_sales_comparison",
        "output": {
            "status": "ok",
            "metric": "sales_amount",
            "period": {
                "start": "2025-03-11",
                "end": "2025-03-17",
                "days": 7,
                "label": "2025-03-11 ~ 2025-03-17",
            },
            "current": {"sales_amount": 986400, "order_count": 142, "avg_ticket": 6946.48},
            "previous": {"sales_amount": 878360, "order_count": 130, "avg_ticket": 6756.62},
            "change_pct": 12.34,
        },
    }
]


def _ok_body(content: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": content}}]}


def _make_gateway(handler) -> OpenAICompatGateway:
    return OpenAICompatGateway(
        api_key=FAKE_BEARER,
        base_url=BASE_URL,
        model="test-model",
        response_format="json_object",
        transport=httpx.MockTransport(handler),
    )


# ── GroundedNlg integration tests (httpx.MockTransport) ──────────────────


async def test_grounded_summary_passes_and_sends_plain_text_request():
    captured_bodies: list[dict[str, Any]] = []
    summary_text = (
        "3월 11일부터 17일까지 매출은 986,400원이며 주문은 142건입니다. "
        "직전 주 대비 +12.3% 증가했습니다."
    )

    def handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json=_ok_body(summary_text))

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        assert nlg.active is True
        assert NLG_PROMPT_VERSION == "2026-12-10.1"

        result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert result.text == summary_text
    assert set(result.trace.keys()) == TRACE_KEYS
    assert result.trace["enabled"] is True
    assert result.trace["used"] is True
    assert result.trace["fallback_reason"] is None
    assert result.trace["ungrounded_tokens"] == []
    assert isinstance(result.trace["duration_ms"], float)

    assert len(captured_bodies) == 1
    body = captured_bodies[0]
    assert "response_format" not in body
    assert body["messages"][0] == {"role": "system", "content": NLG_SYSTEM_PROMPT}
    assert body["messages"][1]["role"] == "user"
    assert "질문: 지난주 매출 어때?" in body["messages"][1]["content"]
    assert "986400" in body["messages"][1]["content"]


async def test_hallucinated_number_falls_back_with_ungrounded_tokens():
    hallucinated = "지난주 매출은 986,400원이고 내일 예상 매출은 1,250,000원입니다."

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body(hallucinated))

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert result.text == SAMPLE_FALLBACK
    assert set(result.trace.keys()) == TRACE_KEYS
    assert result.trace["enabled"] is True
    assert result.trace["used"] is False
    assert result.trace["fallback_reason"] == "ungrounded_numbers"
    assert result.trace["ungrounded_tokens"] == ["1,250,000"]
    assert hallucinated not in str(result.trace)


async def test_timeout_falls_back_with_timeout_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout(f"timed out at {BASE_URL}", request=request)

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert result.text == SAMPLE_FALLBACK
    assert set(result.trace.keys()) == TRACE_KEYS
    assert result.trace["enabled"] is True
    assert result.trace["used"] is False
    assert result.trace["fallback_reason"] == "timeout"
    assert result.trace["ungrounded_tokens"] == []
    assert BASE_URL not in str(result.trace)


async def test_5xx_falls_back_with_llm_error_reason():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="upstream down")

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert result.text == SAMPLE_FALLBACK
    assert set(result.trace.keys()) == TRACE_KEYS
    assert result.trace["enabled"] is True
    assert result.trace["used"] is False
    assert result.trace["fallback_reason"] == "llm_error"
    assert result.trace["ungrounded_tokens"] == []
    assert "upstream down" not in str(result.trace)


async def test_empty_response_falls_back_with_empty_reason():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body("   \n\t  "))

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert result.text == SAMPLE_FALLBACK
    assert result.trace["enabled"] is True
    assert result.trace["used"] is False
    assert result.trace["fallback_reason"] == "empty"
    assert result.trace["ungrounded_tokens"] == []


async def test_too_long_response_falls_back_with_too_long_reason():
    long_text = "지난주 매출을 요약했습니다. " * 30
    assert len(long_text.strip()) > MAX_SUMMARY_CHARS

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body(long_text))

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert result.text == SAMPLE_FALLBACK
    assert result.trace["enabled"] is True
    assert result.trace["used"] is False
    assert result.trace["fallback_reason"] == "too_long"
    assert result.trace["ungrounded_tokens"] == []


async def test_state_claim_rejected_and_negation_allowed():
    outputs = [
        {
            "tool": "propose_draft_patch",
            "output": {
                "status": "ok",
                "before_total_quantity": 60,
                "after_total_quantity": 50,
                "quantity_delta": -10,
            },
        }
    ]
    fallback = "소금빵 수량을 10개 줄이는 변경안을 준비했습니다. 화면에서 적용해 주세요."

    # State claim must be rejected.
    def claim_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body("소금빵 수량을 10개 줄여 초안에 반영했습니다."))

    gw_claim = _make_gateway(claim_handler)
    try:
        nlg = GroundedNlg(gw_claim, enabled=True)
        res_claim = await nlg.summarize("소금빵 10개 줄여줘", outputs, fallback)
    finally:
        await gw_claim.close()

    assert res_claim.text == fallback
    assert res_claim.trace["used"] is False
    assert res_claim.trace["fallback_reason"] == "state_claim"

    # Negation must pass.
    negated = "소금빵 수량을 10개 줄이는 제안이며 아직 적용하지 않았습니다."

    def neg_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body(negated))

    gw_neg = _make_gateway(neg_handler)
    try:
        nlg = GroundedNlg(gw_neg, enabled=True)
        res_neg = await nlg.summarize("소금빵 10개 줄여줘", outputs, fallback)
    finally:
        await gw_neg.close()

    assert res_neg.text == negated
    assert res_neg.trace["used"] is True
    assert res_neg.trace["fallback_reason"] is None


async def test_append_fallback_keeps_full_fallback_below_summary():
    summary_text = "지난주 매출은 986,400원으로 직전 주 대비 +12.3% 증가했습니다."

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_ok_body(summary_text))

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize(
            "지난주 매출 어때?",
            SAMPLE_OUTPUTS,
            SAMPLE_FALLBACK,
            append_fallback=True,
        )
    finally:
        await gw.close()

    assert result.trace["used"] is True
    assert result.text == f"{summary_text}\n\n{SAMPLE_FALLBACK}"


async def test_disabled_flag_and_mock_gateway_make_zero_calls():
    live_calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal live_calls
        live_calls += 1
        return httpx.Response(200, json=_ok_body("호출되면 안 됩니다."))

    gw = _make_gateway(handler)
    try:
        nlg_off = GroundedNlg(gw, enabled=False)
        assert nlg_off.active is False
        res_off = await nlg_off.summarize(
            "지난주 매출 어때?",
            SAMPLE_OUTPUTS,
            SAMPLE_FALLBACK,
            append_fallback=True,
        )
    finally:
        await gw.close()

    assert live_calls == 0
    assert res_off.text == SAMPLE_FALLBACK
    assert res_off.trace["enabled"] is False
    assert res_off.trace["used"] is False
    assert res_off.trace["fallback_reason"] == "disabled"
    assert res_off.trace["ungrounded_tokens"] == []

    # MockLLMGateway is inactive even when enabled=True.
    mock_gw = MockLLMGateway({"nlg_summary": "호출되면 안 됩니다."})
    nlg_mock = GroundedNlg(mock_gw, enabled=True)
    assert nlg_mock.active is False
    res_mock = await nlg_mock.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    assert len(mock_gw.calls) == 0
    assert res_mock.text == SAMPLE_FALLBACK
    assert res_mock.trace["enabled"] is False
    assert res_mock.trace["used"] is False
    assert res_mock.trace["fallback_reason"] == "disabled"

    # Disabled live gateway (empty key) is also inactive.
    disabled_live = OpenAICompatGateway(
        api_key="",
        base_url=BASE_URL,
        model="test-model",
        allow_empty_api_key=False,
        transport=httpx.MockTransport(handler),
    )
    try:
        nlg_unconfigured = GroundedNlg(disabled_live, enabled=True)
        assert nlg_unconfigured.active is False
        res_unconf = await nlg_unconfigured.summarize(
            "지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK
        )
    finally:
        await disabled_live.close()

    assert live_calls == 0
    assert res_unconf.trace["fallback_reason"] == "disabled"


async def test_prompt_truncates_large_output_but_verifies_against_full_output():
    captured_prompts: list[str] = []
    # Put a target number beyond MAX_TOOL_OUTPUT_CHARS in the serialized JSON.
    filler = [
        {"product_id": f"P{i:03d}", "name": "버터 크루아상", "note": "가" * 80} for i in range(70)
    ]
    large_outputs: list[dict[str, Any]] = [
        {
            "tool": "get_order_options",
            "output": {
                "items": filler,
                "tail_total_amount": 432150,
            },
        }
    ]
    full_json = json.dumps(large_outputs, ensure_ascii=False)
    assert len(full_json) > MAX_TOOL_OUTPUT_CHARS
    assert "432150" not in full_json[:MAX_TOOL_OUTPUT_CHARS]

    summary_with_tail = "전체 발주 예정 금액은 432,150원입니다."

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_prompts.append(body["messages"][1]["content"])
        return httpx.Response(200, json=_ok_body(summary_with_tail))

    gw = _make_gateway(handler)
    try:
        nlg = GroundedNlg(gw, enabled=True)
        result = await nlg.summarize("발주 금액 알려줘", large_outputs, SAMPLE_FALLBACK)
    finally:
        await gw.close()

    assert len(captured_prompts) == 1
    sent_json = captured_prompts[0].split("도구 출력:\n", 1)[1]
    assert len(sent_json) == MAX_TOOL_OUTPUT_CHARS
    assert "432150" not in sent_json
    # Verification still saw the full, untruncated tool_outputs.
    assert result.trace["used"] is True
    assert result.text == summary_with_tail


async def test_summarize_never_raises_on_unexpected_gateway_exception():
    class BrokenGateway:
        mode = "live"
        enabled = True

        async def complete(self, **_kwargs: Any) -> str:
            raise RuntimeError("unexpected internal failure")

    nlg = GroundedNlg(BrokenGateway(), enabled=True)
    result = await nlg.summarize("지난주 매출 어때?", SAMPLE_OUTPUTS, SAMPLE_FALLBACK)
    assert result.text == SAMPLE_FALLBACK
    assert result.trace["enabled"] is True
    assert result.trace["used"] is False
    assert result.trace["fallback_reason"] == "llm_error"
    assert "unexpected internal failure" not in str(result.trace)


# ── find_state_claims unit tests ─────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "초안에 적용했습니다.",
        "소금빵 수량을 초안에 반영했습니다.",
        "변경 내용이 반영되었습니다.",
        "수량이 반영됐습니다.",
        "발주를 확정했습니다.",
        "발주가 확정되었습니다.",
        "발주가 확정됐습니다.",
        "소금빵 20개를 발주했습니다.",
        "내일 발주를 넣었습니다.",
        "버터 크루아상을 주문했습니다.",
        "새 발주 초안을 생성했습니다.",
        "발주 초안을 만들었습니다.",
        "초안 수량을 수정했습니다.",
        "초안을 저장했습니다.",
        "요청을 처리했습니다.",
        "발주를 완료했습니다.",
        "처리가 완료되었습니다.",
        "변경이 완료됐습니다.",
    ],
)
def test_find_state_claims_detects_completed_write_phrases(text: str):
    assert find_state_claims(text)


@pytest.mark.parametrize(
    "text",
    [
        "변경안을 준비했으며 아직 적용하지 않았습니다.",
        "초안은 아직 만들지 않았습니다.",
        "아직 초안에 반영되지 않았습니다.",
        "발주가 아직 확정되지 않았습니다.",
        "아직 발주를 넣지 않았습니다.",
        "화면에서 직접 발주를 넣을 수 있습니다.",
        "아직 안 만들었습니다.",
        "수량을 아직 못 수정했습니다.",
        "초안을 적용했다는 뜻이 아닙니다.",
        "지난주 매출은 986,400원입니다.",
    ],
)
def test_find_state_claims_allows_negations_and_read_only_text(text: str):
    assert find_state_claims(text) == []


# ── verify_grounded_numbers unit tests ───────────────────────────────────


def test_verify_commas_decimals_signs_and_percent():
    outputs = [
        {
            "tool": "get_sales_comparison",
            "output": {
                "sales_amount": 986400,
                "change_pct": 12.3,
                "delta": -10,
                "waste_change_pct": -4.5,
            },
        }
    ]
    summary = "매출은 986,400원(+12.3%)이며 수량 변화는 -10개, 폐기 증감은 −4.5%입니다."
    assert verify_grounded_numbers(summary, outputs) == []


def test_verify_korean_units_expansion_and_malformed_rejection():
    outputs = [
        {
            "tool": "get_hq_summary",
            "output": {
                "store_sales": 986400,
                "annual_sales": 120000000,
                "unit_price": 3000,
                "promo_sales": 20000000,
            },
        }
    ]
    assert verify_grounded_numbers("매출은 98만 6,400원입니다.", outputs) == []
    assert verify_grounded_numbers("연간 매출은 1.2억원입니다.", outputs) == []
    assert verify_grounded_numbers("단가는 3천원입니다.", outputs) == []
    assert verify_grounded_numbers("행사 매출은 2천만원입니다.", outputs) == []

    # Unparseable / malformed Korean unit expressions are treated as ungrounded.
    assert verify_grounded_numbers("매출은 1만억원입니다.", outputs) == ["1만억"]
    assert verify_grounded_numbers("매출은 1만 2억원입니다.", outputs) == ["1만 2억"]
    assert verify_grounded_numbers("매출은 1만 20,000원입니다.", outputs) == ["1만 20,000"]
    assert verify_grounded_numbers("매출은 1.2만 500원입니다.", outputs) == ["1.2만 500"]
    assert verify_grounded_numbers("단가는 3천 1,500원입니다.", outputs) == ["3천 1,500"]


def test_verify_date_components_and_leading_zeros():
    outputs = [
        {
            "tool": "get_sales_comparison",
            "output": {"label": "2025-03-11 ~ 2025-03-17"},
        }
    ]
    assert verify_grounded_numbers("2025년 3월 11일부터 3월 17일까지 집계입니다.", outputs) == []
    assert verify_grounded_numbers("기준일은 2025-03-11입니다.", outputs) == []
    assert verify_grounded_numbers("기준일은 2025.03.11입니다.", outputs) == []
    assert verify_grounded_numbers("3월 19일 기준입니다.", outputs) == ["19"]


def test_verify_list_lengths_and_envelope_unwrapping():
    outputs = [
        {
            "tool": "get_inventory_cover",
            "output": {
                "items": [
                    {"name": "소금빵"},
                    {"name": "버터 크루아상"},
                    {"name": "모닝빵"},
                ]
            },
        }
    ]
    # List length 3 is grounded.
    assert verify_grounded_numbers("위험 품목은 3개입니다.", outputs) == []
    # Top-level tool envelope length (1) must NOT silently ground "1".
    assert verify_grounded_numbers("위험 품목은 1개입니다.", outputs) == ["1"]

    # Plain non-envelope list passed directly still grounds its length.
    assert verify_grounded_numbers("총 3개 품목입니다.", ["소금빵", "모닝빵", "브라우니"]) == []


def test_verify_rounding_and_absolute_value_matching():
    outputs = [
        {
            "tool": "get_sales_comparison",
            "output": {
                "change_pct": 12.34,
                "hours_of_cover": 1.96,
                "quantity_delta": -10,
            },
        }
    ]
    # 12.34 -> 12.3 (1 decimal), 1.96 -> 2 (integer), -10 -> 10 (absolute value).
    assert verify_grounded_numbers("증감률 12.3%, 잔여 2시간, 10개 줄였습니다.", outputs) == []
    # Wrong rounding fails.
    assert verify_grounded_numbers("증감률 12.4%, 잔여 3시간입니다.", outputs) == ["12.4%", "3"]


def test_verify_rejects_model_computed_sum():
    outputs = [
        {
            "tool": "get_product_ranking",
            "output": {
                "items": [
                    {"name": "소금빵", "sold_qty": 120},
                    {"name": "버터 크루아상", "sold_qty": 80},
                ]
            },
        }
    ]
    # 120 + 80 = 200 is not in the output, so it must fail.
    assert verify_grounded_numbers(
        "소금빵 120개, 버터 크루아상 80개로 합계 200개입니다.", outputs
    ) == ["200"]


def test_verify_deduplicates_ungrounded_tokens_in_order():
    outputs = [{"tool": "get_sales_comparison", "output": {"sales_amount": 50000}}]
    summary = "매출은 50,000원이며 예상 777건, 목표 999원, 재확인 777건, 999원입니다."
    assert verify_grounded_numbers(summary, outputs) == ["777", "999"]


def test_verify_nested_structure_and_ignores_dict_keys():
    nested = {
        "2029": {
            "level1": [
                {"level2": {"deep_value": 456, "label": "1주 전 화요일"}},
                {"level2": {"deep_value": 789}},
            ]
        }
    }
    assert verify_grounded_numbers("1주 전 기준 2개 항목: 456, 789", nested) == []
    # Dict key "2029" is not grounded evidence.
    assert verify_grounded_numbers("2029년 기준 456입니다.", nested) == ["2029"]


def test_verify_bool_is_not_grounded_evidence():
    outputs = [
        {
            "tool": "get_active_draft",
            "output": {"editable": True, "is_orderable": False, "name": "소금빵"},
        }
    ]
    # True must not ground 1, and False must not ground 0.
    assert verify_grounded_numbers("1개 품목 중 0개 제외입니다.", outputs) == ["1", "0"]


def test_verify_known_limitation_pure_korean_number_words_not_detected():
    """Documented limitation: pure Korean number words without Arabic digits pass."""

    outputs = [{"tool": "get_sales_comparison", "output": {"sales_amount": 50000}}]
    assert verify_grounded_numbers("세 개 품목이 두 배 늘었습니다.", outputs) == []
