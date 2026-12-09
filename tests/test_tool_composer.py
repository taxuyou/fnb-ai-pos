"""Unit tests for the deterministic tool-result composer and trace summarizer."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

import pytest

from app.agents import tool_schemas as s
from app.orchestration.tool_composer import compose_reply, summarize_result
from app.orchestration.tool_types import (
    BLOCK,
    MAX_STEPS,
    MAX_TOOL_CALLS,
    PASS,
    STOP_COMPLETED,
    STOP_INVALID_ARGUMENTS,
    STOP_LLM_ERROR,
    STOP_MAX_STEPS,
    STOP_MAX_TOOL_CALLS,
    ComposedReply,
    ToolCallRecord,
    TurnState,
)

FORBIDDEN_COMPLETION_PHRASES = (
    "적용했습니다",
    "반영했습니다",
    "발주했습니다",
    "확정했습니다",
    "만들었습니다",
)

_NUM_RE = re.compile(r"\d+(?:,\d+)*(?:\.\d+)?")

SAMPLE_PRODUCTS: list[dict[str, Any]] = [
    {"product_id": "P001", "name": "모닝빵", "category": "베이커리", "is_orderable": True},
    {"product_id": "P002", "name": "브라우니", "category": "베이커리", "is_orderable": True},
    {"product_id": "P003", "name": "마들렌", "category": "베이커리", "is_orderable": True},
    {"product_id": "P005", "name": "소금빵", "category": "베이커리", "is_orderable": True},
    {"product_id": "P006", "name": "버터 크루아상", "category": "베이커리", "is_orderable": True},
    {"product_id": "P010", "name": "드립 커피", "category": "음료", "is_orderable": False},
    {"product_id": "P013", "name": "종이 냅킨 200매", "category": "소모품", "is_orderable": True},
]


def _state(**overrides: Any) -> TurnState:
    base: dict[str, Any] = {
        "message": "테스트 질의",
        "store_id": "S001",
        "role": "store_owner",
        "today": date(2025, 3, 12),
        "latest_biz_date": date(2025, 3, 11),
        "products": list(SAMPLE_PRODUCTS),
    }
    base.update(overrides)
    return TurnState(**base)


def _pass(name: str, model: s.ToolModel, *, step: int = 1, order: int = 1) -> ToolCallRecord:
    return ToolCallRecord(
        step=step,
        order=order,
        name=name,
        arguments={},
        status=PASS,
        output=model.model_dump(mode="json"),
    )


def _block(
    name: str,
    reason: str,
    *,
    step: int = 1,
    order: int = 1,
    detail: str | None = None,
) -> ToolCallRecord:
    return ToolCallRecord(
        step=step,
        order=order,
        name=name,
        arguments={},
        status=BLOCK,
        reason=reason,
        detail=detail,
    )


def _assert_clean_answer(answer: str) -> None:
    for phrase in FORBIDDEN_COMPLETION_PHRASES:
        assert phrase not in answer, f"forbidden completion phrase {phrase!r} in:\n{answer}"
    assert "**" not in answer
    assert "|" not in answer


def _compose(
    records: list[ToolCallRecord],
    *,
    stop_reason: str = STOP_COMPLETED,
    notices: list[dict[str, Any]] | None = None,
    state: TurnState | None = None,
) -> ComposedReply:
    reply = compose_reply(state or _state(), records, stop_reason, notices or [])
    _assert_clean_answer(reply.answer)
    return reply


def _collect_allowed_numbers(value: Any, allowed: set[float]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        allowed.add(float(value))
        allowed.add(abs(float(value)))
    elif isinstance(value, str):
        for token in _NUM_RE.findall(value):
            allowed.add(float(token.replace(",", "")))
    elif isinstance(value, list):
        allowed.add(float(len(value)))
        for item in value:
            _collect_allowed_numbers(item, allowed)
    elif isinstance(value, dict):
        for v in value.values():
            _collect_allowed_numbers(v, allowed)


def _assert_numbers_grounded(answer: str, tool_outputs: list[dict[str, Any]]) -> None:
    allowed: set[float] = {float(MAX_STEPS), float(MAX_TOOL_CALLS)}
    _collect_allowed_numbers(tool_outputs, allowed)
    ungrounded = [
        token for token in _NUM_RE.findall(answer) if float(token.replace(",", "")) not in allowed
    ]
    assert not ungrounded, f"ungrounded numeric tokens {ungrounded} in:\n{answer}"


# ── schema fixture builders ──────────────────────────────────────────────


def _period(start: date, end: date, label: str | None = None) -> s.PeriodInfo:
    days = (end - start).days + 1
    return s.PeriodInfo(
        start=start,
        end=end,
        days=days,
        label=label
        or (start.isoformat() if days == 1 else f"{start.isoformat()} ~ {end.isoformat()}"),
    )


def _patch_ok() -> s.ProposeDraftPatchOutput:
    return s.ProposeDraftPatchOutput(
        status="ok",
        draft_id="draft-001",
        expected_version=2,
        current_version=2,
        order_status="DRAFT",
        baseline_source="recommendation",
        changes=[
            s.PatchChange(
                product_id="P002",
                name="브라우니",
                before=61,
                after=51,
                delta=-10,
                baseline_quantity=61,
                unit_price=2000,
                amount_delta=-20000,
                risk_before=None,
                risk_after=None,
            ),
            s.PatchChange(
                product_id="P005",
                name="소금빵",
                before=40,
                after=10,
                delta=-30,
                baseline_quantity=40,
                unit_price=2800,
                amount_delta=-84000,
                risk_before=None,
                risk_after="SHORTAGE",
            ),
        ],
        unchanged_count=3,
        before_total_quantity=383,
        after_total_quantity=300,
        quantity_delta=-83,
        before_total_amount=998200,
        after_total_amount=800000,
        amount_delta=-198200,
        risk_before=s.PatchRisk(level="LOW", summary="위험 항목이 없습니다.", items=[]),
        risk_after=s.PatchRisk(
            level="HIGH",
            summary="위험 1건이 감지되었습니다.",
            items=[
                s.PatchRiskItem(
                    product_id="P005",
                    name="소금빵",
                    quantity=10,
                    expected_quantity=40,
                    risk_type="SHORTAGE",
                    message="예상 수요의 80% 미만이라 품절 위험이 있습니다.",
                )
            ],
        ),
        notes=["수량은 0개 미만으로 내릴 수 없어 0개로 맞췄습니다."],
        action={
            "type": "apply_draft_patch",
            "label": "이 변경 적용",
            "draft_order_id": "draft-001",
            "expected_version": 2,
            "quantities": {"P002": 51, "P005": 10},
        },
    )


def _proposal_ok(
    *,
    promotion: str | None = "봄맞이 할인",
    stockout_products: list[str] | None = None,
    excluded: list[s.ExcludedItem] | None = None,
    not_in_base: list[str] | None = None,
    reference_date: date = date(2025, 3, 5),
) -> s.ProposeOrderDraftOutput:
    return s.ProposeOrderDraftOutput(
        status="ok",
        basis_label="1주 전 같은 요일",
        reference_date=reference_date,
        target_date=date(2025, 3, 12),
        promotion=promotion,
        stockout_products=stockout_products or [],
        flags=[],
        notes=["소모품은 별도 확인이 필요합니다."],
        items=[
            s.ProposalItem(
                product_id="P002", name="브라우니", quantity=61, unit_price=2000, amount=122000
            ),
            s.ProposalItem(
                product_id="P003", name="마들렌", quantity=36, unit_price=2300, amount=82800
            ),
        ],
        total_quantity=97,
        total_amount=204800,
        base_total_quantity=137,
        base_total_amount=316800,
        excluded=excluded or [],
        not_in_base=not_in_base or [],
        reason="소진 위험 품목 중심으로 골랐습니다.",
        action={
            "type": "create_draft",
            "label": "이 안으로 초안 만들기",
            "option_id": "option_last_week",
            "quantities": {"P002": 61, "P003": 36},
        },
    )


def _inventory_risk() -> s.InventoryCoverOutput:
    return s.InventoryCoverOutput(
        status="risk",
        as_of=date(2025, 3, 11),
        lead_time_hours=2.0,
        items=[
            s.CoverRow(
                product_id="P003",
                name="마들렌",
                category="베이커리",
                is_orderable=True,
                on_hand_qty=3,
                daily_avg_sold=36.0,
                hourly_pace=2.6,
                hours_of_cover=0.6,
                risk="HIGH",
                recommended_qty=8,
            ),
            s.CoverRow(
                product_id="P005",
                name="소금빵",
                category="베이커리",
                is_orderable=True,
                on_hand_qty=7,
                daily_avg_sold=42.0,
                hourly_pace=3.0,
                hours_of_cover=1.5,
                risk="MEDIUM",
                recommended_qty=5,
            ),
            s.CoverRow(
                product_id="P001",
                name="모닝빵",
                category="베이커리",
                is_orderable=True,
                on_hand_qty=40,
                daily_avg_sold=64.0,
                hourly_pace=4.6,
                hours_of_cover=8.7,
                risk="NONE",
                recommended_qty=0,
            ),
        ],
        risk_count=2,
        unmatched=["카스테라"],
        excluded_categories=["소모품"],
    )


def _order_options_ok(ref_date: date = date(2025, 3, 5)) -> s.OrderOptionsOutput:
    return s.OrderOptionsOutput(
        status="ok",
        target_date=date(2025, 3, 12),
        target_weekday="수요일",
        deadline="15:00",
        four_week_avg_quantity=370.5,
        options=[
            s.OrderOptionOut(
                option_id="option_last_week",
                label="1주 전 같은 요일",
                reference_date=ref_date,
                total_quantity=416,
                total_amount=1025000,
                deviation_from_avg_pct=12.3,
                flags=["PROMO_PERIOD", "STOCKOUT_ON_REFERENCE"],
                notes=[],
                promotion="봄맞이 할인",
                stockout_products=["소금빵"],
                items=[
                    s.OptionItemOut(
                        product_id="P002", name="브라우니", quantity=61, unit_price=2000
                    )
                ],
            )
        ],
    )


# ── priority & proposal tests ────────────────────────────────────────────


def test_propose_draft_patch_ok_lines_action_and_grounding() -> None:
    patch_rec = _pass("propose_draft_patch", _patch_ok(), step=2, order=2)
    draft_rec = _pass(
        "get_active_draft",
        s.ActiveDraftOutput(
            status="ok",
            draft_id="draft-001",
            order_status="DRAFT",
            editable=True,
            version=2,
            total_quantity=383,
            total_amount=998200,
            items=[],
            risk=s.DraftRisk(level="LOW", summary="위험 없음", risky_count=0),
        ),
        step=1,
        order=1,
    )
    reply = _compose([draft_rec, patch_rec])

    assert reply.intent == "ORDER"
    assert reply.sub_intent == "ORDER_DRAFT_PATCH"
    assert "아직 적용하지 않았습니다" in reply.answer
    assert "- 브라우니 61개 → 51개 (-10)" in reply.answer
    assert "- 소금빵 40개 → 10개 (-30)" in reply.answer
    assert "합계 383개 → 300개 (-83), 998,200원 → 800,000원 (-198,200원)" in reply.answer
    assert "LOW → HIGH" in reply.answer
    assert "위험 1건이 감지되었습니다." in reply.answer
    assert "예상 수요의 80% 미만이라 품절 위험이 있습니다." in reply.answer
    assert "0개로 맞췄습니다" in reply.answer
    assert "'이 변경 적용'" in reply.answer
    # get_active_draft from the same turn is not rendered separately.
    assert "발주 초안(버전 2" not in reply.answer
    assert len(reply.actions) == 1
    assert reply.actions[0] is patch_rec.output["action"]
    assert [t["tool"] for t in reply.data["tools"]] == ["get_active_draft", "propose_draft_patch"]
    _assert_numbers_grounded(reply.answer, reply.data["tools"])


@pytest.mark.parametrize(
    ("status", "message"),
    [
        ("no_change", "요청한 수량이 현재 초안과 같아 바꿀 항목이 없습니다."),
        ("draft_not_found", "요청한 발주 초안을 찾지 못했습니다."),
        ("not_editable", "확정된 주문이라 초안을 수정할 수 없습니다."),
        ("version_conflict", "다른 곳에서 초안이 변경되어 최신 버전을 먼저 확인해 주세요."),
    ],
)
def test_propose_draft_patch_non_ok_statuses_have_no_action(status: str, message: str) -> None:
    out = s.ProposeDraftPatchOutput(
        status=status,  # type: ignore[arg-type]
        message=message,
        draft_id="draft-001",
        expected_version=2,
        notes=["추가 안내 문구입니다."],
    )
    reply = _compose([_pass("propose_draft_patch", out)])
    assert reply.intent == "ORDER"
    assert reply.sub_intent == "ORDER_DRAFT_PATCH"
    assert message in reply.answer
    assert "추가 안내 문구입니다." in reply.answer
    assert reply.actions == []


def test_priority_patch_beats_order_draft_and_uses_last_patch() -> None:
    first_patch = s.ProposeDraftPatchOutput(
        status="no_change",
        message="첫 번째 패치 메시지",
        draft_id="draft-001",
        expected_version=1,
    )
    second_patch = _patch_ok()
    reply = _compose(
        [
            _pass("propose_order_draft", _proposal_ok(), order=1),
            _pass("propose_draft_patch", first_patch, order=2),
            _pass("propose_draft_patch", second_patch, order=3),
        ]
    )
    assert reply.intent == "ORDER"
    assert reply.sub_intent == "ORDER_DRAFT_PATCH"
    assert "첫 번째 패치 메시지" not in reply.answer
    assert "- 브라우니 61개 → 51개 (-10)" in reply.answer
    assert len(reply.actions) == 1

    # Multiple order draft proposals also use the last one.
    order_reply = _compose(
        [
            _pass(
                "propose_order_draft",
                s.ProposeOrderDraftOutput(status="empty", empty_reason="첫 안 비어 있음"),
                order=1,
            ),
            _pass("propose_order_draft", _proposal_ok(), order=2),
        ]
    )
    assert order_reply.intent == "ORDER"
    assert order_reply.sub_intent == "ORDER_PROPOSAL"
    assert "첫 안 비어 있음" not in order_reply.answer
    assert "- 브라우니 61개" in order_reply.answer
    assert len(order_reply.actions) == 1


def test_propose_order_draft_ok_with_evidence_promo_deviation_exclusions() -> None:
    inv_rec = _pass("get_inventory_cover", _inventory_risk(), order=1)
    rank_rec = _pass(
        "get_product_ranking",
        s.ProductRankingOutput(
            status="ok",
            period=_period(date(2025, 3, 11), date(2025, 3, 11)),
            order="top",
            items=[
                s.RankRow(
                    product_id="P002",
                    name="브라우니",
                    category="베이커리",
                    is_orderable=True,
                    rank=1,
                    sold_qty=61,
                    sales_amount=122000,
                )
            ],
        ),
        order=2,
    )
    opt_rec = _pass("get_order_options", _order_options_ok(date(2025, 3, 5)), order=3)
    prop_rec = _pass(
        "propose_order_draft",
        _proposal_ok(
            promotion="봄맞이 할인",
            stockout_products=["소금빵", "브라우니"],
            excluded=[s.ExcludedItem(product_id="P005", name="소금빵", quantity=40)],
            not_in_base=["P010", "P999"],
            reference_date=date(2025, 3, 5),
        ),
        order=4,
    )

    reply = _compose([inv_rec, rank_rec, opt_rec, prop_rec])

    assert reply.intent == "ORDER"
    assert reply.sub_intent == "ORDER_PROPOSAL"
    assert "리드타임 2시간 기준" in reply.answer
    assert "마들렌(현재고 3개, 약 0.6시간분)" in reply.answer
    assert "판매 순위(2025-03-11 상위): 브라우니 61개." in reply.answer
    assert "아직 초안을 만들지 않았습니다" in reply.answer
    assert "선정 사유: 소진 위험 품목 중심으로 골랐습니다." in reply.answer
    assert "- 브라우니 61개" in reply.answer
    assert "합계 97개, 204,800원" in reply.answer
    assert "제외: 소금빵(기준안 40개)" in reply.answer
    assert "드립 커피, P999" in reply.answer
    assert "'봄맞이 할인' 프로모션이 있어" in reply.answer
    assert "기준일 판매량은 최근 4주 같은 요일 평균 대비 +12.3%였습니다." in reply.answer
    # Only a stockout of a proposed product is mentioned; 소금빵 was left out of the plan.
    assert "품절이 있던 품목(브라우니)은 실제 수요가 판매량보다 컸을 수 있습니다" in reply.answer
    assert "'이 안으로 초안 만들기'" in reply.answer
    # get_order_options is not rendered as a separate standalone section.
    assert "납품 발주 추천안입니다" not in reply.answer
    assert len(reply.actions) == 1
    assert reply.actions[0] is prop_rec.output["action"]
    _assert_numbers_grounded(reply.answer, reply.data["tools"])


def test_propose_order_draft_no_promotion_and_empty_and_no_data() -> None:
    no_promo = _compose([_pass("propose_order_draft", _proposal_ok(promotion=None))])
    assert "기준일에는 프로모션이 없었습니다." in no_promo.answer
    assert "최근 4주 같은 요일 평균 대비" not in no_promo.answer
    assert len(no_promo.actions) == 1

    inv_no_risk = _pass(
        "get_inventory_cover",
        s.InventoryCoverOutput(status="no_risk", as_of=date(2025, 3, 11), lead_time_hours=2.0),
        order=1,
    )
    empty_prop = _pass(
        "propose_order_draft",
        s.ProposeOrderDraftOutput(status="empty", empty_reason="겹치는 품목이 없습니다."),
        order=2,
    )
    empty_reply = _compose([inv_no_risk, empty_prop])
    assert empty_reply.intent == "ORDER"
    assert empty_reply.sub_intent == "ORDER_PROPOSAL"
    assert "소진 위험 품목이 없습니다" in empty_reply.answer
    assert "겹치는 품목이 없습니다." in empty_reply.answer
    assert "발주안을 만들지 않았습니다" in empty_reply.answer
    assert empty_reply.actions == []

    inv_no_data = _pass(
        "get_inventory_cover",
        s.InventoryCoverOutput(status="no_data", lead_time_hours=2.0),
        order=1,
    )
    no_data_prop = _pass(
        "propose_order_draft",
        s.ProposeOrderDraftOutput(status="no_data"),
        order=2,
    )
    no_data_reply = _compose([inv_no_data, no_data_prop])
    assert "평가하지 못했습니다" in no_data_reply.answer
    assert "판매 데이터가 없어" in no_data_reply.answer
    assert no_data_reply.actions == []


# ── individual read tools (all remaining 12 tools incl. resolve_products) ─


def test_get_active_draft_ok_locked_and_not_found() -> None:
    ok_out = s.ActiveDraftOutput(
        status="ok",
        draft_id="draft-001",
        order_status="CONFIRMED",
        editable=False,
        version=3,
        total_quantity=120,
        total_amount=310000,
        items=[
            s.DraftItemOut(
                product_id="P005",
                name="소금빵",
                quantity=0,
                baseline_quantity=40,
                unit_price=2800,
                ratio_pct=0.0,
                risk_type="SHORTAGE",
                risk_message="예상 수요의 80% 미만이라 품절 위험이 있습니다.",
            )
        ],
        risk=s.DraftRisk(level="HIGH", summary="위험 1건이 감지되었습니다.", risky_count=1),
    )
    reply = _compose([_pass("get_active_draft", ok_out)])
    assert reply.intent == "ORDER"
    assert reply.sub_intent == "ORDER_DRAFT_RISK"
    assert "버전 3" in reply.answer
    assert "CONFIRMED" in reply.answer
    assert "120개" in reply.answer
    assert "310,000원" in reply.answer
    assert "수정할 수 없습니다" in reply.answer
    assert (
        "- 소금빵 0개(기준 40개의 0.0%): 예상 수요의 80% 미만이라 품절 위험이 있습니다."
        in reply.answer
    )

    clean_out = s.ActiveDraftOutput(
        status="ok",
        draft_id="draft-002",
        order_status="DRAFT",
        editable=True,
        version=1,
        total_quantity=40,
        total_amount=112000,
        items=[],
        risk=s.DraftRisk(level="LOW", summary="위험 없음", risky_count=0),
    )
    clean_reply = _compose([_pass("get_active_draft", clean_out)])
    assert "위험 품목이 없습니다." in clean_reply.answer
    assert "수정할 수 없습니다" not in clean_reply.answer

    nf_reply = _compose(
        [_pass("get_active_draft", s.ActiveDraftOutput(status="not_found", draft_id="draft-999"))]
    )
    assert nf_reply.intent == "ORDER"
    assert nf_reply.sub_intent == "ORDER_DRAFT_RISK"
    assert "찾지 못했습니다" in nf_reply.answer


def test_get_order_options_ok_and_no_data() -> None:
    ok_reply = _compose([_pass("get_order_options", _order_options_ok())])
    assert ok_reply.intent == "ORDER"
    assert ok_reply.sub_intent == "ORDER_OPTIONS"
    assert "2025-03-12(수요일)" in ok_reply.answer
    assert "마감 15:00" in ok_reply.answer
    assert (
        "1주 전 같은 요일(2025-03-05): 416개, 1,025,000원, 4주 평균 대비 +12.3%" in ok_reply.answer
    )
    assert "프로모션: 봄맞이 할인" in ok_reply.answer
    assert "품절 품목: 소금빵" in ok_reply.answer

    nd_out = s.OrderOptionsOutput(
        status="no_data",
        target_date=date(2025, 3, 12),
        target_weekday="수요일",
        deadline="15:00",
        four_week_avg_quantity=0.0,
        options=[],
    )
    nd_reply = _compose([_pass("get_order_options", nd_out)])
    assert nd_reply.intent == "ORDER"
    assert nd_reply.sub_intent == "ORDER_OPTIONS"
    assert "판매 데이터가 없습니다" in nd_reply.answer


def test_compare_holiday_sales_statuses() -> None:
    ok_out = s.HolidayComparisonOutput(
        status="ok",
        period_name="추석",
        holiday_name="추석 연휴",
        holiday=_period(date(2024, 9, 10), date(2024, 9, 16)),
        baseline=_period(date(2024, 9, 3), date(2024, 9, 9)),
        holiday_daily_avg_qty=520.5,
        baseline_daily_avg_qty=350.0,
        change_pct=48.7,
    )
    ok_reply = _compose([_pass("compare_holiday_sales", ok_out)])
    assert ok_reply.intent == "order_compare_special"
    assert ok_reply.sub_intent is None
    assert "추석 연휴" in ok_reply.answer
    assert "520.5개" in ok_reply.answer
    assert "350개" in ok_reply.answer
    assert "+48.7%" in ok_reply.answer

    nf_reply = _compose(
        [
            _pass(
                "compare_holiday_sales",
                s.HolidayComparisonOutput(status="not_found", period_name="연말"),
            )
        ]
    )
    assert nf_reply.intent == "order_compare_special"
    assert "찾지 못했습니다" in nf_reply.answer

    nd_reply = _compose(
        [
            _pass(
                "compare_holiday_sales",
                s.HolidayComparisonOutput(
                    status="no_data", period_name="설", holiday_name="설 연휴"
                ),
            )
        ]
    )
    assert "판매 데이터가 없습니다" in nd_reply.answer


def test_get_inventory_cover_risk_no_risk_and_no_data() -> None:
    risk_reply = _compose([_pass("get_inventory_cover", _inventory_risk())])
    assert risk_reply.intent == "PRODUCTION"
    assert risk_reply.sub_intent is None
    assert "리드타임 2시간 기준" in risk_reply.answer
    assert "마들렌: 현재고 3개, 약 0.6시간분(HIGH), 8개 추가 생산 권장" in risk_reply.answer
    assert "평가 제외 분류: 소모품" in risk_reply.answer
    assert "재고 목록에서 찾지 못한 품목: 카스테라" in risk_reply.answer

    no_risk_reply = _compose(
        [
            _pass(
                "get_inventory_cover",
                s.InventoryCoverOutput(
                    status="no_risk",
                    as_of=date(2025, 3, 11),
                    lead_time_hours=2.0,
                    items=[],
                    risk_count=0,
                ),
            )
        ]
    )
    assert "소진 위험 품목이 없습니다" in no_risk_reply.answer

    no_data_reply = _compose(
        [
            _pass(
                "get_inventory_cover",
                s.InventoryCoverOutput(status="no_data", lead_time_hours=2.0),
            )
        ]
    )
    assert "평가하지 못했습니다" in no_data_reply.answer
    assert "위험 품목이 없습니다" not in no_data_reply.answer


@pytest.mark.parametrize("metric", ["sales_amount", "order_count", "avg_ticket"])
def test_get_sales_comparison_metrics_partial_days_and_grounding(metric: str) -> None:
    out = s.SalesComparisonOutput(
        status="ok",
        metric=metric,  # type: ignore[arg-type]
        channel="delivery",
        channel_label="배달",
        period=_period(date(2025, 3, 5), date(2025, 3, 11)),
        previous_period=_period(date(2025, 2, 26), date(2025, 3, 4)),
        current=s.MetricTotals(sales_amount=1450000, order_count=100, avg_ticket=14500.0),
        previous=s.MetricTotals(sales_amount=1200000, order_count=80, avg_ticket=15000.0),
        change_pct=20.8
        if metric == "sales_amount"
        else (25.0 if metric == "order_count" else -3.3),
        data_days=5,
        expected_days=7,
    )
    reply = _compose([_pass("get_sales_comparison", out)])
    assert reply.intent == "SALES_COMPARISON"
    assert "배달" in reply.answer
    assert "7일 중 5일치" in reply.answer
    first_line = reply.answer.splitlines()[0]
    if metric == "sales_amount":
        assert "매출은 1,450,000원" in first_line
    elif metric == "order_count":
        assert "주문 건수는 100건" in first_line
    else:
        assert "객단가는 14,500원" in first_line
    _assert_numbers_grounded(reply.answer, reply.data["tools"])


def test_get_sales_comparison_no_data() -> None:
    out = s.SalesComparisonOutput(status="no_data", metric="sales_amount", channel_label="포장")
    reply = _compose([_pass("get_sales_comparison", out)])
    assert reply.intent == "SALES_COMPARISON"
    assert "포장" in reply.answer
    assert "데이터가 없습니다" in reply.answer


def test_get_channel_breakdown_ok_and_no_data() -> None:
    ok_out = s.ChannelBreakdownOutput(
        status="ok",
        period=_period(date(2025, 3, 5), date(2025, 3, 11)),
        previous_period=_period(date(2025, 2, 26), date(2025, 3, 4)),
        channels=[
            s.ChannelRow(
                channel="in_store",
                label="매장",
                order_count=200,
                sales_amount=2400000,
                order_share_pct=55.6,
                sales_share_pct=60.0,
                order_change_pct=5.2,
                sales_change_pct=6.1,
            ),
            s.ChannelRow(
                channel="delivery",
                label="배달",
                order_count=160,
                sales_amount=1600000,
                order_share_pct=44.4,
                sales_share_pct=40.0,
                order_change_pct=-2.0,
                sales_change_pct=-1.5,
            ),
        ],
        total_order_count=360,
        total_sales_amount=4000000,
    )
    ok_reply = _compose([_pass("get_channel_breakdown", ok_out)])
    assert ok_reply.intent == "CHANNEL_ANALYSIS"
    assert (
        "- 매장: 주문 200건(비중 55.6%, +5.2%), 매출 2,400,000원(비중 60.0%, +6.1%)"
        in ok_reply.answer
    )
    assert "합계: 주문 360건, 매출 4,000,000원" in ok_reply.answer

    nd_reply = _compose(
        [_pass("get_channel_breakdown", s.ChannelBreakdownOutput(status="no_data"))]
    )
    assert nd_reply.intent == "CHANNEL_ANALYSIS"
    assert "데이터가 없습니다" in nd_reply.answer


@pytest.mark.parametrize(
    ("direction", "expected_word"),
    [("up", "상승"), ("down", "하락"), ("flat", "보합"), ("insufficient", "데이터가 부족")],
)
def test_get_sales_trend_directions_and_no_data(direction: str, expected_word: str) -> None:
    out = s.SalesTrendOutput(
        status="ok",
        period=_period(date(2025, 3, 5), date(2025, 3, 11)),
        data_days=1 if direction == "insufficient" else 7,
        expected_days=7,
        first_half_days=0 if direction == "insufficient" else 3,
        second_half_days=0 if direction == "insufficient" else 4,
        first_half_avg=None if direction == "insufficient" else 500000.0,
        second_half_avg=None if direction == "insufficient" else 560000.0,
        change_pct=None if direction == "insufficient" else 12.0,
        direction=direction,  # type: ignore[arg-type]
    )
    reply = _compose([_pass("get_sales_trend", out)])
    assert reply.intent == "TREND"
    assert expected_word in reply.answer

    nd_reply = _compose([_pass("get_sales_trend", s.SalesTrendOutput(status="no_data"))])
    assert nd_reply.intent == "TREND"
    assert "데이터가 없습니다" in nd_reply.answer


def test_get_product_ranking_statuses_and_grounding() -> None:
    ok_out = s.ProductRankingOutput(
        status="ok",
        period=_period(date(2025, 3, 11), date(2025, 3, 11)),
        order="bottom",
        category="베이커리",
        items=[
            s.RankRow(
                product_id="P007",
                name="블루베리 머핀",
                category="베이커리",
                is_orderable=True,
                rank=1,
                sold_qty=12,
                sales_amount=36000,
            ),
            s.RankRow(
                product_id="P006",
                name="버터 크루아상",
                category="베이커리",
                is_orderable=True,
                rank=2,
                sold_qty=18,
                sales_amount=57600,
            ),
        ],
    )
    ok_reply = _compose([_pass("get_product_ranking", ok_out)])
    assert ok_reply.intent == "RANKING"
    assert "2025-03-11 베이커리 판매 하위 2개 품목입니다(적게 팔린 순)." in ok_reply.answer
    assert "- 블루베리 머핀: 12개, 36,000원" in ok_reply.answer
    assert "1위" not in ok_reply.answer
    _assert_numbers_grounded(ok_reply.answer, ok_reply.data["tools"])

    unk_out = s.ProductRankingOutput(
        status="unknown_category",
        order="top",
        category="디저트",
        available_categories=["베이커리", "음료", "푸드", "소모품"],
    )
    unk_reply = _compose([_pass("get_product_ranking", unk_out)])
    assert unk_reply.intent == "RANKING"
    assert "'디저트'" in unk_reply.answer
    assert "베이커리, 음료, 푸드, 소모품" in unk_reply.answer

    nd_reply = _compose(
        [_pass("get_product_ranking", s.ProductRankingOutput(status="no_data", order="top"))]
    )
    assert "데이터가 없습니다" in nd_reply.answer


def test_get_waste_summary_ok_no_data_and_grounding() -> None:
    ok_out = s.WasteSummaryOutput(
        status="ok",
        period=_period(date(2025, 3, 5), date(2025, 3, 11)),
        previous_period=_period(date(2025, 2, 26), date(2025, 3, 4)),
        waste_qty=24,
        previous_waste_qty=20,
        change_pct=20.0,
        sold_qty=476,
        waste_rate_pct=4.8,
        previous_waste_rate_pct=4.1,
        items=[
            s.WasteRow(
                product_id="P006",
                name="버터 크루아상",
                category="베이커리",
                waste_qty=10,
                sold_qty=90,
                waste_rate_pct=10.0,
            )
        ],
    )
    ok_reply = _compose([_pass("get_waste_summary", ok_out)])
    assert ok_reply.intent == "WASTE_SUMMARY"
    assert "폐기 수량은 24개" in ok_reply.answer
    assert "+20.0%" in ok_reply.answer
    assert "4.8%" in ok_reply.answer
    assert "- 버터 크루아상: 폐기 10개(판매 90개, 폐기율 10.0%)" in ok_reply.answer
    _assert_numbers_grounded(ok_reply.answer, ok_reply.data["tools"])

    nd_reply = _compose([_pass("get_waste_summary", s.WasteSummaryOutput(status="no_data"))])
    assert nd_reply.intent == "WASTE_SUMMARY"
    assert "폐기 데이터가 없습니다" in nd_reply.answer


def test_hq_tools_summary_and_store_ranking() -> None:
    summary_out = s.HqSummaryOutput(
        store_count=5,
        sales_amount=8500000,
        customer_order_count=620,
        orders_in_progress=2,
        orders_confirmed=3,
        open_alerts=4,
        stores_with_alerts=2,
        top_store="샘플 1호점 · 도심",
    )
    summary_reply = _compose([_pass("get_hq_summary", summary_out)])
    assert summary_reply.intent == "HQ_OVERVIEW"
    assert "전체 5개 점포" in summary_reply.answer
    assert "8,500,000원" in summary_reply.answer
    assert "진행 2건, 확정 3건" in summary_reply.answer
    assert "열린 알림: 4건" in summary_reply.answer
    assert "매출 1위 점포: 샘플 1호점 · 도심" in summary_reply.answer

    empty_summary = _compose(
        [
            _pass(
                "get_hq_summary",
                s.HqSummaryOutput(
                    store_count=0,
                    sales_amount=0,
                    customer_order_count=0,
                    orders_in_progress=0,
                    orders_confirmed=0,
                    open_alerts=0,
                    stores_with_alerts=0,
                    top_store=None,
                ),
            )
        ]
    )
    assert "조회된 점포가 없습니다" in empty_summary.answer

    ranking_out = s.HqStoreRankingOutput(
        metric="sales_amount",
        order="top",
        rows=[
            s.HqStoreRow(
                rank=1,
                store_id="S001",
                store_name="샘플 1호점 · 도심",
                region="가상시 중앙구",
                biz_date=date(2025, 3, 11),
                sales_amount=2100000,
                order_count=150,
                sales_change_vs_last_week_pct=8.4,
                orders_in_progress=1,
                orders_confirmed=1,
                open_alerts=2,
            ),
            s.HqStoreRow(
                rank=2,
                store_id="S002",
                store_name="샘플 2호점 · 강변",
                region="가상시 강변구",
                biz_date=date(2025, 3, 11),
                sales_amount=1750000,
                order_count=125,
                sales_change_vs_last_week_pct=-3.1,
                orders_in_progress=0,
                orders_confirmed=1,
                open_alerts=0,
            ),
        ],
    )
    ranking_reply = _compose([_pass("get_hq_store_ranking", ranking_out)])
    assert ranking_reply.intent == "HQ_OVERVIEW"
    assert "매출 기준 상위 2개 점포 순위입니다." in ranking_reply.answer
    assert (
        "- 1위 샘플 1호점 · 도심: 매출 2,100,000원, 주문 150건, 전주 대비 +8.4%, 알림 2건"
        in ranking_reply.answer
    )

    empty_ranking = _compose(
        [
            _pass(
                "get_hq_store_ranking",
                s.HqStoreRankingOutput(metric="open_alerts", order="top", rows=[]),
            )
        ]
    )
    assert "순위 데이터가 없습니다" in empty_ranking.answer


def test_multiple_read_tools_join_in_order_and_first_sets_intent() -> None:
    waste_rec = _pass("get_waste_summary", s.WasteSummaryOutput(status="no_data"), order=1)
    trend_rec = _pass("get_sales_trend", s.SalesTrendOutput(status="no_data"), order=2)
    unknown_rec = ToolCallRecord(
        step=1, order=3, name="nonexistent_tool", arguments={}, status=PASS, output={"x": 1}
    )
    reply = _compose([waste_rec, trend_rec, unknown_rec])
    assert reply.intent == "WASTE_SUMMARY"
    assert "\n\n" in reply.answer
    parts = reply.answer.split("\n\n")
    assert len(parts) == 2
    assert "폐기" in parts[0]
    assert "추이" in parts[1]


# ── ignored_params & no-PASS FAQ ─────────────────────────────────────────


def test_ignored_params_order_repaired_skip_and_dedup() -> None:
    notices = [
        {"name": "condition", "value": "날씨", "reason": "날씨 조건은 지원하지 않습니다"},
        {"name": "condition", "value": "날씨", "reason": "중복 공지"},
    ]
    resolve_out = s.ResolveProductsOutput(
        matched=[
            s.ResolvedProduct(
                query="브라우니",
                product_id="P002",
                name="브라우니",
                category="베이커리",
                is_orderable=True,
            )
        ],
        ambiguous=[
            s.AmbiguousProduct(
                query="빵",
                candidates=[
                    s.ProductRef(
                        product_id="P001", name="모닝빵", category="베이커리", is_orderable=True
                    ),
                    s.ProductRef(
                        product_id="P005", name="소금빵", category="베이커리", is_orderable=True
                    ),
                ],
            )
        ],
        unmatched=["카스테라", "카스테라"],
    )
    records = [
        _pass("resolve_products", resolve_out, step=1, order=1),
        _block("get_hq_summary", "tool_not_allowed", step=1, order=2),
        _block("get_sales_comparison", "invalid_arguments", step=1, order=3),
        _pass(
            "get_sales_comparison",
            s.SalesComparisonOutput(status="no_data", metric="sales_amount"),
            step=2,
            order=4,
        ),
        _block("get_waste_summary", "invalid_arguments", step=2, order=5),
        _block("mystery_tool", "unknown_tool", step=2, order=6),
        _block("get_sales_trend", "tool_error", step=2, order=7),
        _block("get_channel_breakdown", "max_tool_calls", step=2, order=8),
        _block("get_hq_summary", "tool_not_allowed", step=2, order=9),
        _block("get_order_options", "tool_not_allowed", step=2, order=10),
    ]
    reply = _compose(records, stop_reason=STOP_MAX_STEPS, notices=notices)

    keys = [(e["name"], e["value"]) for e in reply.ignored_params]
    assert keys == [
        ("condition", "날씨"),
        ("product_name", "빵"),
        ("product_name", "카스테라"),
        ("tool", "get_hq_summary"),
        ("tool", "get_waste_summary"),
        ("tool", "mystery_tool"),
        ("tool", "get_sales_trend"),
        ("tool", "get_channel_breakdown"),
        ("tool", "get_order_options"),
        ("tool_agent", STOP_MAX_STEPS),
    ]
    by_key = {(e["name"], e["value"]): e["reason"] for e in reply.ignored_params}
    assert by_key[("product_name", "빵")] == (
        "'빵'에 해당하는 상품이 여러 개(모닝빵, 소금빵)라 적용하지 않았습니다"
    )
    assert by_key[("product_name", "카스테라")] == (
        "'카스테라'는 등록된 상품이 아니라 적용하지 않았습니다"
    )
    assert "본사 전용 조회(get_hq_summary)" in by_key[("tool", "get_hq_summary")]
    assert "허용되지 않은 조회(get_order_options)" in by_key[("tool", "get_order_options")]
    assert str(MAX_STEPS) in by_key[("tool_agent", STOP_MAX_STEPS)]
    # Repaired invalid_arguments for get_sales_comparison must NOT appear.
    assert ("tool", "get_sales_comparison") not in by_key


@pytest.mark.parametrize(
    ("stop_reason", "expected_snippet"),
    [
        (STOP_MAX_STEPS, f"{MAX_STEPS}회"),
        (STOP_MAX_TOOL_CALLS, f"{MAX_TOOL_CALLS}회"),
        (STOP_INVALID_ARGUMENTS, "입력 조건 오류"),
        (STOP_LLM_ERROR, "계획 생성 중 오류"),
    ],
)
def test_ignored_params_all_four_stop_reasons(stop_reason: str, expected_snippet: str) -> None:
    reply = _compose([], stop_reason=stop_reason)
    assert reply.intent == "FAQ"
    assert len(reply.ignored_params) == 1
    entry = reply.ignored_params[0]
    assert entry["name"] == "tool_agent"
    assert entry["value"] == stop_reason
    assert expected_snippet in entry["reason"]


def test_no_pass_or_only_resolve_products_returns_faq() -> None:
    empty_reply = _compose([_block("get_hq_summary", "tool_not_allowed")])
    assert empty_reply.intent == "FAQ"
    assert empty_reply.sub_intent is None
    assert empty_reply.answer == "요청하신 내용을 확인할 조회를 실행하지 못했습니다."
    assert empty_reply.actions == []
    assert empty_reply.data == {"tools": []}

    only_resolve = _compose(
        [
            _pass(
                "resolve_products",
                s.ResolveProductsOutput(matched=[], ambiguous=[], unmatched=["카스테라"]),
            )
        ]
    )
    assert only_resolve.intent == "FAQ"
    assert only_resolve.answer == "요청하신 내용을 확인할 조회를 실행하지 못했습니다."
    assert only_resolve.ignored_params[0]["value"] == "카스테라"


# ── summarize_result ─────────────────────────────────────────────────────


def test_summarize_result_all_14_tools_and_edge_cases() -> None:
    cases: list[tuple[str, s.ToolModel, str]] = [
        (
            "resolve_products",
            s.ResolveProductsOutput(
                matched=[
                    s.ResolvedProduct(
                        query="브라우니",
                        product_id="P002",
                        name="브라우니",
                        category="베이커리",
                        is_orderable=True,
                    ),
                    s.ResolvedProduct(
                        query="소금빵",
                        product_id="P005",
                        name="소금빵",
                        category="베이커리",
                        is_orderable=True,
                    ),
                ],
                ambiguous=[],
                unmatched=[],
            ),
            "일치 2 · 모호 0 · 없음 0",
        ),
        (
            "get_sales_comparison",
            s.SalesComparisonOutput(
                status="ok",
                metric="sales_amount",
                period=_period(date(2025, 3, 11), date(2025, 3, 11)),
                current=s.MetricTotals(sales_amount=950000, order_count=70, avg_ticket=13571.4),
                change_pct=5.4,
            ),
            "950,000원",
        ),
        (
            "get_channel_breakdown",
            s.ChannelBreakdownOutput(
                status="ok",
                period=_period(date(2025, 3, 11), date(2025, 3, 11)),
                channels=[
                    s.ChannelRow(
                        channel="in_store",
                        label="매장",
                        order_count=50,
                        sales_amount=600000,
                        order_share_pct=100.0,
                        sales_share_pct=100.0,
                        order_change_pct=0.0,
                        sales_change_pct=0.0,
                    )
                ],
                total_order_count=50,
                total_sales_amount=600000,
            ),
            "1개 채널",
        ),
        (
            "get_sales_trend",
            s.SalesTrendOutput(
                status="ok",
                period=_period(date(2025, 3, 5), date(2025, 3, 11)),
                direction="up",
                change_pct=8.2,
            ),
            "상승",
        ),
        (
            "get_product_ranking",
            s.ProductRankingOutput(
                status="ok",
                period=_period(date(2025, 3, 11), date(2025, 3, 11)),
                order="top",
                items=[
                    s.RankRow(
                        product_id="P002",
                        name="브라우니",
                        category="베이커리",
                        is_orderable=True,
                        rank=1,
                        sold_qty=61,
                        sales_amount=122000,
                    ),
                    s.RankRow(
                        product_id="P005",
                        name="소금빵",
                        category="베이커리",
                        is_orderable=True,
                        rank=2,
                        sold_qty=40,
                        sales_amount=112000,
                    ),
                ],
            ),
            "2025-03-11 상위 2개: 브라우니 외",
        ),
        (
            "get_waste_summary",
            s.WasteSummaryOutput(
                status="ok",
                period=_period(date(2025, 3, 11), date(2025, 3, 11)),
                waste_qty=12,
                change_pct=-5.0,
                waste_rate_pct=3.2,
            ),
            "폐기 12개",
        ),
        ("get_inventory_cover", _inventory_risk(), "위험 2건 / 3개 품목"),
        ("get_order_options", _order_options_ok(), "추천안 1개"),
        (
            "compare_holiday_sales",
            s.HolidayComparisonOutput(
                status="ok",
                period_name="추석",
                holiday_name="추석 연휴",
                holiday_daily_avg_qty=520.0,
                change_pct=48.7,
            ),
            "추석 연휴",
        ),
        (
            "get_active_draft",
            s.ActiveDraftOutput(
                status="ok",
                draft_id="draft-001",
                order_status="DRAFT",
                editable=True,
                version=2,
                total_quantity=383,
                total_amount=998200,
                risk=s.DraftRisk(level="HIGH", summary="위험 1건", risky_count=1),
            ),
            "v2 DRAFT · 383개 · 위험 HIGH",
        ),
        (
            "propose_order_draft",
            s.ProposeOrderDraftOutput(status="empty", empty_reason="겹치는 품목 없음"),
            "empty · 겹치는 품목 없음",
        ),
        ("propose_draft_patch", _patch_ok(), "ok · 2개 품목 변경 · 383 → 300개 · 위험 HIGH"),
        (
            "get_hq_summary",
            s.HqSummaryOutput(
                store_count=5,
                sales_amount=8500000,
                customer_order_count=620,
                orders_in_progress=2,
                orders_confirmed=3,
                open_alerts=4,
                stores_with_alerts=2,
                top_store="샘플 1호점 · 도심",
            ),
            "점포 5곳",
        ),
        (
            "get_hq_store_ranking",
            s.HqStoreRankingOutput(
                metric="sales_amount",
                order="top",
                rows=[
                    s.HqStoreRow(
                        rank=1,
                        store_id="S001",
                        store_name="샘플 1호점 · 도심",
                        region="가상시 중앙구",
                        biz_date=date(2025, 3, 11),
                        sales_amount=2100000,
                        order_count=150,
                        sales_change_vs_last_week_pct=8.4,
                        orders_in_progress=1,
                        orders_confirmed=1,
                        open_alerts=2,
                    )
                ],
            ),
            "매출 상위 1곳: 샘플 1호점 · 도심",
        ),
    ]

    for name, model, expected in cases:
        line = summarize_result(name, model.model_dump(mode="json"))
        assert "\n" not in line
        assert len(line) <= 80
        assert expected in line

        # Empty dict must never raise and must stay within 80 chars.
        empty_line = summarize_result(name, {})
        assert "\n" not in empty_line
        assert len(empty_line) <= 80

    # Long message gets clipped cleanly to <= 80 chars.
    long_patch = s.ProposeDraftPatchOutput(
        status="no_change",
        message="가" * 120,
        draft_id="draft-001",
        expected_version=1,
    )
    clipped = summarize_result("propose_draft_patch", long_patch.model_dump(mode="json"))
    assert len(clipped) <= 80
    assert clipped.endswith("…")

    assert summarize_result("unknown_tool", {"anything": 1}) == ""
    assert summarize_result("unknown_tool", {}) == ""


def test_defensive_missing_or_none_keys_never_raise() -> None:
    tool_names = [
        "resolve_products",
        "get_sales_comparison",
        "get_channel_breakdown",
        "get_sales_trend",
        "get_product_ranking",
        "get_waste_summary",
        "get_inventory_cover",
        "get_order_options",
        "compare_holiday_sales",
        "get_active_draft",
        "propose_order_draft",
        "propose_draft_patch",
        "get_hq_summary",
        "get_hq_store_ranking",
    ]
    for name in tool_names:
        rec = ToolCallRecord(step=1, order=1, name=name, arguments={}, status=PASS, output={})
        reply = _compose([rec])
        assert isinstance(reply.answer, str)
        rec_none = ToolCallRecord(
            step=1, order=1, name=name, arguments={}, status=PASS, output=None
        )
        reply_none = _compose([rec_none])
        assert isinstance(reply_none.answer, str)
