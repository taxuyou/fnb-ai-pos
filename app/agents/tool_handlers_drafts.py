"""Store-scoped draft inspection and read-only quantity simulations."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.agents import tool_schemas as schemas
from app.agents.base import josa
from app.db.models import OrderStatus
from app.repositories import catalog
from app.workflows.order_approval import (
    MAX_ITEM_QUANTITY,
    SHORTAGE_RATIO,
    WASTE_RATIO,
    RiskAssessment,
    assess_risk,
)

if TYPE_CHECKING:
    from app.agents.tools import ToolContext


_EDITABLE = {OrderStatus.DRAFT.value, OrderStatus.RISK_CHECKED.value}


async def get_active_draft(
    context: ToolContext, payload: schemas.ActiveDraftInput
) -> schemas.ActiveDraftOutput:
    order = await catalog.get_order_for_store(context.session, payload.draft_id, context.store_id)
    if order is None:
        return schemas.ActiveDraftOutput(status="not_found", draft_id=payload.draft_id)
    assessment = assess_risk(order.items, order.baseline_source)
    risks = {item.product_id: item for item in assessment.items}
    items = []
    for line in order.items:
        risk = risks.get(line.product_id)
        items.append(
            schemas.DraftItemOut(
                product_id=line.product_id,
                name=line.product_name,
                quantity=line.quantity,
                baseline_quantity=line.baseline_quantity,
                unit_price=line.unit_price,
                ratio_pct=round(line.quantity / line.baseline_quantity * 100, 1)
                if line.baseline_quantity
                else None,
                risk_type=risk.risk_type if risk else None,
                risk_message=risk.message if risk else None,
            )
        )
    return schemas.ActiveDraftOutput(
        status="ok",
        draft_id=order.id,
        order_status=order.status,
        editable=order.status in _EDITABLE,
        version=order.version,
        risk_checked_version=order.risk_checked_version,
        baseline_source=order.baseline_source,
        option_label=order.option_label,
        items=items,
        total_quantity=order.total_quantity,
        total_amount=order.total_amount,
        risk=schemas.DraftRisk(
            level=assessment.level, summary=assessment.summary, risky_count=len(risks)
        ),
    )


@dataclass
class _ProposedLine:
    product_id: str
    product_name: str
    quantity: int
    baseline_quantity: int


def _patch_risk(assessment: RiskAssessment) -> schemas.PatchRisk:
    return schemas.PatchRisk(
        level=assessment.level,
        summary=assessment.summary,
        items=[
            schemas.PatchRiskItem(
                product_id=r.product_id,
                name=r.product_name,
                quantity=r.quantity,
                expected_quantity=r.expected_quantity,
                risk_type=r.risk_type,
                message=r.message,
            )
            for r in assessment.items
        ],
    )


def _apply_operation(
    line: _ProposedLine, op: schemas.PatchOperation, manual: bool, notes: list[str]
) -> None:
    if op.op == "clamp_safe":
        if manual and line.baseline_quantity == 0:
            notes.append(
                f"{line.product_name}{josa(line.product_name, '은', '는')} 직접 입력한 기준 수량이 0개라 건너뛰었습니다."
            )
            return
        baseline = line.baseline_quantity if manual else max(line.baseline_quantity, 1)
        minimum = math.ceil(SHORTAGE_RATIO * baseline)
        if minimum > MAX_ITEM_QUANTITY:
            notes.append(f"{line.product_name}의 안전 범위가 품목 수량 한도를 넘어 건너뛰었습니다.")
            return
        maximum = math.floor(WASTE_RATIO * baseline)
        quantity = max(minimum, min(maximum, line.quantity))
    elif op.op == "exclude":
        quantity = 0
    else:
        assert op.quantity is not None
        quantity = op.quantity if op.op == "set" else line.quantity + op.quantity
    line.quantity = min(MAX_ITEM_QUANTITY, max(0, quantity))
    if line.quantity != quantity:
        notes.append(
            f"{line.product_name} 수량을 허용 범위에 맞춰 {line.quantity:,}개로 조정했습니다."
        )


async def propose_draft_patch(
    context: ToolContext, payload: schemas.ProposeDraftPatchInput
) -> schemas.ProposeDraftPatchOutput:
    result = schemas.ProposeDraftPatchOutput(
        status="draft_not_found",
        draft_id=payload.draft_id,
        expected_version=payload.expected_version,
    )
    order = await catalog.get_order_for_store(context.session, payload.draft_id, context.store_id)
    if order is None:
        result.message = "이 점포의 주문 초안을 찾을 수 없습니다."
        return result
    result.current_version = order.version
    result.order_status = order.status
    result.baseline_source = order.baseline_source
    if order.status not in _EDITABLE:
        result.status = "not_editable"
        result.message = "확정된 주문은 수정할 수 없습니다."
        return result
    if order.version != payload.expected_version:
        result.status = "version_conflict"
        result.message = "초안 버전이 변경되어 최신 초안을 확인해야 합니다."
        return result

    lines = {
        line.product_id: _ProposedLine(
            line.product_id, line.product_name, line.quantity, line.baseline_quantity
        )
        for line in order.items
    }
    missing = {
        op.product_id
        for op in payload.operations
        if op.product_id is not None and op.product_id not in lines
    }
    names = await catalog.product_names_by_id(context.session, missing) if missing else {}
    for op in payload.operations:
        if op.product_id in missing:
            name = names.get(op.product_id, op.product_id)
            result.notes.append(f"{name}{josa(name, '은', '는')} 이 초안에 없어 건너뛰었습니다.")
            continue
        targets = lines.values() if op.product_id is None else [lines[op.product_id]]
        for line in targets:
            _apply_operation(line, op, order.baseline_source == "manual", result.notes)

    result.risk_before = _patch_risk(assess_risk(order.items, order.baseline_source))
    result.risk_after = _patch_risk(assess_risk(list(lines.values()), order.baseline_source))
    before_types = {r.product_id: r.risk_type for r in result.risk_before.items}
    after_types = {r.product_id: r.risk_type for r in result.risk_after.items}
    for item in order.items:
        after = lines[item.product_id].quantity
        delta = after - item.quantity
        result.before_total_quantity += item.quantity
        result.before_total_amount += item.quantity * item.unit_price
        if delta:
            result.changes.append(
                schemas.PatchChange(
                    product_id=item.product_id,
                    name=item.product_name,
                    before=item.quantity,
                    after=after,
                    delta=delta,
                    baseline_quantity=item.baseline_quantity,
                    unit_price=item.unit_price,
                    amount_delta=delta * item.unit_price,
                    risk_before=before_types.get(item.product_id),
                    risk_after=after_types.get(item.product_id),
                )
            )
    result.unchanged_count = len(lines) - len(result.changes)
    result.quantity_delta = sum(c.delta for c in result.changes)
    result.amount_delta = sum(c.amount_delta for c in result.changes)
    result.after_total_quantity = result.before_total_quantity + result.quantity_delta
    result.after_total_amount = result.before_total_amount + result.amount_delta
    if not result.changes:
        result.status = "no_change"
        result.message = "변경할 수량이 없습니다."
        return result
    result.status = "ok"
    result.action = {
        "type": "apply_draft_patch",
        "label": "이 변경 적용",
        **result.model_dump(
            include={
                "draft_id",
                "expected_version",
                "before_total_quantity",
                "after_total_quantity",
                "quantity_delta",
                "before_total_amount",
                "after_total_amount",
                "amount_delta",
            }
        ),
        "quantities": {c.product_id: c.after for c in result.changes},
        "changes": [
            c.model_dump(include={"product_id", "name", "before", "after", "delta"})
            for c in result.changes
        ],
        "risk_before": result.risk_before.model_dump(include={"level", "summary"}),
        "risk_after": {
            "level": result.risk_after.level,
            "summary": result.risk_after.summary,
            "items": [
                r.model_dump(include={"name", "risk_type", "message"})
                for r in result.risk_after.items
            ],
        },
    }
    return result
