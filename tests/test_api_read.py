"""Read APIs: health, stores, products, inventory, alerts, sales, head office, demo."""

from __future__ import annotations

from tests.conftest import HQ, OWNER, STORE


async def test_health_reports_the_running_configuration(client):
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["llm_mode"] == "mock"
    assert body["database"] in {"sqlite", "postgresql"}


async def test_pipeline_description_matches_the_code(client):
    body = (await client.get("/api/v1/meta/pipeline")).json()
    assert body["stages"] == ["SESSION", "RULE", "CONTEXT", "LLM", "FALLBACK"]
    assert "DROP_ALL_ORDERS" not in body["llm_guard"]["allowed_intents"]
    workflow = body["order_workflow"]
    assert workflow["transitions"]["CONFIRMED"] == []
    assert "CONFIRMED" in workflow["transitions"]["RISK_CHECKED"]
    assert "CONFIRMED" not in workflow["transitions"]["DRAFT"]
    assert (workflow["shortage_ratio"], workflow["waste_ratio"]) == (0.8, 1.3)
    assert workflow["duplicate_ttl_seconds"] == 30.0


# ── stores and products ──────────────────────────────────────────────────


async def test_list_and_get_stores(client):
    stores = (await client.get("/api/v1/stores", headers=OWNER)).json()["stores"]
    assert [store["id"] for store in stores] == ["S001", "S002", "S003", "S004", "S005"]
    one = await client.get(f"/api/v1/stores/{STORE}", headers=OWNER)
    assert one.json()["id"] == STORE
    assert (await client.get("/api/v1/stores/S999", headers=OWNER)).status_code == 404
    assert (await client.get("/api/v1/stores")).status_code == 403


async def test_products_can_be_filtered(client):
    async def products(query=""):
        response = await client.get(f"/api/v1/stores/{STORE}/products{query}", headers=OWNER)
        return response.json()["products"]

    assert len(await products()) == 14
    assert {p["category"] for p in await products("?category=베이커리")} == {"베이커리"}
    orderable = await products("?orderable=true")
    assert all(p["is_orderable"] for p in orderable)
    assert len(orderable) == 11


# ── inventory and alerts ─────────────────────────────────────────────────


async def test_inventory_marks_products_with_less_cover_than_the_lead_time(client):
    body = (await client.get(f"/api/v1/stores/{STORE}/inventory", headers=OWNER)).json()
    at_risk = {item["product_id"] for item in body["items"] if item["at_risk"]}
    assert at_risk == {"P003", "P005", "P007"}
    for item in body["items"]:
        if item["hours_of_cover"] is not None:
            assert item["at_risk"] == (item["hours_of_cover"] < body["lead_time_hours"])
        if item["at_risk"]:
            assert item["on_hand_qty"] < item["safety_stock_qty"]


async def test_alert_listing_and_acknowledgement(client):
    alerts = (await client.get(f"/api/v1/stores/{STORE}/alerts", headers=OWNER)).json()["alerts"]
    assert {alert["product_id"] for alert in alerts} == {"P003", "P005", "P007"}
    assert {alert["status"] for alert in alerts} == {"OPEN"}
    most_urgent = next(alert for alert in alerts if alert["product_id"] == "P003")
    assert most_urgent["severity"] == "HIGH"

    acknowledged = await client.post(f"/api/v1/alerts/{most_urgent['id']}/ack", headers=OWNER)
    assert acknowledged.status_code == 200
    assert acknowledged.json()["status"] == "ACKNOWLEDGED"
    assert acknowledged.json()["acknowledged_by"] == "owner-1"

    again = await client.post(f"/api/v1/alerts/{most_urgent['id']}/ack", headers=OWNER)
    assert again.status_code == 409
    assert (await client.post("/api/v1/alerts/999999/ack", headers=OWNER)).status_code == 404

    still_open = await client.get(f"/api/v1/stores/{STORE}/alerts?status=OPEN", headers=OWNER)
    assert len(still_open.json()["alerts"]) == 2
    bad_filter = await client.get(f"/api/v1/stores/{STORE}/alerts?status=WRONG", headers=OWNER)
    assert bad_filter.status_code == 422


async def test_scanning_does_not_duplicate_open_alerts(client):
    scan = await client.post(f"/api/v1/stores/{STORE}/alerts/scan", headers=OWNER)
    assert scan.json()["created"] == []  # the seed already opened them


async def test_scanning_reopens_an_alert_after_it_was_acknowledged(client):
    alerts = (await client.get(f"/api/v1/stores/{STORE}/alerts", headers=OWNER)).json()["alerts"]
    await client.post(f"/api/v1/alerts/{alerts[0]['id']}/ack", headers=OWNER)
    scan = await client.post(f"/api/v1/stores/{STORE}/alerts/scan", headers=OWNER)
    assert [alert["product_id"] for alert in scan.json()["created"]] == [alerts[0]["product_id"]]


# ── sales ────────────────────────────────────────────────────────────────


async def test_sales_summary_is_for_the_latest_business_day(client):
    body = (await client.get(f"/api/v1/stores/{STORE}/sales/summary", headers=OWNER)).json()
    assert body["biz_date"] == "2025-03-11"
    assert body["sales_amount"] > 0
    assert body["order_count"] > 0
    assert isinstance(body["sales_change_vs_last_week_pct"], float)


async def test_sales_overview_covers_the_requested_days(client):
    response = await client.get(f"/api/v1/stores/{STORE}/sales/overview", headers=OWNER)
    body = response.json()
    assert (body["start_date"], body["end_date"]) == ("2025-02-26", "2025-03-11")
    assert len(body["series"]) == 14
    assert body["sales_amount"] == sum(day["sales_amount"] for day in body["series"])
    assert body["order_count"] == sum(day["order_count"] for day in body["series"])
    assert [row["channel"] for row in body["channels"]] == ["in_store", "takeout", "delivery"]
    assert abs(sum(row["share_pct"] for row in body["channels"]) - 100) < 0.3
    assert len(body["top_products"]) == 5
    assert [promo["name"] for promo in body["promotions"]] == ["베이커리 할인 주간"]


async def test_sales_overview_validates_its_range(client):
    async def get(query):
        return await client.get(f"/api/v1/stores/{STORE}/sales/overview{query}", headers=OWNER)

    assert len((await get("?days=7")).json()["series"]) == 7
    assert (await get("?days=3")).status_code == 422
    assert (await get("?days=90")).status_code == 422
    missing = await client.get("/api/v1/stores/S999/sales/overview", headers=OWNER)
    assert missing.status_code == 404


# ── head office ──────────────────────────────────────────────────────────


async def test_head_office_endpoints_require_the_hq_role(client):
    for path in ("/api/hq/summary", "/api/hq/stores"):
        assert (await client.get(path, headers=OWNER)).status_code == 403
        assert (await client.get(path)).status_code == 403
        assert (await client.get(path, headers=HQ)).status_code == 200


async def test_head_office_summary_adds_up_the_store_rows(client):
    stores = (await client.get("/api/hq/stores", headers=HQ)).json()["stores"]
    summary = (await client.get("/api/hq/summary", headers=HQ)).json()
    assert summary["store_count"] == len(stores) == 5
    assert summary["sales_amount"] == sum(row["sales_amount"] for row in stores)
    assert summary["open_alerts"] == sum(row["open_alerts"] for row in stores) == 15
    assert summary["orders_confirmed"] == 5
    assert summary["orders_in_progress"] == 0


async def test_head_office_sees_a_store_draft_in_progress(client):
    await client.post(
        "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, "quantities": {"P001": 5}}
    )
    stores = (await client.get("/api/hq/stores", headers=HQ)).json()["stores"]
    row = next(row for row in stores if row["store_id"] == STORE)
    assert row["orders_in_progress"] == 1


async def test_head_office_can_read_but_cannot_write_store_orders_or_alerts(client):
    orders = "/api/v1/orders"
    draft = (
        await client.post(
            f"{orders}/draft", headers=OWNER, json={"store_id": STORE, "quantities": {"P001": 3}}
        )
    ).json()
    draft_id = draft["draft_order_id"]
    path = f"{orders}/draft/{draft_id}"
    assert (await client.get(path, headers=HQ)).status_code == 200
    alerts = f"/api/v1/stores/{STORE}/alerts"
    alert = (await client.get(alerts, headers=HQ)).json()["alerts"][0]
    for method, url, body in (
        ("POST", f"{orders}/draft", {"store_id": STORE, "quantities": {"P001": 1}}),
        ("PATCH", path, {"quantities": {"P001": 9}}),
        ("POST", f"{path}/risk", None),
        ("POST", f"{orders}/confirm", {"draft_order_id": draft_id}),
        ("POST", f"{alerts}/scan", None),
        ("POST", f"/api/v1/alerts/{alert['id']}/ack", None),
    ):
        response = await client.request(method, url, json=body, headers=HQ)
        assert response.status_code == 403
        assert response.json()["detail"]["code"] == "store_owner_only"
    assert (await client.get(path, headers=OWNER)).json()["version"] == draft["version"]
    open_alerts = (await client.get(f"{alerts}?status=OPEN", headers=OWNER)).json()["alerts"]
    assert alert["id"] in {a["id"] for a in open_alerts}


async def test_actor_user_id_has_a_40_character_limit(client):
    url = "/api/v1/orders/draft"
    body = {"store_id": STORE, "quantities": {"P001": 1}}
    accepted = await client.post(url, headers={**OWNER, "X-User-Id": "u" * 40}, json=body)
    assert accepted.status_code == 201
    assert accepted.json()["created_by"] == "u" * 40
    refused = await client.post(url, headers={**OWNER, "X-User-Id": "u" * 41}, json=body)
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "user_id_too_long"


# ── demo console ─────────────────────────────────────────────────────────


async def test_the_demo_console_is_served(client):
    # The root is a landing page that links to every console, the demo included.
    root = await client.get("/")
    assert root.status_code == 200
    assert 'href="/demo/"' in root.text
    page = await client.get("/demo/")
    assert page.status_code == 200
    assert "text/html" in page.headers["content-type"]
    for asset in ("/demo/app.js", "/demo/styles.css"):
        assert (await client.get(asset)).status_code == 200


async def test_pipeline_describes_read_only_tools_by_role(client):
    body = (await client.get("/api/v1/meta/pipeline")).json()
    # The test app runs in mock mode: fixed patterns plan, and no summary is written.
    assert body["tool_agent"] == {
        "max_steps": 4,
        "max_tool_calls": 6,
        "planner": "mock",
        "nlg_summary": False,
        "modes": ["fallback", "fast_path", "legacy_classifier", "tool_agent"],
    }
    assert body["tool_stage_after"] == "RULE"
    tools = body["tools"]
    assert len(tools) == len({row["name"] for row in tools}) == 14
    assert all(row["read_only"] is True for row in tools)
    hq_only = {"get_hq_summary", "get_hq_store_ranking"}
    assert {row["name"] for row in tools if row["roles"] == ["hq_admin"]} == hq_only
    assert all(
        set(row["roles"]) == {"store_owner", "hq_admin"}
        for row in tools
        if row["name"] not in hq_only
    )
