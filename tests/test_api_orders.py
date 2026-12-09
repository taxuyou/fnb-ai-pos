"""Order API over HTTP: the approval flow, duplicate handling, error responses."""

from __future__ import annotations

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


async def test_the_fault_header_is_ignored_when_demo_tools_are_off(database_url, clock):
    async with running_app(database_url, clock, DEMO_TOOLS=False) as app:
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
