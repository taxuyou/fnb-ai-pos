"""Order approval workflow: risk thresholds, state transitions, confirm-once."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OrderItem
from app.workflows.order_approval import (
    InvalidItems,
    InvalidTransition,
    NotFound,
    SaveFailed,
    assess_risk,
)
from tests.conftest import STORE

PLAN = {"P001": 100, "P002": 50}


def line(quantity: int, baseline: int, product_id: str = "P001") -> OrderItem:
    return OrderItem(
        product_id=product_id,
        product_name=product_id,
        quantity=quantity,
        baseline_quantity=baseline,
        unit_price=1000,
    )


# ── risk thresholds (pure) ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("quantity", "risk_type", "level"),
    [
        (79, "SHORTAGE", "HIGH"),  # below 80%
        (80, None, "LOW"),  # exactly 80% is not a shortage
        (100, None, "LOW"),
        (130, None, "LOW"),  # exactly 130% is not waste
        (131, "WASTE", "MEDIUM"),  # above 130%
        (0, "SHORTAGE", "HIGH"),
    ],
)
def test_risk_boundaries_against_a_baseline_of_100(quantity, risk_type, level):
    assessment = assess_risk([line(quantity, 100)])
    assert assessment.level == level
    assert [item.risk_type for item in assessment.items] == ([risk_type] if risk_type else [])


def test_a_shortage_outranks_waste():
    assessment = assess_risk([line(200, 100, "P001"), line(10, 100, "P002")])
    assert assessment.level == "HIGH"
    assert {item.risk_type for item in assessment.items} == {"WASTE", "SHORTAGE"}
    assert assessment.summary == "위험 2건이 감지되었습니다."


def test_risk_messages_state_the_thresholds():
    shortage = assess_risk([line(10, 100)]).items[0]
    waste = assess_risk([line(200, 100)]).items[0]
    assert "80% 미만" in shortage.message
    assert "130% 초과" in waste.message
    assert shortage.expected_quantity == 100


def test_a_zero_baseline_is_treated_as_one():
    assert assess_risk([line(1, 0)]).level == "LOW"
    assert assess_risk([line(2, 0)]).items[0].risk_type == "WASTE"


# ── drafts ───────────────────────────────────────────────────────────────


async def test_a_new_draft_starts_in_draft_with_names_and_prices_from_the_catalog(approval):
    order = await approval.create_draft(store_id=STORE, quantities=PLAN, created_by="owner-1")
    assert order.status == "DRAFT"
    assert (order.baseline_source, order.version, order.risk_checked_version) == ("manual", 1, None)
    assert order.risk_level is None
    assert [(item.product_id, item.quantity, item.baseline_quantity) for item in order.items] == [
        ("P001", 100, 100),
        ("P002", 50, 50),
    ]
    assert order.items[0].product_name == "모닝빵"
    assert order.total_quantity == 150
    assert order.total_amount == 100 * 1800 + 50 * 2000


@pytest.mark.parametrize(
    ("quantities", "code"),
    [
        ({}, "empty_items"),
        ({"P999": 1}, "unknown_product"),
        ({"P010": 1}, "not_orderable"),  # a drink made in store, not ordered
        ({"P001": -1}, "negative_quantity"),
        ({"P001": 10_001}, "quantity_too_large"),
    ],
)
async def test_invalid_draft_items_are_rejected(approval, quantities, code):
    with pytest.raises(InvalidItems) as error:
        await approval.create_draft(store_id=STORE, quantities=quantities, created_by="u")
    assert error.value.code == code


async def test_an_unknown_store_is_rejected(approval):
    with pytest.raises(NotFound) as error:
        await approval.create_draft(store_id="S999", quantities=PLAN, created_by="u")
    assert error.value.code == "store_not_found"


async def test_an_unknown_draft_is_not_found(approval):
    with pytest.raises(NotFound):
        await approval.get("no-such-draft")


# ── transitions ──────────────────────────────────────────────────────────


async def risk_checked(approval, quantities=None):
    order = await approval.create_draft(
        store_id=STORE, quantities=quantities or PLAN, created_by="owner-1"
    )
    order, _assessment = await approval.check_risk(order.id)
    return order


async def test_risk_check_moves_the_draft_to_risk_checked(approval):
    order = await approval.create_draft(store_id=STORE, quantities=PLAN, created_by="u")
    order, assessment = await approval.check_risk(order.id)
    assert order.status == "RISK_CHECKED"
    assert (order.risk_level, assessment.level) == ("LOW", "LOW")
    assert order.version == order.risk_checked_version == 2
    assert order.risk_checked_at is not None


async def test_risk_check_can_apply_an_edit_and_flags_it(approval):
    order = await approval.create_draft(store_id=STORE, quantities=PLAN, created_by="u")
    order, assessment = await approval.check_risk(order.id, {"P001": 70, "P002": 70})
    assert order.status == "RISK_CHECKED"
    assert assessment.level == "HIGH"
    assert {item.product_id: item.risk_type for item in assessment.items} == {
        "P001": "SHORTAGE",
        "P002": "WASTE",
    }
    # The baseline stays at the quantity the draft started from.
    assert [item.baseline_quantity for item in order.items] == [100, 50]


async def test_editing_returns_the_draft_to_draft_and_clears_the_risk_check(approval):
    order = await risk_checked(approval)
    edited = await approval.update_quantities(order.id, {"P001": 90})
    assert edited.status == "DRAFT"
    assert (edited.risk_level, edited.risk_summary, edited.risk_checked_at) == (None, None, None)
    assert edited.total_quantity == 140
    assert edited.version == order.version + 1
    assert edited.risk_checked_version is None


async def test_a_draft_cannot_be_confirmed_without_a_risk_check(approval):
    order = await approval.create_draft(store_id=STORE, quantities=PLAN, created_by="u")
    with pytest.raises(InvalidTransition) as error:
        await approval.confirm(order.id, confirmed_by="u")
    assert error.value.code == "risk_check_required"


async def test_an_edit_after_the_risk_check_requires_a_new_risk_check(approval):
    order = await risk_checked(approval)
    await approval.update_quantities(order.id, {"P001": 90})
    with pytest.raises(InvalidTransition) as error:
        await approval.confirm(order.id, confirmed_by="u")
    assert error.value.code == "risk_check_required"
    await approval.check_risk(order.id)
    assert (await approval.confirm(order.id, confirmed_by="u")).result == "CONFIRMED"


async def test_editing_a_product_that_is_not_in_the_draft_is_rejected(approval):
    order = await risk_checked(approval)
    with pytest.raises(InvalidItems) as error:
        await approval.update_quantities(order.id, {"P005": 3})
    assert error.value.code == "unknown_product"
    assert (await approval.get(order.id)).status == "RISK_CHECKED"


async def test_an_order_with_no_quantity_cannot_be_confirmed(approval):
    order = await approval.create_draft(store_id=STORE, quantities=PLAN, created_by="u")
    await approval.check_risk(order.id, {"P001": 0, "P002": 0})
    with pytest.raises(InvalidTransition) as error:
        await approval.confirm(order.id, confirmed_by="u")
    assert error.value.code == "empty_order"


# ── confirm ──────────────────────────────────────────────────────────────


async def test_confirm_saves_the_order(approval):
    order = await risk_checked(approval)
    outcome = await approval.confirm(order.id, confirmed_by="owner-1")
    assert outcome.result == "CONFIRMED"
    saved = await approval.get(order.id)
    assert saved.status == "CONFIRMED"
    assert saved.confirmed_by == "owner-1"
    assert saved.confirmed_at is not None
    assert (saved.version, saved.risk_checked_version) == (3, 2)


async def test_a_confirmed_order_is_final(approval, clock):
    order = await risk_checked(approval)
    await approval.confirm(order.id, confirmed_by="u")
    clock.advance(30.001)  # outside the duplicate window: the status alone must refuse
    with pytest.raises(InvalidTransition) as error:
        await approval.update_quantities(order.id, {"P001": 1})
    assert error.value.code == "already_confirmed"
    with pytest.raises(InvalidTransition):
        await approval.check_risk(order.id)
    with pytest.raises(InvalidTransition) as error:
        await approval.confirm(order.id, confirmed_by="u")
    assert error.value.code == "already_confirmed"


# ── duplicate confirmation ───────────────────────────────────────────────


async def test_confirming_the_same_draft_again_within_30s_is_a_duplicate(approval, clock):
    order = await risk_checked(approval)
    first = await approval.confirm(order.id, confirmed_by="u")
    clock.advance(1.0)
    second = await approval.confirm(order.id, confirmed_by="u")
    assert (first.result, second.result) == ("CONFIRMED", "DUPLICATE")
    assert second.original_order_id == order.id
    assert second.guard.remaining_seconds == 29.0


async def test_the_same_plan_in_a_second_draft_within_30s_is_not_saved_twice(approval, clock):
    first = await risk_checked(approval)
    await approval.confirm(first.id, confirmed_by="u")

    second = await risk_checked(approval)  # same store, same products, same quantities
    clock.advance(29.0)
    outcome = await approval.confirm(second.id, confirmed_by="u")
    assert outcome.result == "DUPLICATE"
    assert outcome.original_order_id == first.id
    assert (await approval.get(second.id)).status == "RISK_CHECKED"

    clock.advance(1.0)  # the completed entry expires exactly at the TTL
    assert (await approval.confirm(second.id, confirmed_by="u")).result == "CONFIRMED"


async def test_a_plan_with_a_changed_quantity_is_not_a_duplicate(approval):
    first = await risk_checked(approval)
    await approval.confirm(first.id, confirmed_by="u")
    changed = await risk_checked(approval, {"P001": 101, "P002": 50})
    assert (await approval.confirm(changed.id, confirmed_by="u")).result == "CONFIRMED"


async def test_the_same_plan_for_another_store_is_not_a_duplicate(approval):
    first = await risk_checked(approval)
    await approval.confirm(first.id, confirmed_by="u")
    other = await approval.create_draft(store_id="S002", quantities=PLAN, created_by="u")
    await approval.check_risk(other.id)
    assert (await approval.confirm(other.id, confirmed_by="u")).result == "CONFIRMED"


async def test_a_failed_save_rolls_back_and_does_not_block_the_retry(approval):
    order = await risk_checked(approval)
    fingerprint = approval.fingerprint_of(order)

    with pytest.raises(SaveFailed):
        await approval.confirm(order.id, confirmed_by="u", simulate_save_failure=True)

    assert (await approval.get(order.id)).status == "RISK_CHECKED"  # rolled back
    assert approval.guard.lookup(fingerprint) is None  # released
    retry = await approval.confirm(order.id, confirmed_by="u")
    assert retry.result == "CONFIRMED"


async def test_a_rejected_confirm_leaves_no_guard_entry(approval):
    order = await approval.create_draft(store_id=STORE, quantities=PLAN, created_by="u")
    with pytest.raises(InvalidTransition):
        await approval.confirm(order.id, confirmed_by="u")
    assert len(approval.guard) == 0


async def test_cancellation_during_rollback_releases_the_reservation(approval, monkeypatch):
    order = await risk_checked(approval)

    async def cancelled_rollback(session):
        raise asyncio.CancelledError

    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, "rollback", cancelled_rollback)
        with pytest.raises(asyncio.CancelledError):
            await approval.confirm(order.id, confirmed_by="owner-1", simulate_save_failure=True)

    assert approval.guard.lookup(approval.fingerprint_of(order)) is None
    saved = await approval.get(order.id)
    assert saved.status == "RISK_CHECKED"
    assert saved.version == order.version
    assert (await approval.confirm(order.id, confirmed_by="owner-1")).result == "CONFIRMED"


async def test_two_simultaneous_confirms_save_exactly_one_order(approval):
    order = await risk_checked(approval)
    outcomes = await asyncio.gather(
        approval.confirm(order.id, confirmed_by="a"),
        approval.confirm(order.id, confirmed_by="b"),
    )
    assert sorted(outcome.result for outcome in outcomes) == ["CONFIRMED", "DUPLICATE"]
    assert (await approval.get(order.id)).status == "CONFIRMED"


async def test_without_the_guard_the_order_status_still_blocks_a_second_confirm(approval):
    """The database status is the second line of defence for the same draft."""

    order = await risk_checked(approval)
    await approval.confirm(order.id, confirmed_by="u")
    approval.guard.clear()
    with pytest.raises(InvalidTransition) as error:
        await approval.confirm(order.id, confirmed_by="u")
    assert error.value.code == "already_confirmed"


async def test_stale_patch_preserves_a_current_risk_check(approval):
    order = await risk_checked(approval)
    with pytest.raises(InvalidTransition) as raised:
        await approval.update_quantities(order.id, {"P001": 0}, expected_version=order.version - 1)
    assert raised.value.code == "version_conflict"
    assert raised.value.current_version == order.version
    stored = await approval.get(order.id)
    assert stored.status == "RISK_CHECKED"
    assert stored.risk_checked_version == stored.version == order.version
    assert {item.product_id: item.quantity for item in stored.items} == PLAN
    edited = await approval.update_quantities(
        order.id, {"P001": 0}, expected_version=stored.version
    )
    assert edited.version == stored.version + 1 and edited.risk_checked_version is None
