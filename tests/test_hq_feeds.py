"""Head-office feeds and dated events."""

from datetime import date, timedelta

import pytest
from sqlalchemy import event

from tests.conftest import HQ, OWNER, STORE


@pytest.mark.parametrize("feed", ["alerts", "orders"])
async def test_feed_requires_hq(client, feed):
    path = f"/api/hq/{feed}"
    for headers, code in ((OWNER, "hq_only"), ({}, "role_required")):
        denied = await client.get(path, headers=headers)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == code


@pytest.mark.parametrize("feed", ["alerts", "orders"])
@pytest.mark.parametrize("query", [{"limit": 0}, {"limit": 201}, {"status": "other"}])
async def test_feed_rejects_invalid_filter_or_limit(client, feed, query):
    response = await client.get(f"/api/hq/{feed}", params=query, headers=HQ)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "invalid_arguments"
    assert next(iter(query)) in detail["message"]


async def test_alert_feed_shares_store_view_filters_and_sorts_across_stores(client):
    stores = (await client.get("/api/v1/stores", headers=OWNER)).json()["stores"]
    expected = []
    for store in stores:
        path = f"/api/v1/stores/{store['id']}/alerts"
        alerts = (await client.get(path, headers=OWNER)).json()["alerts"]
        if store["id"] == STORE:
            alert = alerts[0]
            acknowledged = await client.post(f"/api/v1/alerts/{alert['id']}/ack", headers=OWNER)
            assert acknowledged.status_code == 200
            alerts[0] = acknowledged.json()
        expected.extend({**alert, "store_name": store["name"]} for alert in alerts)

    path = "/api/hq/alerts"
    rows = (await client.get(path, headers=HQ, params={"status": "all"})).json()["alerts"]
    assert sorted(rows, key=lambda row: row["id"]) == sorted(expected, key=lambda row: row["id"])
    times = [row["created_at"] for row in rows]
    assert times == sorted(times, reverse=True)
    assert len({row["store_id"] for row in rows}) > 1

    for query, status in (
        ({}, "OPEN"),
        ({"status": "open"}, "OPEN"),
        ({"status": "acknowledged"}, "ACKNOWLEDGED"),
    ):
        response = await client.get(path, headers=HQ, params=query)
        filtered = [row for row in rows if row["status"] == status]
        assert filtered and response.json()["alerts"] == filtered
    limited = await client.get(path, headers=HQ, params={"status": "all", "limit": 1})
    assert limited.json()["alerts"] == rows[:1]


async def test_order_feed_shares_store_view_filters_and_sorts_across_stores(client):
    for store in (STORE, "S002"):
        draft = await client.post(
            "/api/v1/orders/draft",
            json={"store_id": store, "quantities": {"P001": 4}},
            headers=OWNER,
        )
        assert draft.status_code == 201
        if store == STORE:
            risk = await client.post(
                f"/api/v1/orders/draft/{draft.json()['draft_order_id']}/risk", headers=OWNER
            )
            assert risk.status_code == 200

    stores = (await client.get("/api/v1/stores", headers=HQ)).json()["stores"]
    expected = []
    for store in stores:
        response = await client.get(f"/api/v1/orders/{store['id']}", headers=HQ)
        expected.extend({**row, "store_name": store["name"]} for row in response.json()["orders"])

    path = "/api/hq/orders"
    rows = (await client.get(path, headers=HQ)).json()["orders"]
    assert sorted(rows, key=lambda row: row["draft_order_id"]) == sorted(
        expected, key=lambda row: row["draft_order_id"]
    )
    times = [row["created_at"] for row in rows]
    assert times == sorted(times, reverse=True)
    assert len({row["store_id"] for row in rows}) > 1
    for status in ("DRAFT", "RISK_CHECKED", "CONFIRMED"):
        response = await client.get(path, headers=HQ, params={"status": status, "limit": 1})
        filtered = [row for row in rows if row["status"] == status]
        assert filtered and response.json()["orders"] == filtered[:1]
    limited = await client.get(path, headers=HQ, params={"limit": 1})
    assert limited.json()["orders"] == rows[:1]


async def test_order_feed_batches_items_and_store_names(app, client):
    statements = []
    engine = app.state.engine.sync_engine

    def record(connection, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        response = await client.get("/api/hq/orders", headers=HQ)
    finally:
        event.remove(engine, "before_cursor_execute", record)
    rows = response.json()["orders"]
    assert len(rows) > 1 and all(row["items"] and row["store_name"] for row in rows)
    assert len(statements) == 2


@pytest.mark.parametrize("headers", [OWNER, HQ], ids=["owner", "hq"])
async def test_events_include_all_periods_in_start_date_order(client, headers):
    response = await client.get("/api/v1/events", headers=headers)
    assert response.status_code == 200
    events = response.json()["events"]
    assert {event["kind"] for event in events} == {"promotion", "holiday"}
    assert all(set(event) == {"id", "name", "kind", "start_date", "end_date"} for event in events)
    assert events == sorted(events, key=lambda event: (event["start_date"], event["id"]))


async def test_events_filter_inclusive_overlap_and_one_sided_ranges(client):
    path = "/api/v1/events"
    events = (await client.get(path, headers=OWNER)).json()["events"]
    first, last = events
    for query, expected in (
        ({"from": first["end_date"], "to": first["end_date"]}, [first]),
        ({"from": last["start_date"]}, [last]),
        ({"to": first["start_date"]}, [first]),
        ({"from": (date.fromisoformat(last["end_date"]) + timedelta(days=1)).isoformat()}, []),
    ):
        response = await client.get(path, headers=OWNER, params=query)
        assert response.status_code == 200
        assert response.json()["events"] == expected


async def test_events_validate_dates_and_role(client):
    path = "/api/v1/events"
    denied = await client.get(path)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "role_required"
    for query in ({"from": "2025-03-12", "to": "2025-03-11"}, {"to": "invalid"}, {"from": "0"}):
        response = await client.get(path, params=query, headers=HQ)
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail["code"] == "invalid_arguments"
        assert next(iter(query)) in detail["message"]
