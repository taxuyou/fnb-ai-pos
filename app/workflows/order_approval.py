"""Order approval workflow.

A recommendation never becomes an order by itself. It has to pass through
a draft that a person reviews:

    DRAFT --check risk--> RISK_CHECKED --confirm--> CONFIRMED
      ^                        |
      +------edit quantity-----+

* Editing a quantity always returns the draft to DRAFT, so a confirmation
  can never rest on a risk check made for different quantities.
* Only RISK_CHECKED can be confirmed. CONFIRMED is final.
* The status change is a conditional UPDATE (``WHERE status = 'RISK_CHECKED'``),
  so two requests cannot both confirm the same draft.
* A 30-second duplicate guard additionally rejects the same plan submitted
  twice (see ``confirm_guard``). It is released if the save fails.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from uuid import uuid4

from sqlalchemy import select, update

from app.db.models import Order, OrderItem, OrderStatus, Product, Store, utcnow
from app.db.session import SessionFactory
from app.workflows.confirm_guard import DuplicateConfirmGuard, GuardHit, make_confirm_fingerprint

SHORTAGE_RATIO = 0.8  # below 80% of the baseline quantity -> stock-out risk
WASTE_RATIO = 1.3  # above 130% of the baseline quantity -> waste risk

ALLOWED_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.DRAFT: frozenset({OrderStatus.DRAFT, OrderStatus.RISK_CHECKED}),
    OrderStatus.RISK_CHECKED: frozenset(
        {OrderStatus.DRAFT, OrderStatus.RISK_CHECKED, OrderStatus.CONFIRMED}
    ),
    OrderStatus.CONFIRMED: frozenset(),
}


# ── risk assessment (pure) ───────────────────────────────────────────────


@dataclass(frozen=True)
class RiskItem:
    product_id: str
    product_name: str
    quantity: int
    expected_quantity: int
    risk_type: str  # SHORTAGE | WASTE
    message: str


@dataclass(frozen=True)
class RiskAssessment:
    level: str  # LOW | MEDIUM | HIGH
    summary: str
    items: list[RiskItem] = field(default_factory=list)


def assess_risk(lines: Sequence[OrderItem]) -> RiskAssessment:
    """Compare each quantity with the quantity the draft started from."""

    risky: list[RiskItem] = []
    for line in lines:
        expected = max(line.baseline_quantity, 1)
        if line.quantity < expected * SHORTAGE_RATIO:
            risky.append(
                RiskItem(
                    line.product_id,
                    line.product_name,
                    line.quantity,
                    expected,
                    "SHORTAGE",
                    "예상 수요의 80% 미만이라 품절 위험이 있습니다.",
                )
            )
        elif line.quantity > expected * WASTE_RATIO:
            risky.append(
                RiskItem(
                    line.product_id,
                    line.product_name,
                    line.quantity,
                    expected,
                    "WASTE",
                    "예상 수요의 130% 초과라 폐기 위험이 있습니다.",
                )
            )

    if any(item.risk_type == "SHORTAGE" for item in risky):
        level = "HIGH"
    elif risky:
        level = "MEDIUM"
    else:
        level = "LOW"
    summary = (
        f"위험 {len(risky)}건이 감지되었습니다."
        if risky
        else "현재 수량은 예상 수요 범위 안입니다."
    )
    return RiskAssessment(level=level, summary=summary, items=risky)


# ── errors ───────────────────────────────────────────────────────────────


class WorkflowError(Exception):
    """A request the workflow refuses. ``code`` is stable for clients."""

    status_code = 400
    code = "workflow_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code


class NotFound(WorkflowError):
    status_code = 404
    code = "not_found"


class InvalidItems(WorkflowError):
    status_code = 422
    code = "invalid_items"


class InvalidTransition(WorkflowError):
    status_code = 409
    code = "invalid_transition"


class SaveFailed(WorkflowError):
    status_code = 503
    code = "save_failed"


# ── service ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ConfirmOutcome:
    """Result of a confirm request: saved now, or a duplicate of a recent one."""

    result: str  # CONFIRMED | DUPLICATE
    order: Order
    guard: GuardHit | None
    original_order_id: str | None = None


class OrderApprovalService:
    """Create drafts, re-check risk after edits, and confirm exactly once."""

    def __init__(
        self,
        session_factory: SessionFactory,
        guard: DuplicateConfirmGuard,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._session_factory = session_factory
        self.guard = guard
        self._now = now

    async def create_draft(
        self,
        *,
        store_id: str,
        quantities: Mapping[str, int],
        created_by: str,
        option_id: str | None = None,
        option_label: str | None = None,
    ) -> Order:
        """Save a new draft. Names and prices come from the product table."""

        if not quantities:
            raise InvalidItems("주문 품목이 비어 있습니다.", code="empty_items")
        self._validate_quantities(quantities)

        async with self._session_factory() as session:
            if await session.get(Store, store_id) is None:
                raise NotFound("점포를 찾을 수 없습니다.", code="store_not_found")
            products = await self._load_orderable_products(session, list(quantities))
            now = self._now()
            order = Order(
                id=str(uuid4()),
                store_id=store_id,
                option_id=option_id,
                option_label=option_label,
                status=OrderStatus.DRAFT.value,
                created_by=created_by,
                created_at=now,
                updated_at=now,
            )
            order.items = [
                OrderItem(
                    product_id=product_id,
                    product_name=products[product_id].name,
                    quantity=quantity,
                    baseline_quantity=quantity,
                    unit_price=products[product_id].unit_price,
                )
                for product_id, quantity in sorted(quantities.items())
            ]
            self._recalculate_totals(order)
            session.add(order)
            await session.commit()
            return order

    async def get(self, order_id: str) -> Order:
        async with self._session_factory() as session:
            return await self._require(session, order_id)

    async def list_recent(self, store_id: str, limit: int = 20) -> list[Order]:
        async with self._session_factory() as session:
            statement = (
                select(Order)
                .where(Order.store_id == store_id)
                .order_by(Order.created_at.desc(), Order.id)
                .limit(limit)
            )
            return list((await session.scalars(statement)).all())

    async def update_quantities(self, order_id: str, quantities: Mapping[str, int]) -> Order:
        """Edit quantities. The draft goes back to DRAFT: the risk check is stale."""

        async with self._session_factory() as session:
            order = await self._require(session, order_id)
            self._ensure_transition(order, OrderStatus.DRAFT)
            self._apply_quantities(order, quantities)
            order.status = OrderStatus.DRAFT.value
            order.risk_level = None
            order.risk_summary = None
            order.risk_checked_at = None
            order.updated_at = self._now()
            await session.commit()
            return order

    async def check_risk(
        self, order_id: str, quantities: Mapping[str, int] | None = None
    ) -> tuple[Order, RiskAssessment]:
        """Optionally edit quantities, then assess risk and move to RISK_CHECKED."""

        async with self._session_factory() as session:
            order = await self._require(session, order_id)
            self._ensure_transition(order, OrderStatus.RISK_CHECKED)
            if quantities:
                self._apply_quantities(order, quantities)
            assessment = assess_risk(order.items)
            now = self._now()
            order.status = OrderStatus.RISK_CHECKED.value
            order.risk_level = assessment.level
            order.risk_summary = assessment.summary
            order.risk_checked_at = now
            order.updated_at = now
            await session.commit()
            return order, assessment

    async def confirm(
        self, order_id: str, *, confirmed_by: str, simulate_save_failure: bool = False
    ) -> ConfirmOutcome:
        """Confirm a risk-checked draft exactly once.

        ``simulate_save_failure`` makes the write fail after the UPDATE and
        before the commit. It exists for the demo and the tests, to show that
        a failed save rolls back and does not block the retry.
        """

        async with self._session_factory() as session:
            order = await self._require(session, order_id)
            fingerprint = self.fingerprint_of(order)

            hit = self.guard.lookup(fingerprint)
            if hit is not None:
                return ConfirmOutcome("DUPLICATE", order, hit, original_order_id=hit.reference)

            if order.status == OrderStatus.CONFIRMED.value:
                raise InvalidTransition("이미 확정된 주문입니다.", code="already_confirmed")
            if order.status != OrderStatus.RISK_CHECKED.value:
                raise InvalidTransition(
                    "수량을 수정한 뒤에는 위험 재계산을 거쳐야 확정할 수 있습니다.",
                    code="risk_check_required",
                )
            if order.total_quantity <= 0:
                raise InvalidTransition("수량이 0인 주문은 확정할 수 없습니다.", code="empty_order")

            if not self.guard.reserve(fingerprint):
                hit = self.guard.lookup(fingerprint)
                return ConfirmOutcome(
                    "DUPLICATE", order, hit, original_order_id=hit.reference if hit else None
                )

            try:
                now = self._now()
                result = await session.execute(
                    update(Order)
                    .where(Order.id == order_id, Order.status == OrderStatus.RISK_CHECKED.value)
                    .values(
                        status=OrderStatus.CONFIRMED.value,
                        confirmed_by=confirmed_by,
                        confirmed_at=now,
                        updated_at=now,
                    )
                    .execution_options(synchronize_session=False)
                )
                if result.rowcount != 1:
                    raise InvalidTransition("이미 확정된 주문입니다.", code="already_confirmed")
                if simulate_save_failure:
                    raise SaveFailed(
                        "저장 중 오류가 발생했습니다(시연용 강제 실패). 다시 시도하세요."
                    )
                await session.commit()
            except BaseException:
                await session.rollback()
                self.guard.release(fingerprint)
                raise

            self.guard.commit(fingerprint, order.id)
            await session.refresh(order)
            return ConfirmOutcome("CONFIRMED", order, self.guard.lookup(fingerprint))

    @staticmethod
    def fingerprint_of(order: Order) -> str:
        return make_confirm_fingerprint(
            order.store_id, [(item.product_id, item.quantity) for item in order.items]
        )

    # ── helpers ──────────────────────────────────────────────────────────

    @staticmethod
    async def _require(session, order_id: str) -> Order:
        order = await session.get(Order, order_id)
        if order is None:
            raise NotFound("주문 초안을 찾을 수 없습니다.", code="draft_not_found")
        return order

    @staticmethod
    def _ensure_transition(order: Order, target: OrderStatus) -> None:
        current = OrderStatus(order.status)
        if target in ALLOWED_TRANSITIONS[current]:
            return
        if current is OrderStatus.CONFIRMED:
            raise InvalidTransition(
                "확정된 주문은 수정하거나 다시 계산할 수 없습니다.", code="already_confirmed"
            )
        raise InvalidTransition(f"{current.value} 상태에서는 {target.value}(으)로 갈 수 없습니다.")

    @staticmethod
    def _validate_quantities(quantities: Mapping[str, int]) -> None:
        for product_id, quantity in quantities.items():
            if quantity < 0:
                raise InvalidItems(
                    f"수량은 0 이상이어야 합니다: {product_id}", code="negative_quantity"
                )

    def _apply_quantities(self, order: Order, quantities: Mapping[str, int]) -> None:
        self._validate_quantities(quantities)
        lines = {item.product_id: item for item in order.items}
        unknown = sorted(set(quantities) - set(lines))
        if unknown:
            raise InvalidItems(
                f"초안에 없는 품목입니다: {', '.join(unknown)}", code="unknown_product"
            )
        for product_id, quantity in quantities.items():
            lines[product_id].quantity = quantity
        self._recalculate_totals(order)

    @staticmethod
    def _recalculate_totals(order: Order) -> None:
        order.total_quantity = sum(item.quantity for item in order.items)
        order.total_amount = sum(item.quantity * item.unit_price for item in order.items)

    @staticmethod
    async def _load_orderable_products(session, product_ids: list[str]) -> dict[str, Product]:
        rows = await session.scalars(select(Product).where(Product.id.in_(product_ids)))
        products = {product.id: product for product in rows}
        missing = sorted(set(product_ids) - set(products))
        if missing:
            raise InvalidItems(
                f"존재하지 않는 품목입니다: {', '.join(missing)}", code="unknown_product"
            )
        not_orderable = sorted(pid for pid, product in products.items() if not product.is_orderable)
        if not_orderable:
            raise InvalidItems(
                f"발주 대상이 아닌 품목입니다: {', '.join(not_orderable)}", code="not_orderable"
            )
        return products
