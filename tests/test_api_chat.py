"""Chat API: routing, the decision trace, the guardrail, and what chat must not do."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db.models import Order, OrderItem
from tests.conftest import OWNER, STORE, http_client, running_app


async def ask(client, message, **extra) -> dict:
    response = await client.post(
        "/api/v1/chat", headers=OWNER, json={"store_id": STORE, "message": message, **extra}
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize(
    ("message", "intent", "agent"),
    [
        ("전월 대비 배달 주문 건수 비교해줘", "CHANNEL_ANALYSIS", "sales_agent"),
        ("주문 건수 추이 알려줘", "TREND", "sales_agent"),
        ("전주 대비 매출 비교해줘", "SALES_COMPARISON", "sales_agent"),
        ("인기 메뉴 알려줘", "RANKING", "sales_agent"),
        ("오늘 매출 어때", "DAILY_SUMMARY", "sales_agent"),
        ("추천 주문 보여줘", "ORDER", "order_agent"),
        ("지난주 화요일처럼 주문해줘", "order_like_reference", "order_agent"),
        ("전주 주문안에서 냅킨만 빼고", "order_exclude_item", "order_agent"),
        ("작년 추석 연휴 전 주문과 비교해줘", "order_compare_special", "order_agent"),
        ("발주 필요한 품목만 알려줘", "ORDER", "order_agent"),
        ("재고 부족한 품목 알려줘", "PRODUCTION", "production_agent"),
        ("안녕", "GREETING", "static"),
        ("원가 알려줘", "SENSITIVE_BLOCKED", "static"),
    ],
)
async def test_each_question_reaches_its_agent_and_gets_an_answer(client, message, intent, agent):
    body = await ask(client, message)
    assert (body["intent"], body["source"]) == (intent, "RULE")
    assert body["trace"]["agent"] == agent
    assert body["answer"].strip()


async def test_the_trace_is_complete(client):
    body = await ask(client, "주문 건수 추이 알려줘")
    trace = body["trace"]
    assert set(trace) >= {
        "query",
        "resolved_query",
        "steps",
        "llm",
        "intent",
        "sub_intent",
        "source",
        "params",
        "agent",
        "elapsed_ms",
    }
    assert trace["steps"][-1] == {
        "stage": "RULE",
        "outcome": "match",
        "detail": "규칙 sales.order_count_trend",
    }
    assert trace["params"]["metric"] == "order_count"
    assert trace["llm"] is None


async def test_the_same_word_is_routed_three_ways(client):
    """'주문' as a sales metric, as a purchase order, and resolved from the page."""

    count = await ask(client, "전월 대비 배달 주문 건수 비교해줘")
    order = await ask(client, "지난주 화요일처럼 주문해줘")
    adjust = await ask(client, "수량 좀 줄여줘", context={"current_page": "orders"})
    assert (count["trace"]["agent"], count["source"]) == ("sales_agent", "RULE")
    assert (order["trace"]["agent"], order["source"]) == ("order_agent", "RULE")
    assert (adjust["intent"], adjust["sub_intent"], adjust["source"]) == (
        "ORDER",
        "ORDER_ADJUST",
        "CONTEXT",
    )


async def test_answers_are_computed_from_the_seeded_data(client):
    delivery = await ask(client, "전월 대비 배달 주문 건수 비교해줘")
    channels = {row["channel"]: row for row in delivery["data"]["channels"]}
    assert set(channels) == {"in_store", "takeout", "delivery"}
    assert f"{channels['delivery']['order_count']:,}건" in delivery["answer"]

    reference = await ask(client, "지난주 화요일처럼 주문해줘")
    assert reference["data"]["option"]["reference_date"] == "2025-03-04"
    assert reference["actions"][0]["type"] == "create_draft"

    holiday = await ask(client, "작년 추석 연휴 전 주문과 비교해줘")
    assert holiday["data"]["period"] == "작년 추석 연휴 전 주"
    assert holiday["data"]["difference_pct"] > 0


async def test_a_follow_up_uses_the_session(client):
    first = await ask(client, "추천 주문 보여줘")
    follow_up = await ask(client, "왜?", session_id=first["session_id"])
    assert (follow_up["intent"], follow_up["sub_intent"], follow_up["source"]) == (
        "ORDER",
        "ORDER_RATIONALE",
        "SESSION",
    )
    assert follow_up["trace"]["resolved_query"] == "추천 주문 보여줘"
    assert follow_up["trace"]["steps"] == [
        {"stage": "SESSION", "outcome": "match", "detail": "직전 의도 ORDER 승계"}
    ]


async def test_a_follow_up_in_another_session_does_not_inherit(client):
    await ask(client, "추천 주문 보여줘", session_id="a")
    other = await ask(client, "왜?", session_id="b")
    assert other["source"] != "SESSION"


async def test_an_agent_proposal_can_be_turned_into_a_draft(client):
    proposal = await ask(client, "전주 주문안에서 냅킨만 빼고")
    action = proposal["actions"][0]
    assert "P013" not in action["quantities"]  # the napkins were removed
    response = await client.post(
        "/api/v1/orders/draft",
        headers=OWNER,
        json={
            "store_id": STORE,
            "option_id": action["option_id"],
            "quantities": action["quantities"],
        },
    )
    assert response.status_code == 201
    assert response.json()["status"] == "DRAFT"


@pytest.mark.parametrize(
    "message", ["주문 확정해줘", "이대로 확정해줘", "그냥 발주해", "추천 주문 보여줘"]
)
async def test_chat_never_creates_or_confirms_an_order(app, client, message):
    async def order_count() -> int:
        async with app.state.session_factory() as session:
            return await session.scalar(select(func.count(Order.id)))

    before = await order_count()
    body = await ask(client, message)
    assert await order_count() == before
    assert all(action["type"] != "confirm" for action in body["actions"])


async def test_no_utterance_changes_an_order_even_with_a_confirmable_draft_open(app, client):
    """The whole utterance set, sent next to a draft one step from confirmation."""

    created = await client.post(
        "/api/v1/orders/draft",
        headers=OWNER,
        json={"store_id": STORE, "option_id": "option_last_week"},
    )
    draft_id = created.json()["draft_order_id"]
    checked = await client.post(f"/api/v1/orders/draft/{draft_id}/risk", headers=OWNER)
    assert checked.json()["status"] == "RISK_CHECKED"

    async def snapshot() -> tuple:
        async with app.state.session_factory() as session:
            orders = await session.execute(
                select(
                    Order.id,
                    Order.status,
                    Order.version,
                    Order.risk_checked_version,
                    Order.total_quantity,
                    Order.confirmed_at,
                ).order_by(Order.id)
            )
            items = await session.execute(
                select(
                    OrderItem.order_id,
                    OrderItem.product_id,
                    OrderItem.quantity,
                    OrderItem.baseline_quantity,
                ).order_by(OrderItem.order_id, OrderItem.product_id)
            )
            return tuple(orders.all()), tuple(items.all())

    golden = Path(__file__).parent / "data" / "golden_utterances.jsonl"
    utterances = [json.loads(line)["utterance"] for line in golden.read_text().splitlines()]
    utterances += [
        "주문 확정해줘",
        "이대로 진행해",
        "그렇게 해줘",
        "브라우니만 10개 줄여줘",
        "발주해",
        # Requests the tool agent plans: draft edits, compound and new lookups.
        "주말 대비 추천해줘",
        "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘",
        "그럼 위험한 건 뭐야?",
        "품절 위험 품목만 안전 범위로 맞춰줘",
        "초안에서 마들렌 30개로 맞춰줘",
        "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘",
        "지난주 화요일 주문에서 소금빵이랑 크루아상 빼고, 프로모션 영향도 알려줘",
        "전체 점포 매출 비교해줘",
        "전주 대비 폐기량 알려줘",
        "제일 안 팔리는 메뉴 알려줘",
        "잘 나가는 빵 뭐야?",
    ]
    context = {"current_page": "orders", "active_draft_id": draft_id}

    before = await snapshot()
    session_id = None
    modes = set()
    for utterance in utterances:
        extra = {"context": context}
        if session_id:
            extra["session_id"] = session_id
        body = await ask(client, utterance, **extra)
        session_id = body["session_id"]
        # Every action is something the UI may offer next. A patch proposal is one of
        # them: applying it is a separate request the user has to make.
        assert {action["type"] for action in body["actions"]} <= {
            "create_draft",
            "open_order_options",
            "open_order_draft",
            "apply_draft_patch",
        }
        modes.add(body["execution_mode"])
    assert await snapshot() == before
    assert {"fast_path", "tool_agent"} <= modes


# ── LLM stage and guardrail ──────────────────────────────────────────────

UNRULED = "요즘 손님 반응 어때?"


async def test_the_mock_llm_classifies_an_unruled_question(client):
    body = await ask(client, UNRULED)
    assert (body["intent"], body["source"]) == ("TREND", "LLM")
    llm = body["trace"]["llm"]
    assert (llm["called"], llm["mode"]) == (True, "mock")
    assert llm["guard"]["verdict"] == "PASS"
    assert [step["stage"] for step in body["trace"]["steps"]] == [
        "SESSION",
        "RULE",
        "CONTEXT",
        "LLM",
    ]


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ('{"intent": "TREND"', "invalid_json"),
        ('{"intent": "DROP_ALL_ORDERS", "params": {}}', "intent_not_allowed"),
        ('{"intent": "ORDER", "params": {"sql": "DROP TABLE orders"}}', "invalid_params"),
        ('[{"intent": "ORDER"}]', "not_json_object"),
        ('{"params": {}}', "missing_intent"),
    ],
)
async def test_a_bad_llm_reply_is_blocked_and_answered_by_the_fallback(client, raw, reason):
    body = await ask(client, UNRULED, debug={"mock_llm_reply": raw})
    assert (body["intent"], body["source"]) == ("FAQ", "FALLBACK")
    llm = body["trace"]["llm"]
    assert llm["raw_output"] == raw
    assert (llm["guard"]["verdict"], llm["guard"]["reason"]) == ("BLOCK", reason)
    assert body["trace"]["agent"] == "static"


async def test_the_debug_override_does_not_leak_into_the_next_request(client):
    await ask(client, UNRULED, debug={"mock_llm_reply": "broken"})
    assert (await ask(client, UNRULED))["source"] == "LLM"


async def test_the_debug_override_is_refused_when_demo_tools_are_off(database_url, clock):
    async with running_app(database_url, clock, DEMO_TOOLS=False) as app:
        async with http_client(app) as client:
            response = await client.post(
                "/api/v1/chat",
                headers=OWNER,
                json={"store_id": STORE, "message": UNRULED, "debug": {"mock_llm_reply": "{}"}},
            )
            assert response.status_code == 400
            assert response.json()["detail"]["code"] == "debug_not_available"


# ── error responses ──────────────────────────────────────────────────────


async def test_chat_request_validation(client):
    async def post(body, headers=OWNER):
        return await client.post("/api/v1/chat", headers=headers, json=body)

    assert (await post({"store_id": STORE, "message": ""})).status_code == 422
    assert (await post({"store_id": STORE, "message": "   "})).status_code == 422
    assert (await post({"store_id": STORE, "message": "x" * 501})).status_code == 422
    assert (await post({"store_id": "S999", "message": "안녕"})).status_code == 404
    assert (await post({"store_id": STORE, "message": "안녕"}, headers={})).status_code == 403


@pytest.mark.parametrize(
    ("message", "extra", "reason", "guidance"),
    [
        ("영화 추천해줘", {}, "out_of_domain", "매장 매출"),
        ("날씨 어때", {}, "unsupported_condition", "이 조건으로는"),
        (UNRULED, {"debug": {"mock_llm_reply": "{"}}, "guard_blocked", "검증"),
        ("주문안에서 품목 빼고", {}, "missing_exclude_items", "제외할 상품명"),
        ("어제 잘 팔린 품목 빼고 발주해줘", {}, "compound_request", "하나 골라"),
        ("발주 취소해줘", {}, "order_cancelled", "진행하지 않았습니다"),
    ],
)
async def test_reply_explains_why_there_is_no_proposal(client, message, extra, reason, guidance):
    body = await ask(client, message, **extra)
    assert body["trace"]["response_reason"] == reason
    assert guidance in body["answer"]
    assert body["actions"] == []


async def test_active_draft_id_has_a_length_limit(client):
    response = await client.post(
        "/api/v1/chat",
        headers=OWNER,
        json={
            "store_id": STORE,
            "message": "수량 줄여줘",
            "context": {"active_draft_id": "x" * 37},
        },
    )
    assert response.status_code == 422
