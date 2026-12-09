"""Order API over HTTP: the approval flow, duplicate handling, error responses."""

from __future__ import annotations

import pytest
from sqlalchemy import update

from app.db.models import DailyProductSales, Product
from app.workflows.confirm_guard import DuplicateConfirmGuard
from tests.conftest import OWNER, STORE, http_client, running_app


async def new_draft(client, **body) -> dict:
    response = await client.post(
        "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, **body}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def risk_checked_draft(client, quantities=None) -> dict:
    draft = await new_draft(client, quantities=quantities or {"P001": 100, "P002": 50})
    response = await client.post(
        f"/api/v1/orders/draft/{draft['draft_order_id']}/risk", headers=OWNER
    )
    assert response.status_code == 200, response.text
    return response.json()


async def confirm(client, draft_order_id: str, headers=OWNER):
    return await client.post(
        "/api/v1/orders/confirm", headers=headers, json={"draft_order_id": draft_order_id}
    )


# ── recommendation ───────────────────────────────────────────────────────


async def test_options_are_the_same_weekday_one_two_and_four_weeks_back(client):
    body = (await client.get(f"/api/v1/orders/{STORE}/options", headers=OWNER)).json()
    assert body["target_date"] == "2025-03-12"
    assert [(option["option_id"], option["reference_date"]) for option in body["options"]] == [
        ("option_last_week", "2025-03-05"),
        ("option_two_weeks", "2025-02-26"),
        ("option_four_weeks", "2025-02-12"),
    ]
    for option in body["options"]:
        assert option["total_quantity"] == sum(item["quantity"] for item in option["items"])
        assert option["total_amount"] == sum(
            item["quantity"] * item["unit_price"] for item in option["items"]
        )


async def test_the_option_from_the_promotion_week_is_flagged(client):
    body = (await client.get(f"/api/v1/orders/{STORE}/options", headers=OWNER)).json()
    promo = next(o for o in body["options"] if o["option_id"] == "option_two_weeks")
    assert "PROMO_PERIOD" in promo["flags"]
    assert "ABOVE_AVERAGE" in promo["flags"]
    assert promo["deviation_from_avg_pct"] >= 15
    assert any("프로모션" in note for note in promo["notes"])


async def test_options_only_contain_orderable_products(client):
    body = (await client.get(f"/api/v1/orders/{STORE}/options", headers=OWNER)).json()
    product_ids = {item["product_id"] for item in body["options"][0]["items"]}
    assert product_ids.isdisjoint({"P010", "P011", "P012"})  # drinks are made in store


# ── the approval flow ────────────────────────────────────────────────────


async def test_full_flow_option_to_confirmed_order(client):
    draft = await new_draft(client, option_id="option_last_week")
    order_id = draft["draft_order_id"]
    assert draft["status"] == "DRAFT"
    assert draft["option_label"] == "1주 전 같은 요일"
    assert draft["risk"] is None
    assert (draft["baseline_source"], draft["version"]) == ("recommendation", 1)
    assert draft["workflow"]["allowed_actions"] == ["edit", "check_risk"]

    first = draft["items"][0]
    cut = {first["product_id"]: int(first["quantity"] * 0.5)}
    edited = await client.patch(
        f"/api/v1/orders/draft/{order_id}", headers=OWNER, json={"quantities": cut}
    )
    assert edited.status_code == 200
    assert edited.json()["status"] == "DRAFT"

    checked = (await client.post(f"/api/v1/orders/draft/{order_id}/risk", headers=OWNER)).json()
    assert checked["status"] == "RISK_CHECKED"
    assert checked["risk"]["level"] == "HIGH"
    assert checked["risk"]["items"][0]["risk_type"] == "SHORTAGE"
    assert checked["workflow"]["allowed_actions"] == ["edit", "check_risk", "confirm"]

    restored = {first["product_id"]: first["quantity"]}
    rechecked = (
        await client.post(
            f"/api/v1/orders/draft/{order_id}/risk", headers=OWNER, json={"quantities": restored}
        )
    ).json()
    assert rechecked["risk"]["level"] == "LOW"

    confirmed = await confirm(client, order_id)
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["result"] == "CONFIRMED"
    assert body["order"]["status"] == "CONFIRMED"
    assert body["order"]["version"] == 5
    assert body["order"]["confirmed_by"] == "owner-1"
    assert body["order"]["workflow"]["allowed_actions"] == []
    assert body["order"]["workflow"]["duplicate_guard"]["active"] is True

    listed = (await client.get(f"/api/v1/orders/{STORE}", headers=OWNER)).json()["orders"]
    assert order_id in {order["draft_order_id"] for order in listed}


async def test_confirm_without_a_risk_check_is_a_conflict(client):
    draft = await new_draft(client, option_id="option_last_week")
    response = await confirm(client, draft["draft_order_id"])
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "risk_check_required"


async def test_option_baselines_survive_explicit_quantities_and_a_patch(client):
    options = (await client.get(f"/api/v1/orders/{STORE}/options", headers=OWNER)).json()
    option = options["options"][0]
    first, second = option["items"][:2]
    low, high = first["product_id"], second["product_id"]
    original = {low: first["quantity"], high: second["quantity"]}
    quantities = {low: 0, high: original[high] * 2}
    draft = await new_draft(client, option_id=option["option_id"], quantities=quantities)
    path = f"/api/v1/orders/draft/{draft['draft_order_id']}"
    assert draft["baseline_source"] == "recommendation"
    assert {i["product_id"]: i["baseline_quantity"] for i in draft["items"]} == original
    checked = (await client.post(f"{path}/risk", headers=OWNER)).json()
    assert {i["product_id"]: i["risk_type"] for i in checked["risk"]["items"]} == {
        low: "SHORTAGE",
        high: "WASTE",
    }
    edited = (
        await client.patch(path, headers=OWNER, json={"quantities": {low: original[low]}})
    ).json()
    assert edited["version"] == checked["version"] + 1
    stored = (await client.get(path, headers=OWNER)).json()
    assert {i["product_id"]: i["baseline_quantity"] for i in stored["items"]} == original
    assert {i["product_id"]: i["quantity"] for i in stored["items"]} == {
        **quantities,
        low: original[low],
    }


async def test_option_rejects_orderable_items_missing_from_the_recommendation(app, client):
    async with app.state.session_factory() as session:
        await session.execute(
            update(DailyProductSales)
            .where(DailyProductSales.store_id == STORE, DailyProductSales.product_id == "P001")
            .values(sold_qty=0)
        )
        await session.commit()
    response = await client.post(
        "/api/v1/orders/draft",
        headers=OWNER,
        json={"store_id": STORE, "option_id": "option_last_week", "quantities": {"P001": 3}},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "item_not_in_option"


async def test_manual_risk_explains_its_baseline_even_after_reloading(client):
    draft = await new_draft(client, quantities={"P001": 10, "P002": 10, "P003": 0})
    path = f"/api/v1/orders/draft/{draft['draft_order_id']}"
    assert draft["baseline_source"] == "manual"
    checked = (await client.post(f"{path}/risk", headers=OWNER)).json()
    assert checked["risk"]["level"] == "LOW"
    assert "직접 입력" in checked["risk"]["summary"]
    adjusted = (
        await client.post(
            f"{path}/risk", headers=OWNER, json={"quantities": {"P001": 2, "P002": 20, "P003": 1}}
        )
    ).json()
    saved = (await client.get(path, headers=OWNER)).json()
    assert saved["baseline_source"] == "manual"
    assert saved["risk"] == adjusted["risk"]
    assert {i["product_id"]: i["expected_quantity"] for i in saved["risk"]["items"]} == {
        "P001": 10,
        "P002": 10,
        "P003": 0,
    }
    for message in [saved["risk"]["summary"], *(i["message"] for i in saved["risk"]["items"])]:
        assert "직접 입력" in message
        assert "예상 수요" not in message


async def test_confirm_after_an_edit_is_a_conflict_until_rechecked(client):
    draft = await risk_checked_draft(client)
    order_id = draft["draft_order_id"]
    await client.patch(
        f"/api/v1/orders/draft/{order_id}", headers=OWNER, json={"quantities": {"P001": 90}}
    )
    assert (await confirm(client, order_id)).status_code == 409
    await client.post(f"/api/v1/orders/draft/{order_id}/risk", headers=OWNER)
    assert (await confirm(client, order_id)).json()["result"] == "CONFIRMED"


# ── duplicate confirmation ───────────────────────────────────────────────


async def test_immediate_reconfirm_returns_duplicate_with_the_remaining_window(client, clock):
    draft = await risk_checked_draft(client)
    order_id = draft["draft_order_id"]
    assert (await confirm(client, order_id)).json()["result"] == "CONFIRMED"

    clock.advance(4.0)
    again = await confirm(client, order_id)
    assert again.status_code == 200
    body = again.json()
    assert body["result"] == "DUPLICATE"
    assert body["original_order_id"] == order_id
    assert body["retry_after_seconds"] == 26.0
    assert body["order"]["workflow"]["duplicate_guard"]["remaining_seconds"] == 26.0


async def test_the_same_plan_resubmitted_as_a_new_draft_is_a_duplicate(client):
    first = await risk_checked_draft(client)
    await confirm(client, first["draft_order_id"])
    second = await risk_checked_draft(client)
    body = (await confirm(client, second["draft_order_id"])).json()
    assert body["result"] == "DUPLICATE"
    assert body["original_order_id"] == first["draft_order_id"]
    assert body["order"]["status"] == "RISK_CHECKED"  # the second draft was not saved


async def test_an_unchecked_duplicate_must_pass_risk_check_first(client):
    first = await risk_checked_draft(client, {"P001": 10})
    await confirm(client, first["draft_order_id"])
    unchecked = await new_draft(client, quantities={"P001": 10})
    response = await confirm(client, unchecked["draft_order_id"])
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "risk_check_required"


async def test_full_guard_returns_503_and_allows_retry_on_expiry(client, approval, clock):
    approval.guard = DuplicateConfirmGuard(max_entries=1, clock=clock)
    first = await risk_checked_draft(client, {"P001": 10})
    second = await risk_checked_draft(client, {"P001": 11})
    assert (await confirm(client, first["draft_order_id"])).json()["result"] == "CONFIRMED"
    response = await confirm(client, second["draft_order_id"])
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "confirm_guard_full"
    assert (await confirm(client, first["draft_order_id"])).json()["result"] == "DUPLICATE"
    clock.advance(30.0)
    assert (await confirm(client, second["draft_order_id"])).json()["result"] == "CONFIRMED"


async def test_a_changed_quantity_is_accepted_inside_the_window(client):
    first = await risk_checked_draft(client)
    await confirm(client, first["draft_order_id"])
    changed = await risk_checked_draft(client, {"P001": 101, "P002": 50})
    assert (await confirm(client, changed["draft_order_id"])).json()["result"] == "CONFIRMED"


async def test_after_the_window_a_confirmed_draft_answers_conflict(client, clock):
    draft = await risk_checked_draft(client)
    await confirm(client, draft["draft_order_id"])
    clock.advance(30.001)
    response = await confirm(client, draft["draft_order_id"])
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "already_confirmed"


async def test_a_failed_save_answers_503_and_the_retry_succeeds(client):
    draft = await risk_checked_draft(client)
    order_id = draft["draft_order_id"]

    failed = await confirm(client, order_id, headers={**OWNER, "X-Demo-Fault": "save_error"})
    assert failed.status_code == 503
    assert failed.json()["detail"]["code"] == "save_failed"

    current = (await client.get(f"/api/v1/orders/draft/{order_id}", headers=OWNER)).json()
    assert current["status"] == "RISK_CHECKED"
    assert current["workflow"]["duplicate_guard"]["active"] is False

    assert (await confirm(client, order_id)).json()["result"] == "CONFIRMED"


@pytest.mark.parametrize(
    "overrides", [{"DEMO_TOOLS": False}, {"LLM_MODE": "live"}, {"LLM_MODE": " LIVE "}]
)
async def test_the_fault_header_is_ignored_outside_mock_demo_mode(database_url, clock, overrides):
    async with running_app(database_url, clock, **overrides) as app:
        async with http_client(app) as client:
            draft = await risk_checked_draft(client)
            response = await confirm(
                client, draft["draft_order_id"], headers={**OWNER, "X-Demo-Fault": "save_error"}
            )
            assert response.status_code == 200
            assert response.json()["result"] == "CONFIRMED"


# ── error responses ──────────────────────────────────────────────────────


async def test_requests_without_a_role_are_refused(client):
    assert (await client.get(f"/api/v1/orders/{STORE}/options")).status_code == 403
    response = await client.post("/api/v1/orders/confirm", json={"draft_order_id": "x"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "role_required"


async def test_unknown_resources_are_not_found(client):
    assert (await client.get("/api/v1/orders/S999/options", headers=OWNER)).status_code == 404
    assert (await client.get("/api/v1/orders/draft/nope", headers=OWNER)).status_code == 404
    assert (await confirm(client, "nope")).status_code == 404
    response = await client.post(
        "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, "option_id": "option_x"}
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "option_not_found"


async def test_invalid_draft_requests_are_unprocessable(client):
    async def post(body):
        return await client.post("/api/v1/orders/draft", headers=OWNER, json=body)

    assert (await post({"store_id": STORE})).json()["detail"]["code"] == "empty_items"
    for quantities, code in [
        ({"P999": 1}, "unknown_product"),
        ({"P010": 1}, "not_orderable"),
        ({"P001": -5}, "negative_quantity"),
    ]:
        response = await post({"store_id": STORE, "quantities": quantities})
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code
    assert (await post({"store_id": STORE, "quantities": {"P001": "many"}})).status_code == 422


async def test_editing_a_confirmed_order_is_a_conflict(client):
    draft = await risk_checked_draft(client)
    order_id = draft["draft_order_id"]
    await confirm(client, order_id)
    response = await client.patch(
        f"/api/v1/orders/draft/{order_id}", headers=OWNER, json={"quantities": {"P001": 1}}
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "already_confirmed"


async def test_quantity_limit_on_create_edit_and_risk_check(client):
    products = (
        await client.get(f"/api/v1/stores/{STORE}/products?orderable=true", headers=OWNER)
    ).json()["products"]
    draft = await new_draft(client, quantities={p["id"]: 10_000 for p in products})
    assert draft["total_quantity"] == 10_000 * len(products)
    assert draft["total_amount"] == 10_000 * sum(p["unit_price"] for p in products)
    path = f"/api/v1/orders/draft/{draft['draft_order_id']}"
    too_many = {"quantities": {"P001": 10_001}}
    for method, url, body in (
        ("POST", "/api/v1/orders/draft", {"store_id": STORE, **too_many}),
        ("PATCH", path, too_many),
        ("POST", f"{path}/risk", too_many),
    ):
        response = await client.request(method, url, headers=OWNER, json=body)
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "quantity_too_large"
    assert (await client.get(path, headers=OWNER)).json()["version"] == draft["version"]


async def test_total_amount_overflow_is_rejected_before_writing(app, client):
    async with app.state.session_factory() as session:
        await session.execute(
            update(Product).where(Product.id == "P001").values(unit_price=300_000)
        )
        await session.commit()
    draft = await new_draft(client, quantities={"P001": 1})
    path = f"/api/v1/orders/draft/{draft['draft_order_id']}"
    large = {"quantities": {"P001": 10_000}}
    for method, url, body in (
        ("POST", "/api/v1/orders/draft", {"store_id": STORE, **large}),
        ("PATCH", path, large),
        ("POST", f"{path}/risk", large),
    ):
        response = await client.request(method, url, headers=OWNER, json=body)
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "total_too_large"
    saved = (await client.get(path, headers=OWNER)).json()
    assert (saved["version"], saved["total_amount"], saved["items"][0]["quantity"]) == (
        1,
        300_000,
        1,
    )


# ── drafts from a reference date ─────────────────────────────────────────


async def test_a_reference_date_draft_keeps_that_days_sales_as_the_baseline(client):
    """An agent proposal ("like last Tuesday") is a recommendation, not a manual plan."""

    plain = await new_draft(client, reference_date="2025-03-04")
    assert plain["baseline_source"] == "recommendation"
    assert plain["option_id"] == "option_reference"
    assert plain["option_label"] == "2025-03-04 판매 기준"
    sold = {item["product_id"]: item["quantity"] for item in plain["items"]}
    assert all(item["baseline_quantity"] == item["quantity"] for item in plain["items"])

    first = next(iter(sold))
    edited = await new_draft(
        client, reference_date="2025-03-04", quantities={**sold, first: sold[first] * 2}
    )
    lines = {item["product_id"]: item for item in edited["items"]}
    assert lines[first]["quantity"] == sold[first] * 2
    assert lines[first]["baseline_quantity"] == sold[first]

    checked = await client.post(
        f"/api/v1/orders/draft/{edited['draft_order_id']}/risk", headers=OWNER
    )
    risk = checked.json()["risk"]
    assert risk["level"] == "MEDIUM"
    assert [item["risk_type"] for item in risk["items"]] == ["WASTE"]
    assert risk["items"][0]["expected_quantity"] == sold[first]


async def test_a_reference_date_draft_rejects_what_it_cannot_resolve(client):
    async def create(**body):
        return await client.post(
            "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, **body}
        )

    both = await create(option_id="option_last_week", reference_date="2025-03-04")
    assert (both.status_code, both.json()["detail"]["code"]) == (422, "ambiguous_baseline")

    no_sales = await create(reference_date="2024-01-01")
    assert (no_sales.status_code, no_sales.json()["detail"]["code"]) == (404, "option_not_found")

    not_a_date = await create(reference_date="last tuesday")
    assert not_a_date.status_code == 422

    outside = await create(reference_date="2025-03-04", quantities={"P010": 5})
    assert outside.status_code == 422
    assert outside.json()["detail"]["code"] in {"item_not_in_option", "not_orderable"}


async def test_patch_checks_the_version_read_by_the_client(client):
    draft = await new_draft(client, quantities={"P001": 5, "P002": 3})
    path = f"/api/v1/orders/draft/{draft['draft_order_id']}"
    body = {"quantities": {"P001": 7}, "expected_version": draft["version"]}
    response = await client.patch(path, headers=OWNER, json=body)
    assert response.status_code == 200
    current = response.json()
    assert current["version"] == draft["version"] + 1
    assert {item["product_id"]: item["quantity"] for item in current["items"]} == {
        "P001": 7,
        "P002": 3,
    }

    stale = await client.patch(path, headers=OWNER, json={**body, "quantities": {"P002": 0}})
    assert stale.status_code == 409
    detail = stale.json()["detail"]
    assert detail["code"] == "version_conflict"
    assert detail["current_version"] == current["version"]
    assert detail["message"]
    stored = (await client.get(path, headers=OWNER)).json()
    assert (stored["version"], stored["items"]) == (current["version"], current["items"])

    invalid = await client.patch(path, headers=OWNER, json={**body, "expected_version": 0})
    assert invalid.status_code == 422
    legacy = await client.patch(path, headers=OWNER, json={"quantities": {"P002": 1}})
    assert legacy.status_code == 200
    assert legacy.json()["version"] == current["version"] + 1
