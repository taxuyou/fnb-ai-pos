"""Order API: recommendations, drafts, risk check, confirmation."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, ValidationError, ValidatorFunctionWrapHandler, WrapValidator
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    Actor,
    get_actor,
    get_approval,
    get_session,
    get_settings,
    require_store,
    require_store_owner,
)
from app.api.formatting import iso
from app.config import Settings
from app.db.models import Order, OrderStatus, Store
from app.workflows.order_approval import (
    MAX_ITEM_QUANTITY,
    ConfirmOutcome,
    ExpectedVersionConflict,
    OrderApprovalService,
    RiskAssessment,
    WorkflowError,
    assess_risk,
)

router = APIRouter(prefix="/api/v1/orders", tags=["orders"])

ALLOWED_ACTIONS = {
    OrderStatus.DRAFT.value: ["edit", "check_risk"],
    OrderStatus.RISK_CHECKED.value: ["edit", "check_risk", "confirm"],
    OrderStatus.CONFIRMED.value: [],
}


def _validate_quantities(value: Any, handler: ValidatorFunctionWrapHandler) -> dict[str, int]:
    """Preserve the original error code for a negative quantity."""
    try:
        return handler(value)
    except ValidationError as error:
        issue = error.errors()[0]
        if issue["type"] == "greater_than_equal":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "negative_quantity",
                    "message": f"수량은 0 이상이어야 합니다: {issue['loc'][0]}",
                },
            ) from error
        if issue["type"] == "less_than_equal":
            raise HTTPException(
                status_code=422,
                detail={
                    "code": "quantity_too_large",
                    "message": (
                        f"품목 수량은 {MAX_ITEM_QUANTITY:,}개 이하여야 합니다: {issue['loc'][0]}"
                    ),
                },
            ) from error
        raise


Quantities = Annotated[
    dict[str, Annotated[int, Field(ge=0, le=MAX_ITEM_QUANTITY)]],
    WrapValidator(_validate_quantities),
]


class DraftCreateRequest(BaseModel):
    store_id: str
    # Either take one of the recommended options...
    option_id: str | None = None
    # ...or what sold on one past day (an agent proposal such as "like last Tuesday")...
    reference_date: date | None = None
    # ...optionally with edited quantities. Quantities alone are a manual plan:
    # there is no recommendation to compare them with.
    quantities: Quantities | None = Field(default=None, max_length=100)


class QuantitiesRequest(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    quantities: Quantities = Field(min_length=1, max_length=100)


class RiskRequest(BaseModel):
    quantities: Quantities | None = Field(default=None, max_length=100)


class ConfirmRequest(BaseModel):
    draft_order_id: str


def _workflow_http_error(error: WorkflowError) -> HTTPException:
    detail: dict[str, Any] = {"code": error.code, "message": error.message}
    if isinstance(error, ExpectedVersionConflict):
        detail["current_version"] = error.current_version
    return HTTPException(status_code=error.status_code, detail=detail)


def order_view(
    order: Order, approval: OrderApprovalService, risk: RiskAssessment | None = None
) -> dict[str, Any]:
    """Serialize an order together with its workflow state."""

    if risk is None and order.status != OrderStatus.DRAFT.value:
        risk = assess_risk(order.items, order.baseline_source)
    fingerprint = approval.fingerprint_of(order)
    hit = approval.guard.lookup(fingerprint)
    return {
        "draft_order_id": order.id,
        "store_id": order.store_id,
        "option_id": order.option_id,
        "option_label": order.option_label,
        "baseline_source": order.baseline_source,
        "version": order.version,
        "status": order.status,
        "total_quantity": order.total_quantity,
        "total_amount": order.total_amount,
        "items": [
            {
                "product_id": item.product_id,
                "product_name": item.product_name,
                "quantity": item.quantity,
                "baseline_quantity": item.baseline_quantity,
                "unit_price": item.unit_price,
            }
            for item in order.items
        ],
        "risk": None
        if risk is None
        else {
            "level": risk.level,
            "summary": risk.summary,
            "items": [
                {
                    "product_id": item.product_id,
                    "product_name": item.product_name,
                    "quantity": item.quantity,
                    "expected_quantity": item.expected_quantity,
                    "risk_type": item.risk_type,
                    "message": item.message,
                }
                for item in risk.items
            ],
        },
        "created_by": order.created_by,
        "created_at": iso(order.created_at),
        "risk_checked_at": iso(order.risk_checked_at),
        "confirmed_by": order.confirmed_by,
        "confirmed_at": iso(order.confirmed_at),
        "workflow": {
            "status": order.status,
            "allowed_actions": ALLOWED_ACTIONS[order.status],
            "duplicate_guard": {
                "ttl_seconds": approval.guard.ttl_seconds,
                "fingerprint": fingerprint,
                "active": hit is not None,
                "remaining_seconds": hit.remaining_seconds if hit else 0.0,
            },
        },
    }


@router.post("/draft", status_code=201)
async def create_draft(
    body: DraftCreateRequest,
    request: Request,
    actor: Actor = Depends(require_store_owner),
    approval: OrderApprovalService = Depends(get_approval),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Create a draft from a recommended option, a reference date, or explicit quantities."""

    await require_store(body.store_id, session)
    if body.option_id is not None and body.reference_date is not None:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "ambiguous_baseline",
                "message": "option_id와 reference_date는 함께 보낼 수 없습니다.",
            },
        )
    order_agent = request.app.state.order_agent
    quantities = body.quantities
    option = None
    if body.option_id is not None:
        option = (await order_agent.build_options(session, body.store_id)).find(body.option_id)
    elif body.reference_date is not None:
        option = await order_agent.option_for_date(session, body.store_id, body.reference_date)
    recommended = body.option_id is not None or body.reference_date is not None
    if recommended and option is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "option_not_found", "message": "추천안을 찾을 수 없습니다."},
        )
    recommendation_quantities = None
    if option is not None:
        recommendation_quantities = {item.product_id: item.quantity for item in option.items}
        if quantities is None:
            quantities = recommendation_quantities
    if not quantities:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "empty_items",
                "message": "option_id, reference_date 또는 quantities가 필요합니다.",
            },
        )
    try:
        order = await approval.create_draft(
            store_id=body.store_id,
            quantities=quantities,
            created_by=actor.user_id,
            option_id=option.option_id if option else None,
            option_label=option.label if option else None,
            recommendation_quantities=recommendation_quantities,
        )
    except WorkflowError as error:
        raise _workflow_http_error(error) from error
    return order_view(order, approval)


@router.get("/draft/{draft_order_id}")
async def get_draft(
    draft_order_id: str,
    _actor: Actor = Depends(get_actor),
    approval: OrderApprovalService = Depends(get_approval),
) -> dict[str, Any]:
    try:
        return order_view(await approval.get(draft_order_id), approval)
    except WorkflowError as error:
        raise _workflow_http_error(error) from error


@router.patch("/draft/{draft_order_id}")
async def edit_draft(
    draft_order_id: str,
    body: QuantitiesRequest,
    _actor: Actor = Depends(require_store_owner),
    approval: OrderApprovalService = Depends(get_approval),
) -> dict[str, Any]:
    """Change quantities. The draft returns to DRAFT and must be risk-checked again."""

    try:
        return order_view(
            await approval.update_quantities(
                draft_order_id, body.quantities, body.expected_version
            ),
            approval,
        )
    except WorkflowError as error:
        raise _workflow_http_error(error) from error


@router.post("/draft/{draft_order_id}/risk")
async def check_risk(
    draft_order_id: str,
    body: RiskRequest | None = None,
    _actor: Actor = Depends(require_store_owner),
    approval: OrderApprovalService = Depends(get_approval),
) -> dict[str, Any]:
    """Recalculate shortage and waste risk; optionally edit quantities first."""

    try:
        order, risk = await approval.check_risk(draft_order_id, body.quantities if body else None)
    except WorkflowError as error:
        raise _workflow_http_error(error) from error
    return order_view(order, approval, risk)


@router.post("/confirm")
async def confirm_order(
    body: ConfirmRequest,
    request: Request,
    actor: Actor = Depends(require_store_owner),
    approval: OrderApprovalService = Depends(get_approval),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    """Confirm a risk-checked draft.

    A repeat of the same plan within the dedup window returns ``DUPLICATE``
    with the remaining seconds instead of saving a second order.
    """

    simulate_failure = (
        settings.demo_tools
        and settings.llm_mode.strip().lower() != "live"
        and request.headers.get("X-Demo-Fault") == "save_error"
    )
    try:
        outcome: ConfirmOutcome = await approval.confirm(
            body.draft_order_id,
            confirmed_by=actor.user_id,
            simulate_save_failure=simulate_failure,
        )
    except WorkflowError as error:
        raise _workflow_http_error(error) from error

    duplicate = outcome.result == "DUPLICATE"
    return {
        "result": outcome.result,
        "message": (
            "이미 처리된 주문안입니다. 중복 확정을 막았습니다."
            if duplicate
            else "주문이 확정되었습니다."
        ),
        "original_order_id": outcome.original_order_id if duplicate else None,
        "retry_after_seconds": outcome.guard.remaining_seconds
        if duplicate and outcome.guard
        else 0.0,
        "order": order_view(outcome.order, approval),
    }


@router.get("/{store_id}/options")
async def get_order_options(
    request: Request,
    store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Three recommended plans: sales on the same weekday 1, 2 and 4 weeks ago."""

    options = await request.app.state.order_agent.build_options(session, store.id)
    return options.as_dict()


@router.get("/{store_id}")
async def list_orders(
    store: Store = Depends(require_store),
    _actor: Actor = Depends(get_actor),
    approval: OrderApprovalService = Depends(get_approval),
) -> dict[str, Any]:
    orders = await approval.list_recent(store.id)
    return {"store_id": store.id, "orders": [order_view(order, approval) for order in orders]}
