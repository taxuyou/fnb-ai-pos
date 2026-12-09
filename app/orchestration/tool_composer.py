"""Deterministic answer composer and trace summarizer for tool-agent turns.

Pure functions only: no LLM calls and no database access. Every figure in the
composed answer comes directly from the tool output JSON, and proposal tools
always make clear that nothing has been written or applied yet.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.agents.base import josa, signed_pct, won
from app.agents.tools import HQ_ONLY, default_tool_specs
from app.orchestration.tool_types import (
    BLOCK,
    MAX_STEPS,
    MAX_TOOL_CALLS,
    STOP_INVALID_ARGUMENTS,
    STOP_LLM_ERROR,
    STOP_MAX_STEPS,
    STOP_MAX_TOOL_CALLS,
    ComposedReply,
    ToolCallRecord,
    TurnState,
)

_HQ_ONLY_TOOLS: frozenset[str] = frozenset(
    spec.name for spec in default_tool_specs() if spec.roles == HQ_ONLY
)

_TREND_DIRECTION_LABELS: dict[str, str] = {
    "up": "상승",
    "down": "하락",
    "flat": "보합",
}

_HQ_METRIC_LABELS: dict[str, str] = {
    "sales_amount": "매출",
    "order_count": "주문 건수",
    "sales_change_pct": "전주 대비 증감률",
    "open_alerts": "열린 알림",
}

_PATCH_FALLBACK_MESSAGES: dict[str, str] = {
    "no_change": "변경된 품목이 없어 초안 변경안을 만들지 않았습니다.",
    "draft_not_found": "열려 있는 발주 초안을 찾지 못했습니다.",
    "not_editable": "이미 확정된 주문이라 수정할 수 없습니다.",
    "version_conflict": "초안 버전이 바뀌어 변경안을 준비할 수 없습니다. 최신 초안을 다시 확인해 주세요.",
}

_STOP_REASONS: dict[str, str] = {
    STOP_MAX_STEPS: f"계획 상한 {MAX_STEPS}회에 이르러 확인한 내용까지만 답했습니다",
    STOP_MAX_TOOL_CALLS: f"도구 호출 상한 {MAX_TOOL_CALLS}회에 이르러 확인한 내용까지만 답했습니다",
    STOP_INVALID_ARGUMENTS: "조회 입력 조건 오류로 추가 조회를 중단하고 확인한 내용까지만 답했습니다",
    STOP_LLM_ERROR: "계획 생성 중 오류가 발생해 확인한 내용까지만 답했습니다",
}

_SUMMARY_MAX_CHARS = 80
_MAX_LISTED_EXCLUSIONS = 5


# ── safe accessors & formatters ──────────────────────────────────────────


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return default


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value).strip())
    except (ValueError, TypeError):
        return None


def _as_str(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def _fmt_num(value: Any) -> str:
    """Format an int or float with commas, without dropping decimal precision."""

    num = _as_float(value)
    if num is None:
        return "-"
    if num.is_integer():
        return f"{int(num):,}"
    formatted = f"{num:,.4f}".rstrip("0").rstrip(".")
    return formatted


def _fmt_pct(value: Any) -> str:
    num = _as_float(value)
    return "계산 불가" if num is None else f"{num:.1f}%"


def _fmt_signed_pct(value: Any) -> str:
    return signed_pct(_as_float(value))


def _fmt_signed_int(value: Any) -> str:
    num = _as_int(value)
    if num == 0:
        return "0"
    return f"{num:+,d}"


def _fmt_signed_won(value: Any) -> str:
    num = _as_int(value)
    if num > 0:
        return f"+{won(num)}"
    return won(num)


def _fmt_ticket(value: Any) -> str:
    num = _as_float(value)
    return "계산 불가" if num is None else won(num)


def _period_label(output: dict[str, Any], key: str = "period") -> str:
    return _as_str(_as_dict(output.get(key)).get("label")).strip()


def _clip(text: str, limit: int = _SUMMARY_MAX_CHARS) -> str:
    single = " ".join(text.split())
    if len(single) <= limit:
        return single
    return single[: limit - 1].rstrip() + "…"


def _dedup_key(name: Any, value: Any) -> tuple[str, str]:
    try:
        serialized = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    except TypeError:
        serialized = repr(value)
    return (_as_str(name), serialized)


# ── ignored_params ───────────────────────────────────────────────────────


def _block_reason(name: str, reason: str | None) -> str:
    if reason == "tool_not_allowed":
        if name in _HQ_ONLY_TOOLS:
            return f"현재 역할에서는 본사 전용 조회({name})를 쓸 수 없어 실행하지 않았습니다"
        return f"현재 역할에서는 허용되지 않은 조회({name})라 실행하지 않았습니다"
    if reason == "unknown_tool":
        return f"지원하지 않는 조회({name})라 실행하지 않았습니다"
    if reason == "tool_error":
        return f"조회({name}) 실행 중 오류가 발생해 결과를 포함하지 못했습니다"
    if reason == "max_tool_calls":
        return f"호출 상한 {MAX_TOOL_CALLS}회에 이르러 조회({name})를 실행하지 않았습니다"
    if reason == "invalid_arguments":
        return f"조회({name}) 입력 조건이 올바르지 않아 실행하지 않았습니다"
    return f"조회({name})를 실행하지 않았습니다"


def _collect_ignored_params(
    records: list[ToolCallRecord],
    stop_reason: str,
    notices: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build deduplicated ``ignored_params`` entries in specification order."""

    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    def add(name: str, value: Any, reason: str) -> None:
        key = _dedup_key(name, value)
        if key in seen:
            return
        seen.add(key)
        entries.append({"name": name, "value": value, "reason": reason})

    # 1. Planner notices verbatim.
    for notice in notices or []:
        if not isinstance(notice, dict):
            continue
        name = _as_str(notice.get("name"))
        value = notice.get("value")
        reason = _as_str(notice.get("reason"))
        if name or reason:
            add(name, value, reason)

    # 2. Ambiguous and unmatched product names from resolve_products.
    for record in records:
        if not record.passed or record.name != "resolve_products":
            continue
        output = _as_dict(record.output)
        for item in _as_list(output.get("ambiguous")):
            if not isinstance(item, dict):
                continue
            query = _as_str(item.get("query")).strip()
            if not query:
                continue
            candidates = [
                _as_str(cand.get("name")).strip()
                for cand in _as_list(item.get("candidates"))
                if isinstance(cand, dict) and _as_str(cand.get("name")).strip()
            ]
            cand_part = f"({', '.join(candidates)})" if candidates else ""
            add(
                "product_name",
                query,
                f"'{query}'에 해당하는 상품이 여러 개{cand_part}라 적용하지 않았습니다",
            )
        for raw_term in _as_list(output.get("unmatched")):
            term = _as_str(raw_term).strip()
            if not term:
                continue
            particle = josa(term, "은", "는")
            add(
                "product_name",
                term,
                f"'{term}'{particle} 등록된 상품이 아니라 적용하지 않았습니다",
            )

    # 3. Blocked tool calls (skip repaired invalid_arguments calls).
    for idx, record in enumerate(records):
        if record.status != BLOCK:
            continue
        if record.reason == "invalid_arguments" and any(
            later.passed and later.name == record.name for later in records[idx + 1 :]
        ):
            continue
        add("tool", record.name, _block_reason(record.name, record.reason))

    # 4. Non-normal stop reason.
    if stop_reason in _STOP_REASONS:
        add("tool_agent", stop_reason, _STOP_REASONS[stop_reason])

    return entries


# ── proposal renderers ───────────────────────────────────────────────────


def _compose_draft_patch(output: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    status = _as_str(output.get("status"))
    notes = [
        _as_str(note).strip() for note in _as_list(output.get("notes")) if _as_str(note).strip()
    ]

    if status != "ok":
        lines: list[str] = []
        message = _as_str(output.get("message")).strip()
        if message:
            lines.append(message)
        else:
            lines.append(_PATCH_FALLBACK_MESSAGES.get(status, "초안 변경안을 만들지 못했습니다."))
        lines.extend(notes)
        return "\n".join(lines), []

    lines = ["초안 변경안입니다. 아직 적용하지 않았습니다."]
    for change in _as_list(output.get("changes")):
        if not isinstance(change, dict):
            continue
        name = _as_str(change.get("name"))
        before = _as_int(change.get("before"))
        after = _as_int(change.get("after"))
        delta = _as_int(change.get("delta"))
        lines.append(f"- {name} {before:,}개 → {after:,}개 ({_fmt_signed_int(delta)})")

    before_qty = _as_int(output.get("before_total_quantity"))
    after_qty = _as_int(output.get("after_total_quantity"))
    qty_delta = _as_int(output.get("quantity_delta"))
    before_amt = _as_int(output.get("before_total_amount"))
    after_amt = _as_int(output.get("after_total_amount"))
    amt_delta = _as_int(output.get("amount_delta"))
    lines.append(
        f"합계 {before_qty:,}개 → {after_qty:,}개 ({_fmt_signed_int(qty_delta)}), "
        f"{won(before_amt)} → {won(after_amt)} ({_fmt_signed_won(amt_delta)})"
    )

    risk_before = _as_dict(output.get("risk_before"))
    risk_after = _as_dict(output.get("risk_after"))
    if risk_after:
        before_level = _as_str(risk_before.get("level")).strip()
        after_level = _as_str(risk_after.get("level")).strip()
        summary = _as_str(risk_after.get("summary")).strip()
        if before_level and after_level and before_level != after_level:
            level_text = f"{before_level} → {after_level}"
        else:
            level_text = after_level
        if level_text and summary:
            lines.append(f"변경 후 위험 수준: {level_text} ({summary})")
        elif level_text:
            lines.append(f"변경 후 위험 수준: {level_text}")
        elif summary:
            lines.append(f"변경 후 위험: {summary}")
        for item in _as_list(risk_after.get("items")):
            if not isinstance(item, dict):
                continue
            item_name = _as_str(item.get("name")).strip()
            item_msg = _as_str(item.get("message")).strip()
            if item_name and item_msg:
                lines.append(f"- {item_name}: {item_msg}")
            elif item_msg:
                lines.append(f"- {item_msg}")

    lines.extend(notes)
    lines.append("'이 변경 적용' 버튼을 누르면 초안에 적용됩니다.")

    action = output.get("action")
    actions = [action] if isinstance(action, dict) else []
    return "\n".join(lines), actions


def _brief_inventory_evidence(output: dict[str, Any]) -> str:
    status = _as_str(output.get("status"))
    lt = _fmt_num(output.get("lead_time_hours"))
    if status == "no_data":
        return "재고 확인: 판매 이력 또는 재고 데이터가 없어 소진 위험을 평가하지 못했습니다."
    if status == "no_risk":
        return f"재고 확인(리드타임 {lt}시간 기준): 소진 위험 품목이 없습니다."
    if status == "risk":
        items = [it for it in _as_list(output.get("items")) if isinstance(it, dict)]
        risky = [it for it in items if _as_str(it.get("risk")) in {"HIGH", "MEDIUM"}]
        count = _as_int(output.get("risk_count"), len(risky))
        if risky:
            parts = []
            for it in risky:
                name = _as_str(it.get("name"))
                qty = _as_int(it.get("on_hand_qty"))
                cover = _as_float(it.get("hours_of_cover"))
                if cover is not None:
                    parts.append(f"{name}(현재고 {qty:,}개, 약 {_fmt_num(cover)}시간분)")
                else:
                    parts.append(f"{name}(현재고 {qty:,}개)")
            return f"재고 확인(리드타임 {lt}시간 기준): 소진 위험 {count:,}건 — {', '.join(parts)}."
        return f"재고 확인(리드타임 {lt}시간 기준): 소진 위험 품목이 {count:,}개 있습니다."
    return "재고 확인: 소진 위험 상태를 확인하지 못했습니다."


def _brief_ranking_evidence(output: dict[str, Any]) -> str:
    status = _as_str(output.get("status"))
    period = _period_label(output)
    if status == "unknown_category":
        cat = _as_str(output.get("category"))
        return f"판매 순위: '{cat}' 분류를 찾지 못했습니다."
    items = [it for it in _as_list(output.get("items")) if isinstance(it, dict)]
    if status != "ok" or not items:
        prefix = f"판매 순위({period})" if period else "판매 순위"
        return f"{prefix}: 해당 구간 판매 데이터가 없습니다."
    order_label = "하위" if _as_str(output.get("order")) == "bottom" else "상위"
    category = _as_str(output.get("category")).strip()
    scope_parts = [part for part in (period, category, order_label) if part]
    scope = " ".join(scope_parts)
    item_text = ", ".join(
        f"{_as_str(it.get('name'))} {_as_int(it.get('sold_qty')):,}개" for it in items
    )
    return f"판매 순위({scope}): {item_text}."


def _find_matching_deviation(
    reference_date: str | None, pass_records: list[ToolCallRecord]
) -> float | None:
    if not reference_date:
        return None
    for record in reversed(pass_records):
        if record.name != "get_order_options":
            continue
        output = _as_dict(record.output)
        for option in _as_list(output.get("options")):
            if not isinstance(option, dict):
                continue
            if _as_str(option.get("reference_date")) == reference_date:
                dev = _as_float(option.get("deviation_from_avg_pct"))
                if dev is not None:
                    return dev
    return None


def _compose_order_draft(
    state: TurnState,
    output: dict[str, Any],
    pass_records: list[ToolCallRecord],
) -> tuple[str, list[dict[str, Any]]]:
    lines: list[str] = []

    # Supporting read-tool evidence from the same turn.
    for record in pass_records:
        rec_out = _as_dict(record.output)
        if record.name == "get_inventory_cover":
            lines.append(_brief_inventory_evidence(rec_out))
        elif record.name == "get_product_ranking":
            lines.append(_brief_ranking_evidence(rec_out))

    status = _as_str(output.get("status"))
    notes = [
        _as_str(note).strip() for note in _as_list(output.get("notes")) if _as_str(note).strip()
    ]

    if status == "empty":
        empty_reason = _as_str(output.get("empty_reason")).strip()
        if empty_reason:
            sep = " " if empty_reason.endswith(".") else ". "
            lines.append(f"{empty_reason}{sep}발주안을 만들지 않았습니다.")
        else:
            lines.append("조건에 맞는 품목이 없어 발주안을 만들지 않았습니다.")
        lines.extend(notes)
        return "\n".join(lines), []

    if status != "ok":
        lines.append("기준으로 삼을 판매 데이터가 없어 발주안을 만들지 못했습니다.")
        lines.extend(notes)
        return "\n".join(lines), []

    basis_label = _as_str(output.get("basis_label")).strip() or "판매 이력"
    if not basis_label.endswith("기준"):
        basis_label += " 기준"
    target_date = _as_str(output.get("target_date")).strip()
    if target_date:
        lines.append(
            f"{basis_label} 발주안입니다(대상일 {target_date}). 아직 초안을 만들지 않았습니다."
        )
    else:
        lines.append(f"{basis_label} 발주안입니다. 아직 초안을 만들지 않았습니다.")

    reason = _as_str(output.get("reason")).strip()
    if reason:
        lines.append(f"선정 사유: {reason}")

    item_names = set()
    for item in _as_list(output.get("items")):
        if not isinstance(item, dict):
            continue
        item_names.add(_as_str(item.get("name")))
        lines.append(f"- {_as_str(item.get('name'))} {_as_int(item.get('quantity')):,}개")

    total_qty = _as_int(output.get("total_quantity"))
    total_amt = _as_int(output.get("total_amount"))
    lines.append(f"합계 {total_qty:,}개, {won(total_amt)}")

    excluded = [it for it in _as_list(output.get("excluded")) if isinstance(it, dict)]
    if len(excluded) > _MAX_LISTED_EXCLUSIONS:
        # A selection of a few products leaves most of the base plan out: count, do not list.
        lines.append(f"기준안의 다른 품목 {len(excluded):,}개는 넣지 않았습니다.")
    elif excluded:
        excl_text = ", ".join(
            f"{_as_str(it.get('name'))}(기준안 {_as_int(it.get('quantity')):,}개)"
            for it in excluded
        )
        lines.append(f"제외: {excl_text}")

    not_in_base = [
        _as_str(pid).strip() for pid in _as_list(output.get("not_in_base")) if _as_str(pid).strip()
    ]
    if not_in_base:
        name_by_id = {
            _as_str(prod.get("product_id")): _as_str(prod.get("name"))
            for prod in (state.products or [])
            if isinstance(prod, dict) and prod.get("product_id") and prod.get("name")
        }
        resolved = [name_by_id.get(pid, pid) for pid in not_in_base]
        lines.append(f"기준안에 없는 품목: {', '.join(resolved)}")

    promotion = _as_str(output.get("promotion")).strip()
    if promotion:
        promo_line = f"기준일에 '{promotion}' 프로모션이 있어 그날 판매량에 프로모션 영향이 섞여 있을 수 있습니다."
    else:
        promo_line = "기준일에는 프로모션이 없었습니다."
    ref_date = _as_str(output.get("reference_date")).strip() or None
    deviation = _find_matching_deviation(ref_date, pass_records)
    if deviation is not None:
        promo_line += (
            f" 기준일 판매량은 최근 4주 같은 요일 평균 대비 {signed_pct(deviation)}였습니다."
        )
    lines.append(promo_line)

    # A stockout on the reference day matters here only for a product that is proposed.
    stockouts = [
        _as_str(name).strip()
        for name in _as_list(output.get("stockout_products"))
        if _as_str(name).strip() in item_names
    ]
    if stockouts:
        lines.append(
            f"기준일에 품절이 있던 품목({', '.join(stockouts)})은 실제 수요가 판매량보다 컸을 수 있습니다."
        )

    # The sentence above already says what a stockout note would say.
    lines.extend(note for note in notes if "품절" not in note)
    lines.append("'이 안으로 초안 만들기' 버튼을 누르면 발주 초안을 생성할 수 있습니다.")

    action = output.get("action")
    actions = [action] if isinstance(action, dict) else []
    return "\n".join(lines), actions


# ── standalone read-tool renderers ───────────────────────────────────────


def _render_active_draft(output: dict[str, Any]) -> str:
    if _as_str(output.get("status")) != "ok":
        return "열려 있는 발주 초안을 찾지 못했습니다."

    version = output.get("version")
    order_status = _as_str(output.get("order_status")).strip()
    total_qty = _as_int(output.get("total_quantity"))
    total_amt = _as_int(output.get("total_amount"))

    meta_parts = []
    if version is not None:
        meta_parts.append(f"버전 {_as_int(version)}")
    if order_status:
        meta_parts.append(f"상태 {order_status}")
    meta = f"({', '.join(meta_parts)})" if meta_parts else ""
    lines = [f"발주 초안{meta}은 합계 {total_qty:,}개, {won(total_amt)}입니다."]

    if output.get("editable") is False:
        lines.append("이미 확정된 주문이라 수정할 수 없습니다.")

    risk = _as_dict(output.get("risk"))
    if risk:
        level = _as_str(risk.get("level")).strip()
        summary = _as_str(risk.get("summary")).strip()
        if level and summary:
            lines.append(f"위험 수준: {level} ({summary})")
        elif level:
            lines.append(f"위험 수준: {level}")
        elif summary:
            lines.append(f"위험 요약: {summary}")

    items = [it for it in _as_list(output.get("items")) if isinstance(it, dict)]
    risky = [it for it in items if it.get("risk_type") or it.get("risk_message")]
    if risky:
        for it in risky:
            name = _as_str(it.get("name"))
            qty = _as_int(it.get("quantity"))
            base_qty = _as_int(it.get("baseline_quantity"))
            ratio = _as_float(it.get("ratio_pct"))
            msg = _as_str(it.get("risk_message")).strip()
            if ratio is not None:
                detail = f"기준 {base_qty:,}개의 {ratio:.1f}%"
            else:
                detail = f"기준 {base_qty:,}개"
            suffix = f": {msg}" if msg else ""
            lines.append(f"- {name} {qty:,}개({detail}){suffix}")
    else:
        lines.append("위험 품목이 없습니다.")

    return "\n".join(lines)


def _render_order_options(output: dict[str, Any]) -> str:
    target_date = _as_str(output.get("target_date")).strip()
    weekday = _as_str(output.get("target_weekday")).strip()
    date_part = f"{target_date}({weekday})" if target_date and weekday else target_date
    options = [opt for opt in _as_list(output.get("options")) if isinstance(opt, dict)]

    if _as_str(output.get("status")) != "ok" or not options:
        prefix = f"{date_part} " if date_part else ""
        return f"{prefix}발주 추천안을 만들 판매 데이터가 없습니다."

    deadline = _as_str(output.get("deadline")).strip()
    avg_qty = _as_float(output.get("four_week_avg_quantity"))
    header_meta = []
    if deadline:
        header_meta.append(f"마감 {deadline}")
    if avg_qty is not None:
        header_meta.append(f"4주 평균 {_fmt_num(avg_qty)}개")
    meta = f"({', '.join(header_meta)})" if header_meta else ""
    prefix = f"{date_part} 납품 " if date_part else ""
    lines = [f"{prefix}발주 추천안입니다{meta}."]

    for opt in options:
        label = _as_str(opt.get("label"))
        ref_date = _as_str(opt.get("reference_date"))
        qty = _as_int(opt.get("total_quantity"))
        amt = _as_int(opt.get("total_amount"))
        dev = _fmt_signed_pct(opt.get("deviation_from_avg_pct"))
        parts = [f"{label}({ref_date}): {qty:,}개, {won(amt)}, 4주 평균 대비 {dev}"]
        promo = _as_str(opt.get("promotion")).strip()
        if promo:
            parts.append(f"프로모션: {promo}")
        stockouts = [
            _as_str(name).strip()
            for name in _as_list(opt.get("stockout_products"))
            if _as_str(name).strip()
        ]
        if stockouts:
            parts.append(f"품절 품목: {', '.join(stockouts)}")
        lines.append("- " + ", ".join(parts))

    return "\n".join(lines)


def _render_holiday_comparison(output: dict[str, Any]) -> str:
    status = _as_str(output.get("status"))
    period_name = _as_str(output.get("period_name")).strip() or "해당"
    holiday_name = _as_str(output.get("holiday_name")).strip() or period_name

    if status == "not_found":
        return f"'{period_name}' 명절 기간 정보를 찾지 못했습니다."
    if status != "ok":
        return f"{holiday_name} 기간의 비교할 판매 데이터가 없습니다."

    h_label = _period_label(output, "holiday")
    b_label = _period_label(output, "baseline")
    h_avg = _fmt_num(output.get("holiday_daily_avg_qty"))
    b_avg = _fmt_num(output.get("baseline_daily_avg_qty"))
    change = _fmt_signed_pct(output.get("change_pct"))
    h_span = f"({h_label})" if h_label else ""
    b_span = f"({b_label})" if b_label else ""
    return (
        f"{holiday_name}{h_span} 하루 평균 판매량은 {h_avg}개로, "
        f"비교 기간{b_span} 하루 평균 {b_avg}개 대비 {change}입니다."
    )


def _render_inventory_cover(output: dict[str, Any]) -> str:
    status = _as_str(output.get("status"))
    lt = _fmt_num(output.get("lead_time_hours"))
    as_of = _as_str(output.get("as_of")).strip()
    as_of_part = f" (기준일 {as_of})" if as_of else ""
    items = [it for it in _as_list(output.get("items")) if isinstance(it, dict)]

    lines: list[str] = []
    if status == "no_data":
        lines.append("판매 이력 또는 재고 데이터가 없어 소진 위험을 평가하지 못했습니다.")
        for it in items:
            lines.append(
                f"- {_as_str(it.get('name'))}: 현재고 {_as_int(it.get('on_hand_qty')):,}개 (판매 이력 없음)"
            )
    elif status == "no_risk":
        lines.append(f"리드타임 {lt}시간 기준으로 소진 위험 품목이 없습니다.{as_of_part}")
        for it in items:
            name = _as_str(it.get("name"))
            qty = _as_int(it.get("on_hand_qty"))
            cover = _as_float(it.get("hours_of_cover"))
            cover_text = (
                f"약 {_fmt_num(cover)}시간분" if cover is not None else "소진 예상 시간 계산 불가"
            )
            lines.append(f"- {name}: 현재고 {qty:,}개, {cover_text}")
    elif status == "risk":
        risk_count = _as_int(output.get("risk_count"))
        lines.append(
            f"리드타임 {lt}시간 기준으로 소진 위험 품목이 {risk_count:,}개 있습니다.{as_of_part}"
        )
        for it in items:
            name = _as_str(it.get("name"))
            qty = _as_int(it.get("on_hand_qty"))
            cover = _as_float(it.get("hours_of_cover"))
            risk = _as_str(it.get("risk"))
            rec = _as_int(it.get("recommended_qty"))
            if risk in {"HIGH", "MEDIUM"}:
                cover_text = (
                    f"약 {_fmt_num(cover)}시간분"
                    if cover is not None
                    else "소진 예상 시간 계산 불가"
                )
                rec_text = f", {rec:,}개 추가 생산 권장" if rec > 0 else ""
                lines.append(f"- {name}: 현재고 {qty:,}개, {cover_text}({risk}){rec_text}")
            elif risk == "NO_DATA" or cover is None:
                lines.append(f"- {name}: 현재고 {qty:,}개, 판매 이력 없음")
            else:
                lines.append(f"- {name}: 현재고 {qty:,}개, 약 {_fmt_num(cover)}시간분(정상)")
    else:
        lines.append("판매 이력 또는 재고 데이터가 없어 소진 위험을 평가하지 못했습니다.")

    excluded = [
        _as_str(cat).strip()
        for cat in _as_list(output.get("excluded_categories"))
        if _as_str(cat).strip()
    ]
    if excluded:
        lines.append(f"평가 제외 분류: {', '.join(excluded)}")

    unmatched = [
        _as_str(name).strip() for name in _as_list(output.get("unmatched")) if _as_str(name).strip()
    ]
    if unmatched:
        lines.append(f"재고 목록에서 찾지 못한 품목: {', '.join(unmatched)}")

    return "\n".join(lines)


def _render_sales_comparison(output: dict[str, Any]) -> str:
    channel_label = _as_str(output.get("channel_label")).strip()
    scope = f"{channel_label} " if channel_label else ""
    cur_label = _period_label(output, "period")
    prev_label = _period_label(output, "previous_period")

    if _as_str(output.get("status")) != "ok":
        period_part = f"{cur_label} " if cur_label else ""
        return f"{scope}{period_part}매출 비교 데이터가 없습니다."

    metric = _as_str(output.get("metric"), "sales_amount")
    cur = _as_dict(output.get("current"))
    prev = _as_dict(output.get("previous"))
    change = _fmt_signed_pct(output.get("change_pct"))

    cur_sales = _as_int(cur.get("sales_amount"))
    prev_sales = _as_int(prev.get("sales_amount"))
    cur_orders = _as_int(cur.get("order_count"))
    prev_orders = _as_int(prev.get("order_count"))
    cur_ticket = cur.get("avg_ticket")
    prev_ticket = prev.get("avg_ticket")

    prefix = f"{scope}{cur_label}".strip()
    lead = f"{prefix} " if prefix else ""
    prev_head = f"비교 구간({prev_label}, " if prev_label else "비교 구간("

    lines: list[str] = []
    if metric == "order_count":
        lines.append(
            f"{lead}주문 건수는 {cur_orders:,}건으로 {prev_head}{prev_orders:,}건) 대비 {change}입니다."
        )
        lines.append(
            f"같은 기간 매출은 {won(cur_sales)}, 객단가는 {_fmt_ticket(cur_ticket)}입니다."
        )
    elif metric == "avg_ticket":
        if _as_float(cur_ticket) is None:
            lines.append(f"{lead}객단가는 계산 불가입니다({prev_head}{_fmt_ticket(prev_ticket)})).")
        else:
            lines.append(
                f"{lead}객단가는 {_fmt_ticket(cur_ticket)}으로 "
                f"{prev_head}{_fmt_ticket(prev_ticket)}) 대비 {change}입니다."
            )
        lines.append(f"같은 기간 매출은 {won(cur_sales)}, 주문 건수는 {cur_orders:,}건입니다.")
    else:
        lines.append(
            f"{lead}매출은 {won(cur_sales)}으로 {prev_head}{won(prev_sales)}) 대비 {change}입니다."
        )
        lines.append(
            f"같은 기간 주문 건수는 {cur_orders:,}건, 객단가는 {_fmt_ticket(cur_ticket)}입니다."
        )

    data_days = output.get("data_days")
    expected_days = output.get("expected_days")
    if (
        data_days is not None
        and expected_days is not None
        and _as_int(expected_days) > 0
        and _as_int(data_days) < _as_int(expected_days)
    ):
        lines.append(
            f"참고: 조회 구간 {_as_int(expected_days):,}일 중 {_as_int(data_days):,}일치 데이터만 있습니다."
        )

    return "\n".join(lines)


def _render_channel_breakdown(output: dict[str, Any]) -> str:
    cur_label = _period_label(output, "period")
    prev_label = _period_label(output, "previous_period")
    channels = [row for row in _as_list(output.get("channels")) if isinstance(row, dict)]

    if _as_str(output.get("status")) != "ok" or not channels:
        prefix = f"{cur_label} " if cur_label else ""
        return f"{prefix}채널별 매출 데이터가 없습니다."

    prev_part = f"(비교: {prev_label})" if prev_label else ""
    prefix = f"{cur_label} " if cur_label else ""
    lines = [f"{prefix}채널별 현황입니다{prev_part}."]
    for row in channels:
        label = _as_str(row.get("label"))
        orders = _as_int(row.get("order_count"))
        sales = _as_int(row.get("sales_amount"))
        order_share = _fmt_pct(row.get("order_share_pct"))
        sales_share = _fmt_pct(row.get("sales_share_pct"))
        order_chg = _fmt_signed_pct(row.get("order_change_pct"))
        sales_chg = _fmt_signed_pct(row.get("sales_change_pct"))
        lines.append(
            f"- {label}: 주문 {orders:,}건(비중 {order_share}, {order_chg}), "
            f"매출 {won(sales)}(비중 {sales_share}, {sales_chg})"
        )

    total_orders = _as_int(output.get("total_order_count"))
    total_sales = _as_int(output.get("total_sales_amount"))
    lines.append(f"합계: 주문 {total_orders:,}건, 매출 {won(total_sales)}")
    return "\n".join(lines)


def _render_sales_trend(output: dict[str, Any]) -> str:
    cur_label = _period_label(output, "period")
    prefix = f"{cur_label} " if cur_label else ""

    if _as_str(output.get("status")) != "ok":
        return f"{prefix}매출 추이를 확인할 데이터가 없습니다."

    direction = _as_str(output.get("direction"), "insufficient")
    data_days = _as_int(output.get("data_days"))
    expected_days = _as_int(output.get("expected_days"))

    if direction == "insufficient":
        if expected_days > 0:
            return (
                f"{prefix}구간은 데이터가 부족해 추이를 판정할 수 없습니다"
                f"(조회 {expected_days:,}일 중 데이터 {data_days:,}일)."
            )
        return f"{prefix}구간은 데이터가 부족해 추이를 판정할 수 없습니다."

    dir_label = _TREND_DIRECTION_LABELS.get(direction, direction)
    first_days = _as_int(output.get("first_half_days"))
    second_days = _as_int(output.get("second_half_days"))
    first_avg = _as_float(output.get("first_half_avg"))
    second_avg = _as_float(output.get("second_half_avg"))
    first_str = won(first_avg) if first_avg is not None else "계산 불가"
    second_str = won(second_avg) if second_avg is not None else "계산 불가"
    change = _fmt_signed_pct(output.get("change_pct"))

    lines = [
        f"{prefix}매출 추이는 {dir_label} 흐름입니다.",
        f"앞 {first_days:,}일 하루 평균 {first_str}, 뒤 {second_days:,}일 하루 평균 {second_str}으로 {change}입니다.",
    ]
    if expected_days > 0 and data_days < expected_days:
        lines.append(f"참고: 조회 구간 {expected_days:,}일 중 {data_days:,}일치 데이터 기준입니다.")
    return "\n".join(lines)


def _render_product_ranking(output: dict[str, Any]) -> str:
    status = _as_str(output.get("status"))
    cur_label = _period_label(output, "period")
    category = _as_str(output.get("category")).strip()

    if status == "unknown_category":
        avail = [
            _as_str(cat).strip()
            for cat in _as_list(output.get("available_categories"))
            if _as_str(cat).strip()
        ]
        if avail:
            return (
                f"'{category}' 분류를 찾지 못했습니다. 조회 가능한 분류는 {', '.join(avail)}입니다."
            )
        return f"'{category}' 분류를 찾지 못했습니다."

    items = [it for it in _as_list(output.get("items")) if isinstance(it, dict)]
    cat_part = f"{category} " if category else ""
    prefix = f"{cur_label} " if cur_label else ""
    if status != "ok" or not items:
        return f"{prefix}{cat_part}상품 판매 순위 데이터가 없습니다."

    bottom = _as_str(output.get("order")) == "bottom"
    if bottom:
        lines = [f"{prefix}{cat_part}판매 하위 {len(items):,}개 품목입니다(적게 팔린 순)."]
    else:
        lines = [f"{prefix}{cat_part}판매 상위 {len(items):,}개 품목입니다."]
    for it in items:
        rank = _as_int(it.get("rank"))
        name = _as_str(it.get("name"))
        qty = _as_int(it.get("sold_qty"))
        amt = _as_int(it.get("sales_amount"))
        # "1위" would read as the best seller, so the reversed list carries no rank label.
        label = "" if bottom else f"{rank}위 "
        lines.append(f"- {label}{name}: {qty:,}개, {won(amt)}")
    return "\n".join(lines)


def _render_waste_summary(output: dict[str, Any]) -> str:
    cur_label = _period_label(output, "period")
    prev_label = _period_label(output, "previous_period")
    prefix = f"{cur_label} " if cur_label else ""

    if _as_str(output.get("status")) != "ok":
        return f"{prefix}폐기 데이터가 없습니다."

    waste_qty = _as_int(output.get("waste_qty"))
    prev_waste_qty = _as_int(output.get("previous_waste_qty"))
    change = _fmt_signed_pct(output.get("change_pct"))
    sold_qty = _as_int(output.get("sold_qty"))
    rate = _fmt_pct(output.get("waste_rate_pct"))
    prev_rate = _as_float(output.get("previous_waste_rate_pct"))

    lines: list[str] = []
    if prev_label:
        lines.append(
            f"{prefix}폐기 수량은 {waste_qty:,}개로 비교 구간({prev_label}, {prev_waste_qty:,}개) 대비 {change}입니다."
        )
    else:
        lines.append(f"{prefix}폐기 수량은 {waste_qty:,}개입니다.")

    if prev_rate is not None:
        lines.append(
            f"폐기율은 {rate}(비교 구간 {_fmt_pct(prev_rate)})이며, 판매 수량은 {sold_qty:,}개입니다."
        )
    else:
        lines.append(f"폐기율은 {rate}이며, 판매 수량은 {sold_qty:,}개입니다.")

    items = [it for it in _as_list(output.get("items")) if isinstance(it, dict)]
    if items:
        lines.append("폐기가 많은 품목:")
        for it in items:
            name = _as_str(it.get("name"))
            w_qty = _as_int(it.get("waste_qty"))
            s_qty = _as_int(it.get("sold_qty"))
            w_rate = _fmt_pct(it.get("waste_rate_pct"))
            lines.append(f"- {name}: 폐기 {w_qty:,}개(판매 {s_qty:,}개, 폐기율 {w_rate})")

    return "\n".join(lines)


def _render_hq_summary(output: dict[str, Any]) -> str:
    store_count = _as_int(output.get("store_count"))
    if store_count <= 0:
        return "조회된 점포가 없습니다."

    sales_amount = _as_int(output.get("sales_amount"))
    orders = _as_int(output.get("customer_order_count"))
    in_progress = _as_int(output.get("orders_in_progress"))
    confirmed = _as_int(output.get("orders_confirmed"))
    open_alerts = _as_int(output.get("open_alerts"))
    stores_with_alerts = _as_int(output.get("stores_with_alerts"))
    top_store = _as_str(output.get("top_store")).strip()

    lines = [
        f"전체 {store_count:,}개 점포 요약입니다.",
        f"- 매출 합계: {won(sales_amount)}, 고객 주문 {orders:,}건",
        f"- 발주 현황: 진행 {in_progress:,}건, 확정 {confirmed:,}건",
        f"- 열린 알림: {open_alerts:,}건(알림 발생 점포 {stores_with_alerts:,}곳)",
    ]
    if top_store:
        lines.append(f"- 매출 1위 점포: {top_store}")
    return "\n".join(lines)


def _render_hq_store_ranking(output: dict[str, Any]) -> str:
    metric_key = _as_str(output.get("metric"), "sales_amount")
    metric_label = _HQ_METRIC_LABELS.get(metric_key, metric_key)
    order_label = "하위" if _as_str(output.get("order")) == "bottom" else "상위"
    rows = [row for row in _as_list(output.get("rows")) if isinstance(row, dict)]

    if not rows:
        return f"{metric_label} 기준 점포 순위 데이터가 없습니다."

    lines = [f"{metric_label} 기준 {order_label} {len(rows):,}개 점포 순위입니다."]
    for row in rows:
        rank = _as_int(row.get("rank"))
        store_name = _as_str(row.get("store_name"))
        sales_amount = _as_int(row.get("sales_amount"))
        order_count = _as_int(row.get("order_count"))
        change = _fmt_signed_pct(row.get("sales_change_vs_last_week_pct"))
        alerts = _as_int(row.get("open_alerts"))
        lines.append(
            f"- {rank}위 {store_name}: 매출 {won(sales_amount)}, "
            f"주문 {order_count:,}건, 전주 대비 {change}, 알림 {alerts:,}건"
        )
    return "\n".join(lines)


_READ_RENDERERS: dict[str, tuple[str, str | None, Callable[[dict[str, Any]], str]]] = {
    "get_active_draft": ("ORDER", "ORDER_DRAFT_RISK", _render_active_draft),
    "get_order_options": ("ORDER", "ORDER_OPTIONS", _render_order_options),
    "compare_holiday_sales": ("order_compare_special", None, _render_holiday_comparison),
    "get_inventory_cover": ("PRODUCTION", None, _render_inventory_cover),
    "get_sales_comparison": ("SALES_COMPARISON", None, _render_sales_comparison),
    "get_channel_breakdown": ("CHANNEL_ANALYSIS", None, _render_channel_breakdown),
    "get_sales_trend": ("TREND", None, _render_sales_trend),
    "get_product_ranking": ("RANKING", None, _render_product_ranking),
    "get_waste_summary": ("WASTE_SUMMARY", None, _render_waste_summary),
    "get_hq_summary": ("HQ_OVERVIEW", None, _render_hq_summary),
    "get_hq_store_ranking": ("HQ_OVERVIEW", None, _render_hq_store_ranking),
}


# ── public API ───────────────────────────────────────────────────────────


def compose_reply(
    state: TurnState,
    records: list[ToolCallRecord],
    stop_reason: str,
    notices: list[dict[str, Any]],
) -> ComposedReply:
    """Write a Korean answer, UI actions, intent and ignored_params from tool records."""

    pass_records = [record for record in records if record.passed]
    data: dict[str, Any] = {
        "tools": [
            {"tool": record.name, "output": _as_dict(record.output)} for record in pass_records
        ]
    }
    ignored = _collect_ignored_params(records, stop_reason, notices)

    # 1. Draft patch proposal takes priority over everything else.
    patch_records = [record for record in pass_records if record.name == "propose_draft_patch"]
    if patch_records:
        answer, actions = _compose_draft_patch(_as_dict(patch_records[-1].output))
        return ComposedReply(
            answer=answer,
            intent="ORDER",
            sub_intent="ORDER_DRAFT_PATCH",
            data=data,
            actions=actions,
            ignored_params=ignored,
        )

    # 2. Order draft proposal comes next, with optional inventory/ranking evidence.
    draft_records = [record for record in pass_records if record.name == "propose_order_draft"]
    if draft_records:
        answer, actions = _compose_order_draft(
            state, _as_dict(draft_records[-1].output), pass_records
        )
        return ComposedReply(
            answer=answer,
            intent="ORDER",
            sub_intent="ORDER_PROPOSAL",
            data=data,
            actions=actions,
            ignored_params=ignored,
        )

    # 3. Render all remaining known read tools in call order; first one sets intent.
    paragraphs: list[str] = []
    first_intent: str | None = None
    first_sub_intent: str | None = None
    for record in pass_records:
        entry = _READ_RENDERERS.get(record.name)
        if entry is None:
            continue
        intent, sub_intent, renderer = entry
        if first_intent is None:
            first_intent = intent
            first_sub_intent = sub_intent
        paragraphs.append(renderer(_as_dict(record.output)))

    if paragraphs and first_intent is not None:
        return ComposedReply(
            answer="\n\n".join(paragraphs),
            intent=first_intent,
            sub_intent=first_sub_intent,
            data=data,
            actions=[],
            ignored_params=ignored,
        )

    # 4. No usable PASS record.
    return ComposedReply(
        answer="요청하신 내용을 확인할 조회를 실행하지 못했습니다.",
        intent="FAQ",
        sub_intent=None,
        data=data,
        actions=[],
        ignored_params=ignored,
    )


def summarize_result(name: str, output: dict[str, Any]) -> str:
    """Produce a single <=80-character Korean summary line for the trace timeline."""

    out = _as_dict(output)

    if name == "resolve_products":
        matched = len(_as_list(out.get("matched")))
        ambiguous = len(_as_list(out.get("ambiguous")))
        unmatched = len(_as_list(out.get("unmatched")))
        return _clip(f"일치 {matched} · 모호 {ambiguous} · 없음 {unmatched}")

    if name == "get_sales_comparison":
        status = _as_str(out.get("status"))
        if status != "ok":
            return _clip(f"{status or 'no_data'} · 매출 데이터 없음")
        label = _period_label(out)
        ch = _as_str(out.get("channel_label")).strip()
        prefix = f"{ch} {label}".strip() if ch else label
        metric = _as_str(out.get("metric"), "sales_amount")
        cur = _as_dict(out.get("current"))
        chg = _fmt_signed_pct(out.get("change_pct"))
        if metric == "order_count":
            body = f"주문 {_as_int(cur.get('order_count')):,}건 ({chg})"
        elif metric == "avg_ticket":
            body = f"객단가 {_fmt_ticket(cur.get('avg_ticket'))} ({chg})"
        else:
            body = f"매출 {won(_as_int(cur.get('sales_amount')))} ({chg})"
        return _clip(f"{prefix} {body}".strip())

    if name == "get_channel_breakdown":
        if _as_str(out.get("status")) != "ok":
            return _clip("no_data · 채널 데이터 없음")
        label = _period_label(out)
        count = len(_as_list(out.get("channels")))
        orders = _as_int(out.get("total_order_count"))
        sales = _as_int(out.get("total_sales_amount"))
        return _clip(f"{label} {count}개 채널 · {orders:,}건 · {won(sales)}".strip())

    if name == "get_sales_trend":
        if _as_str(out.get("status")) != "ok":
            return _clip("no_data · 추이 데이터 없음")
        label = _period_label(out)
        direction = _as_str(out.get("direction"), "insufficient")
        if direction == "insufficient":
            d_days = _as_int(out.get("data_days"))
            e_days = _as_int(out.get("expected_days"))
            return _clip(f"{label} 데이터 부족 ({d_days}/{e_days}일)".strip())
        dir_label = _TREND_DIRECTION_LABELS.get(direction, direction)
        return _clip(f"{label} 추이 {dir_label} ({_fmt_signed_pct(out.get('change_pct'))})".strip())

    if name == "get_product_ranking":
        status = _as_str(out.get("status"))
        if status == "unknown_category":
            return _clip(f"unknown_category · {_as_str(out.get('category'))}")
        items = [it for it in _as_list(out.get("items")) if isinstance(it, dict)]
        if status != "ok" or not items:
            return _clip(f"{status or 'no_data'} · 순위 없음")
        label = _period_label(out)
        order_label = "하위" if _as_str(out.get("order")) == "bottom" else "상위"
        first = _as_str(items[0].get("name"))
        suffix = " 외" if len(items) > 1 else ""
        return _clip(f"{label} {order_label} {len(items)}개: {first}{suffix}".strip())

    if name == "get_waste_summary":
        if _as_str(out.get("status")) != "ok":
            return _clip("no_data · 폐기 데이터 없음")
        label = _period_label(out)
        qty = _as_int(out.get("waste_qty"))
        chg = _fmt_signed_pct(out.get("change_pct"))
        rate = _fmt_pct(out.get("waste_rate_pct"))
        return _clip(f"{label} 폐기 {qty:,}개 ({chg}) · 폐기율 {rate}".strip())

    if name == "get_inventory_cover":
        if _as_str(out.get("status")) == "no_data":
            return _clip("no_data · 평가 불가")
        risk_count = _as_int(out.get("risk_count"))
        total_items = len(_as_list(out.get("items")))
        return _clip(f"위험 {risk_count}건 / {total_items}개 품목")

    if name == "get_order_options":
        options = _as_list(out.get("options"))
        if _as_str(out.get("status")) != "ok" or not options:
            return _clip("no_data · 추천안 없음")
        target = _as_str(out.get("target_date"))
        avg = _fmt_num(out.get("four_week_avg_quantity"))
        return _clip(f"{target} 추천안 {len(options)}개 · 4주 평균 {avg}개".strip())

    if name == "compare_holiday_sales":
        status = _as_str(out.get("status"))
        h_name = _as_str(out.get("holiday_name")) or _as_str(out.get("period_name"))
        if status != "ok":
            return _clip(f"{status or 'no_data'} · {h_name}".strip(" ·"))
        h_avg = _fmt_num(out.get("holiday_daily_avg_qty"))
        chg = _fmt_signed_pct(out.get("change_pct"))
        return _clip(f"{h_name} 일평균 {h_avg}개 ({chg})")

    if name == "get_active_draft":
        if _as_str(out.get("status")) != "ok":
            return _clip("not_found · 초안 없음")
        ver = _as_int(out.get("version"))
        o_status = _as_str(out.get("order_status"))
        qty = _as_int(out.get("total_quantity"))
        level = _as_str(_as_dict(out.get("risk")).get("level")) or "-"
        return _clip(f"v{ver} {o_status} · {qty:,}개 · 위험 {level}")

    if name == "propose_order_draft":
        status = _as_str(out.get("status"))
        if status == "ok":
            items_cnt = len(_as_list(out.get("items")))
            qty = _as_int(out.get("total_quantity"))
            amt = _as_int(out.get("total_amount"))
            return _clip(f"ok · {items_cnt}개 품목 · {qty:,}개 · {won(amt)}")
        if status == "empty":
            reason = _as_str(out.get("empty_reason")).strip() or "남는 품목 없음"
            return _clip(f"empty · {reason}")
        return _clip(f"{status or 'no_data'} · 기준 데이터 없음")

    if name == "propose_draft_patch":
        status = _as_str(out.get("status"))
        if status == "ok":
            cnt = len(_as_list(out.get("changes")))
            b_qty = _as_int(out.get("before_total_quantity"))
            a_qty = _as_int(out.get("after_total_quantity"))
            level = _as_str(_as_dict(out.get("risk_after")).get("level")) or "-"
            return _clip(f"ok · {cnt}개 품목 변경 · {b_qty:,} → {a_qty:,}개 · 위험 {level}")
        msg = _as_str(out.get("message")).strip()
        return _clip(f"{status or 'no_change'} · {msg}" if msg else (status or "no_change"))

    if name == "get_hq_summary":
        if not out:
            return _clip("점포 0곳")
        stores = _as_int(out.get("store_count"))
        sales = _as_int(out.get("sales_amount"))
        alerts = _as_int(out.get("open_alerts"))
        return _clip(f"점포 {stores}곳 · 매출 {won(sales)} · 알림 {alerts}건")

    if name == "get_hq_store_ranking":
        metric_key = _as_str(out.get("metric"), "sales_amount")
        metric_label = _HQ_METRIC_LABELS.get(metric_key, metric_key)
        order_label = "하위" if _as_str(out.get("order")) == "bottom" else "상위"
        rows = [row for row in _as_list(out.get("rows")) if isinstance(row, dict)]
        if not rows:
            return _clip(f"{metric_label} 순위 없음")
        first = _as_str(rows[0].get("store_name"))
        suffix = " 외" if len(rows) > 1 else ""
        return _clip(f"{metric_label} {order_label} {len(rows)}곳: {first}{suffix}")

    return ""
