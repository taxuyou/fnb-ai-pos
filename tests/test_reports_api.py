"""Report routes delegate to read tools with the caller's scope and query."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.agents.tools import ToolContext, build_registry
from app.db.models import Alert, ChatMessage, Order, OrderItem
from tests.conftest import HQ, OWNER, SEED_TODAY, STORE

STORE_REPORTS = f"/api/v1/stores/{STORE}/reports"
HQ_REPORTS = "/api/hq/reports"
REPORT_CASES = (
    (
        "sales-comparison",
        "get_sales_comparison",
        {"relative_period": "yesterday", "metric": "order_count", "channel": "takeout"},
    ),
    ("channels", "get_channel_breakdown", {"relative_period": "this_week"}),
    ("sales-trend", "get_sales_trend", {"relative_period": "last_week"}),
    (
        "product-ranking",
        "get_product_ranking",
        {"relative_period": "last_month", "order": "bottom", "category": "음료", "limit": 2},
    ),
    ("waste", "get_waste_summary", {"relative_period": "this_month", "limit": 4}),
    (
        "inventory-cover",
        "get_inventory_cover",
        {"only_risk": False, "product_ids": ["P001", "P005"]},
    ),
    ("holiday-comparison", "compare_holiday_sales", {"period_name": "추석"}),
)
HQ_CASES = (
    ("summary", "get_hq_summary", {}),
    (
        "store-ranking",
        "get_hq_store_ranking",
        {"metric": "order_count", "order": "top", "limit": 2},
    ),
)


async def direct_result(app, tool, role, arguments):
    async with app.state.session_factory() as session:
        context = ToolContext(session, STORE, role, SEED_TODAY, SEED_TODAY - timedelta(days=1))
        result = await build_registry().execute(context, tool, arguments)
        return result.model_dump(mode="json")


@pytest.mark.parametrize("headers", [OWNER, HQ], ids=["owner", "hq"])
@pytest.mark.parametrize(("report", "tool", "arguments"), REPORT_CASES)
async def test_store_report_matches_direct_tool(client, app, headers, report, tool, arguments):
    response = await client.get(f"{STORE_REPORTS}/{report}", params=arguments, headers=headers)
    assert response.status_code == 200
    assert response.json() == {
        "store_id": STORE,
        "report": report,
        "tool": tool,
        "data": await direct_result(app, tool, headers["X-User-Role"], arguments),
    }


async def test_inventory_report_accepts_repeated_product_names(client, app):
    query = {"product_names": ["모닝빵", "브라우니"]}
    response = await client.get(f"{STORE_REPORTS}/inventory-cover", params=query, headers=OWNER)
    assert response.status_code == 200
    assert response.json()["data"] == await direct_result(
        app, "get_inventory_cover", "store_owner", query
    )


@pytest.mark.parametrize(("report", "tool", "arguments"), HQ_CASES)
async def test_hq_report_matches_direct_tool_and_requires_hq(client, app, report, tool, arguments):
    path = f"{HQ_REPORTS}/{report}"
    response = await client.get(path, params=arguments, headers=HQ)
    assert response.status_code == 200
    assert response.json() == {
        "report": report,
        "tool": tool,
        "data": await direct_result(app, tool, "hq_admin", arguments),
    }
    denied = await client.get(path, headers=OWNER)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "hq_only"


@pytest.mark.parametrize("report", ["unknown", "propose_order_draft", "get_hq_summary", "summary"])
async def test_store_report_allowlist(client, report):
    response = await client.get(f"{STORE_REPORTS}/{report}", headers=HQ)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "report_not_found"


async def test_report_authorization_and_scope(client):
    for path in (f"{STORE_REPORTS}/channels", f"{HQ_REPORTS}/summary"):
        denied = await client.get(path)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "role_required"
    missing = await client.get("/api/v1/stores/S999/reports/channels", headers=OWNER)
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "store_not_found"
    unknown = await client.get(f"{HQ_REPORTS}/propose_order_draft", headers=HQ)
    assert unknown.status_code == 404
    assert unknown.json()["detail"]["code"] == "report_not_found"


@pytest.mark.parametrize(
    ("path", "query", "field"),
    [
        (f"{STORE_REPORTS}/channels", {"store_id": STORE}, "store_id"),
        (f"{STORE_REPORTS}/channels", {"relative_period": "next_week"}, "relative_period"),
        (f"{STORE_REPORTS}/product-ranking", {"limit": 11}, "limit"),
        (f"{STORE_REPORTS}/inventory-cover", {"only_risk": "sometimes"}, "only_risk"),
        (f"{STORE_REPORTS}/inventory-cover", {"product_ids": ["P001", ""]}, "product_ids"),
        (f"{STORE_REPORTS}/holiday-comparison", {}, "period_name"),
        (f"{HQ_REPORTS}/summary", {"limit": 1}, "limit"),
        (f"{HQ_REPORTS}/store-ranking", {"order": "reverse"}, "order"),
    ],
)
async def test_invalid_report_query_identifies_field(client, path, query, field):
    response = await client.get(path, params=query, headers=HQ)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_arguments"
    assert field in detail["message"]


async def test_reports_preserve_orders_alerts_and_chat(client, app):
    async def counts():
        async with app.state.session_factory() as session:
            return [
                await session.scalar(select(func.count()).select_from(model))
                for model in (Order, OrderItem, Alert, ChatMessage)
            ]

    before = await counts()
    for base, cases in ((STORE_REPORTS, REPORT_CASES), (HQ_REPORTS, HQ_CASES)):
        for report, _, arguments in cases:
            response = await client.get(f"{base}/{report}", params=arguments, headers=HQ)
            assert response.status_code == 200
    assert await counts() == before
