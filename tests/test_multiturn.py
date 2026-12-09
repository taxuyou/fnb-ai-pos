"""Follow-up targets, stored parameters and read-only draft context."""

import pytest

from app.orchestration.intent import IntentClassifier
from tests.conftest import OWNER, STORE
from tests.test_api_chat import ask


@pytest.mark.parametrize(
    ("first", "follow", "intent", "sub_intent", "params"),
    [
        (
            "크루아상 빼고 주문",
            "그럼 왜?",
            "ORDER",
            "ORDER_RATIONALE",
            {"base_option": "last_week", "exclude_items": ["버터 크루아상"], "follow_up": "why"},
        ),
        (
            "지난주 화요일처럼 주문해줘",
            "이대로 진행해",
            "ORDER",
            "ORDER_CONFIRM_REQUEST",
            {"reference_date": "2025-03-04", "follow_up": "proceed"},
        ),
        (
            "작년 추석 연휴 전 주문과 비교해줘",
            "다시 설명해줘",
            "ORDER",
            "ORDER_RATIONALE",
            {"period_name": "추석", "follow_up": "detail"},
        ),
        (
            "지난달 매출",
            "자세히",
            "SALES_COMPARISON",
            None,
            {"relative_period": "last_month", "metric": "sales", "follow_up": "detail"},
        ),
        (
            "브라우니 재고",
            "근거 알려줘",
            "PRODUCTION",
            None,
            {"product_name": "브라우니", "follow_up": "why"},
        ),
    ],
)
async def test_follow_up_keeps_slots_and_changes_the_answer(
    client, first, follow, intent, sub_intent, params
):
    start = await ask(client, first)
    answer = await ask(client, follow, session_id=start["session_id"])
    assert (answer["intent"], answer["sub_intent"], answer["source"]) == (
        intent,
        sub_intent,
        "SESSION",
    )
    assert answer["trace"]["params"] == params
    assert answer["answer"] != start["answer"]


async def test_consecutive_follow_ups_use_persisted_model_slots_even_when_original_ages_out():
    history = [
        {
            "role": "assistant",
            "intent": "TREND",
            "params": {"metric": "order_count", "follow_up": "why"},
            "trace": {"resolved_query": "손님 반응은?"},
        }
    ]
    reply = await IntentClassifier().classify("그럼 자세히", recent_messages=history)
    assert (reply.intent, reply.source, reply.resolved_query) == (
        "TREND",
        "SESSION",
        "손님 반응은?",
    )
    assert reply.params == {"metric": "order_count", "follow_up": "detail"}


@pytest.mark.parametrize("message", ["이대로", "왜?", "그렇게 해줘"])
async def test_empty_history_on_an_order_page_asks_for_a_target(client, message):
    body = await ask(client, message, context={"current_page": "orders"})
    assert (body["intent"], body["source"]) == ("FAQ", "FALLBACK")
    assert body["trace"]["response_reason"] == "missing_anchor"
    assert not body["actions"]


async def test_same_session_id_other_store_has_no_history(client):
    first = await ask(client, "지난주 화요일처럼 주문해줘")
    second = await ask(client, "왜?", store_id="S002", session_id=first["session_id"])
    assert second["trace"]["response_reason"] == "missing_anchor"
    assert "reference_date" not in second["trace"]["params"]


async def test_draft_is_store_scoped_rechecked_and_never_edited_by_chat(client, app, monkeypatch):
    created = await client.post(
        "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, "quantities": {"P002": 15}}
    )
    assert created.status_code == 201
    before = created.json()
    draft_id = before["draft_order_id"]
    classifier = app.state.agent_router.classifier
    begin = classifier.begin
    observed = []

    def capture(*args, **kwargs):
        observed.append(kwargs["active_draft"])
        assert {"name": "드립 커피", "is_orderable": False, "category": "음료"} in kwargs[
            "products"
        ]
        return begin(*args, **kwargs)

    # The router opens one classification and runs its stages in two parts.
    monkeypatch.setattr(classifier, "begin", capture)
    first = await ask(client, "브라우니만 10개 줄여줘", context={"active_draft_id": draft_id})
    # A quantity change on an open draft is planned with tools and comes back as a proposal.
    assert (first["intent"], first["sub_intent"], first["source"]) == (
        "ORDER",
        "ORDER_DRAFT_PATCH",
        "TOOL_AGENT",
    )
    assert first["trace"]["params"] == {"active_draft_id": draft_id}
    proposed = first["actions"][0]
    assert (proposed["type"], proposed["expected_version"], proposed["quantities"]) == (
        "apply_draft_patch",
        1,
        {"P002": 5},
    )
    assert observed[-1] == {
        "id": draft_id,
        "status": "DRAFT",
        "version": 1,
        "total_quantity": 15,
        "items": [{"product_id": "P002", "name": "브라우니", "quantity": 15}],
    }
    sales = await ask(client, "오늘 매출", session_id=first["session_id"])
    assert "active_draft_id" not in sales["trace"]["params"]
    assert sales["trace"]["active_draft_id"] == draft_id
    next_turn = await ask(client, "브라우니 2개 늘려줘", session_id=first["session_id"])
    assert next_turn["trace"]["params"]["active_draft_id"] == draft_id
    assert observed[-1] == observed[0]
    foreign = await ask(
        client,
        "브라우니만 10개 줄여줘",
        store_id="S002",
        session_id=first["session_id"],
        context={"active_draft_id": draft_id},
    )
    assert observed[-1] is None
    assert "active_draft_id" not in foreign["trace"]["params"]
    # Another store's draft is not a draft here: no tool ran and nothing is proposed.
    assert (foreign["source"], foreign["trace"]["tool_calls"]) == ("RULE", [])
    assert all(action["type"] != "apply_draft_patch" for action in foreign["actions"])
    cleared = await ask(
        client, "그렇게 해줘", session_id=first["session_id"], context={"active_draft_id": None}
    )
    assert observed[-1] is None
    assert "active_draft_id" not in cleared["trace"]["params"]
    after = (await client.get(f"/api/v1/orders/draft/{draft_id}", headers=OWNER)).json()
    assert (after["version"], after["total_quantity"], after["status"]) == (
        before["version"],
        15,
        "DRAFT",
    )


async def test_a_clarification_without_a_proposal_is_not_a_proceed_target(client):
    start = await ask(client, "발주안에서 품목 빼고")
    assert start["trace"]["response_reason"] == "missing_exclude_items"
    follow = await ask(client, "이대로", session_id=start["session_id"])
    assert follow["trace"]["response_reason"] == "missing_anchor"
    assert not follow["actions"]


async def test_confirmed_draft_is_no_longer_active_in_the_conversation(client):
    created = await client.post(
        "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, "quantities": {"P002": 15}}
    )
    assert created.status_code == 201
    draft_id = created.json()["draft_order_id"]
    first = await ask(client, "브라우니 1개 늘려줘", context={"active_draft_id": draft_id})
    assert first["trace"]["params"]["active_draft_id"] == draft_id
    risk = await client.post(f"/api/v1/orders/draft/{draft_id}/risk", headers=OWNER)
    assert risk.status_code == 200
    confirmed = await client.post(
        "/api/v1/orders/confirm", headers=OWNER, json={"draft_order_id": draft_id}
    )
    assert confirmed.status_code == 200
    reply = await ask(client, "브라우니 2개 늘려줘", session_id=first["session_id"])
    assert reply["trace"]["active_draft_id"] is None
    assert "active_draft_id" not in reply["trace"]["params"]


@pytest.mark.parametrize(
    ("question", "kind"),
    [
        ("이대로 진행해", "proceed"),
        ("근거 보여줘", "why"),
        ("다시 설명해줘", "detail"),
        ("무슨 뜻이야?", "detail"),
    ],
)
async def test_adjustment_slots_do_not_follow_the_user_into_other_order_handlers(
    client, question, kind
):
    first = await ask(client, "브라우니만 10개 줄여줘")
    follow = await ask(client, question, session_id=first["session_id"])
    assert (follow["intent"], follow["source"]) == ("ORDER", "SESSION")
    assert follow["sub_intent"] == (
        "ORDER_CONFIRM_REQUEST" if kind == "proceed" else "ORDER_RATIONALE"
    )
    assert follow["trace"]["params"] == {"follow_up": kind}
    assert follow["trace"]["ignored_params"] == []


async def test_consecutive_follow_ups_keep_the_original_proposal_and_valid_draft(client):
    draft = await client.post(
        "/api/v1/orders/draft", headers=OWNER, json={"store_id": STORE, "quantities": {"P002": 5}}
    )
    assert draft.status_code == 201
    draft_id = draft.json()["draft_order_id"]
    first = await ask(
        client, "소금빵이랑 크루아상 빼고 주문해줘", context={"active_draft_id": draft_id}
    )
    expected = {
        "exclude_items": ["소금빵", "버터 크루아상"],
        "base_option": "last_week",
        "active_draft_id": draft_id,
    }
    for question, kind in [("왜?", "why"), ("자세히", "detail"), ("이대로 진행해", "proceed")]:
        follow = await ask(client, question, session_id=first["session_id"])
        assert follow["source"] == "SESSION"
        assert follow["trace"]["params"] == {**expected, "follow_up": kind}
        assert follow["trace"]["ignored_params"] == []


@pytest.mark.parametrize(
    ("intent", "allowed"),
    [
        ("TREND", {"relative_period": "yesterday", "metric": "sales", "channel": "delivery"}),
        ("PRODUCTION", {"product_name": "브라우니"}),
    ],
)
async def test_follow_up_projects_only_the_destination_slots(intent, allowed):
    params = {
        "relative_period": "yesterday",
        "metric": "sales",
        "channel": "delivery",
        "product_name": "브라우니",
        "quantity_change": -10,
    }
    result = await IntentClassifier().classify(
        "왜?",
        recent_messages=[
            {
                "role": "assistant",
                "intent": intent,
                "params": params,
                "trace": {"resolved_query": "이전 조회"},
            }
        ],
    )
    assert result.params == {**allowed, "follow_up": "why"}
    assert result.ignored_params == []


@pytest.mark.parametrize("has_draft", [False, True])
async def test_stock_risk_question_on_order_page_with_and_without_an_anchor(client, has_draft):
    context = {"current_page": "orders"}
    if has_draft:
        draft = await client.post(
            "/api/v1/orders/draft",
            headers=OWNER,
            json={"store_id": STORE, "quantities": {"P002": 5}},
        )
        assert draft.status_code == 201
        context["active_draft_id"] = draft.json()["draft_order_id"]
    risk = await ask(client, "위험한 건 뭐야?", context=context)
    assert (risk["intent"], risk["source"], risk["trace"]["params"]) == ("PRODUCTION", "RULE", {})
    detail = await ask(client, "왜?", session_id=risk["session_id"])
    assert (detail["intent"], detail["source"]) == ("PRODUCTION", "SESSION")
    order = await ask(client, "추천 주문 보여줘", session_id=risk["session_id"], context=context)
    follow = await ask(client, "위험한 건 뭐야?", session_id=order["session_id"])
    assert (follow["intent"], follow["sub_intent"], follow["source"]) == (
        "ORDER",
        "ORDER_RATIONALE",
        "SESSION",
    )
    # After a proposal the question is about that proposal: its stockout and promotion flags.
    expected = {"follow_up": "why"}
    if has_draft:
        expected["active_draft_id"] = context["active_draft_id"]
    assert follow["trace"]["params"] == expected


@pytest.mark.parametrize(
    ("message", "intent", "ignored", "params"),
    [
        ("비 오는 날 매출 어때?", "SALES_COMPARISON", [("condition", "날씨")], {"metric": "sales"}),
        ("오후에 재고 확인", "PRODUCTION", [("condition", "오후")], {}),
        (
            "소금빵 얼마나 팔렸어?",
            "SALES_COMPARISON",
            [("product_name", "소금빵")],
            {"product_name": "소금빵"},
        ),
        ("납품 일정 알려줘", "ORDER", [("condition", "납품 일정")], {}),
        ("배송 일정 알려줘", "ORDER", [("condition", "배송 일정")], {}),
    ],
)
async def test_operational_query_only_reports_conditions_it_received(
    client, message, intent, ignored, params
):
    reply = await ask(client, message)
    assert reply["intent"] == intent
    assert reply["trace"]["params"] == params
    assert [(item["name"], item["value"]) for item in reply["trace"]["ignored_params"]] == ignored


@pytest.mark.parametrize("unavailable", [False, True], ids=["mock-abstains", "upstream-timeout"])
async def test_english_defaults_after_an_undecided_llm_stage(app, client, monkeypatch, unavailable):
    if unavailable:

        async def timeout(**kwargs):
            raise TimeoutError

        monkeypatch.setattr(app.state.llm, "complete", timeout)
    for message, intent in [
        ("inventory", "PRODUCTION"),
        ("stock", "PRODUCTION"),
        ("trend", "TREND"),
        ("sales trend", "TREND"),
        ("daily sales", "DAILY_SUMMARY"),
        ("revenue", "SALES_COMPARISON"),
        ("livestock", "FAQ"),
        ("trending", "FAQ"),
        ("AB12", "FAQ"),
    ]:
        reply = await ask(client, message)
        assert (reply["intent"], reply["source"]) == (intent, "FALLBACK")
        llm = reply["trace"]["llm"]
        if message == "AB12":
            assert llm is None
        else:
            assert llm["called"]
            assert llm.get("error") == ("TimeoutError" if unavailable else None)


async def test_unknown_item_notice_is_confined_to_the_query_with_the_product_slot(client):
    first = await ask(client, "카스테라 재고 알려줘")
    assert first["trace"]["params"] == {}
    assert first["trace"]["ignored_params"] == [
        {
            "name": "product_name",
            "value": "카스테라",
            "reason": "‘카스테라’는 상품 목록에 없습니다",
        }
    ]
    follow = await ask(client, "근거 보여줘", session_id=first["session_id"])
    assert follow["trace"]["params"] == {"follow_up": "why"}
    assert follow["trace"]["ignored_params"] == []
