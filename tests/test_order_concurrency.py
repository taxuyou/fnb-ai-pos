"""Interleave independent order transactions immediately before their conditional updates."""

from __future__ import annotations

import pytest
from sqlalchemy import Update, event, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order
from app.workflows.confirm_guard import DuplicateConfirmGuard
from app.workflows.order_approval import OrderApprovalService
from tests.conftest import OWNER, STORE


def before_next_order_update(monkeypatch, write):
    """Run a second session's write after the first has read and prepared its change."""
    execute = AsyncSession.execute

    async def interleave(session, statement, *args, **kwargs):
        if isinstance(statement, Update) and statement.table.name == "orders":
            monkeypatch.setattr(AsyncSession, "execute", execute)
            await write()
        return await execute(session, statement, *args, **kwargs)

    monkeypatch.setattr(AsyncSession, "execute", interleave)


@pytest.fixture
async def draft(approval):
    return await approval.create_draft(store_id=STORE, quantities={"P001": 10}, created_by="owner")


async def test_race_edit_after_confirm(client, approval, draft, monkeypatch):
    checked, _ = await approval.check_risk(draft.id)

    async def confirm_first():
        outcome = await approval.confirm(draft.id, confirmed_by="owner")
        assert outcome.result == "CONFIRMED"

    before_next_order_update(monkeypatch, confirm_first)
    response = await client.patch(
        f"/api/v1/orders/draft/{draft.id}", headers=OWNER, json={"quantities": {"P001": 99}}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "order_version_conflict"
    saved = await approval.get(draft.id)
    assert (saved.status, saved.version, saved.risk_checked_version) == (
        "CONFIRMED",
        checked.version + 1,
        checked.version,
    )
    assert (saved.items[0].quantity, saved.total_quantity, saved.total_amount) == (
        10,
        10,
        draft.total_amount,
    )


@pytest.mark.parametrize("body", [None, {"quantities": {"P001": 12}}])
async def test_race_stale_risk(client, approval, draft, monkeypatch, body):
    async def edit_first():
        await approval.update_quantities(draft.id, {"P001": 50})

    before_next_order_update(monkeypatch, edit_first)
    response = await client.post(f"/api/v1/orders/draft/{draft.id}/risk", headers=OWNER, json=body)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "order_version_conflict"
    saved = await approval.get(draft.id)
    assert (saved.status, saved.version, saved.risk_checked_version) == (
        "DRAFT",
        draft.version + 1,
        None,
    )
    assert (saved.items[0].quantity, saved.total_quantity, saved.risk_level) == (50, 50, None)
    unreviewed = await client.post(
        "/api/v1/orders/confirm", headers=OWNER, json={"draft_order_id": draft.id}
    )
    assert unreviewed.status_code == 409
    assert unreviewed.json()["detail"]["code"] == "risk_check_required"
    checked, risk = await approval.check_risk(draft.id)
    assert checked.risk_checked_version == checked.version
    assert risk.items[0].risk_type == "WASTE"
    assert (await approval.confirm(draft.id, confirmed_by="owner")).result == "CONFIRMED"


@pytest.mark.parametrize(
    ("winner", "code"),
    [
        ("confirm", "already_confirmed"),
        ("edit", "risk_check_required"),
        ("check", "order_version_conflict"),
        ("invalidate_risk", "risk_check_required"),
    ],
)
async def test_confirm_conflict_uses_the_latest_order(
    app, client, approval, draft, monkeypatch, winner, code
):
    checked, _ = await approval.check_risk(draft.id)

    async def write_first():
        if winner == "confirm":
            # A separate service has its own in-memory guard, like another process.
            other = OrderApprovalService(app.state.session_factory, DuplicateConfirmGuard())
            assert (await other.confirm(draft.id, confirmed_by="second")).result == "CONFIRMED"
        elif winner == "edit":
            await approval.update_quantities(draft.id, {"P001": 15})
        elif winner == "check":
            await approval.check_risk(draft.id, {"P001": 15})
        else:
            # Exercise the risk-version predicate independently of the order version.
            async with app.state.session_factory() as session:
                await session.execute(
                    update(Order).where(Order.id == draft.id).values(risk_checked_version=None)
                )
                await session.commit()

    before_next_order_update(monkeypatch, write_first)
    response = await client.post(
        "/api/v1/orders/confirm", headers=OWNER, json={"draft_order_id": draft.id}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == code
    assert approval.guard.lookup(approval.fingerprint_of(checked)) is None


@pytest.mark.parametrize("operation", ["update_quantities", "check_risk"])
async def test_item_write_failure_rolls_back_the_preceding_order_update(
    app, approval, draft, operation
):
    writes = []

    def fail_item_update(connection, statement, multiparams, params, execution_options):
        if isinstance(statement, Update):
            writes.append(statement.table.name)
            if statement.table.name == "order_items":
                raise RuntimeError("item update failed")

    engine = app.state.engine.sync_engine
    event.listen(engine, "before_execute", fail_item_update)
    try:
        with pytest.raises(RuntimeError, match="item update failed"):
            await getattr(approval, operation)(draft.id, {"P001": 30})
    finally:
        event.remove(engine, "before_execute", fail_item_update)
    assert writes == ["orders", "order_items"]
    saved = await approval.get(draft.id)
    assert (saved.status, saved.version, saved.risk_checked_version) == (
        "DRAFT",
        draft.version,
        None,
    )
    assert (saved.total_quantity, saved.total_amount, saved.items[0].quantity) == (
        draft.total_quantity,
        draft.total_amount,
        draft.items[0].quantity,
    )
