"""Decision metadata, bounded diagnostic output and persisted conversation turns."""

import json
import logging

from sqlalchemy import select

from app.db.models import ChatMessage
from app.orchestration import rules
from app.orchestration.intent import STAGE_ORDER
from app.orchestration.prompt import PROMPT_VERSION
from tests.conftest import STORE
from tests.test_api_chat import ask


async def test_versions_candidate_rules_and_stage_timings_match_meta(client):
    reply = await ask(client, "주문 건수 추이 알려줘")
    trace = reply["trace"]
    assert trace["model"] == "mock"
    assert trace["prompt_version"] == PROMPT_VERSION
    assert trace["rules_version"] == rules.RULES_VERSION
    assert trace["matched_rules"] == [
        "sales.order_count_trend",
        "sales.order_count",
        "order.generic",
    ]
    assert list(trace["stage_durations_ms"]) == ["SESSION", "RULE"]
    assert all(duration >= 0 for duration in trace["stage_durations_ms"].values())
    meta = (await client.get("/api/v1/meta/pipeline")).json()
    assert meta["rules_version"] == trace["rules_version"]
    assert meta["stages"] == list(STAGE_ORDER)
    assert meta["rules"] == [{"name": rule.name, "intent": rule.intent} for rule in rules.RULES]


async def test_persisted_slots_and_trace_match_response(app, client):
    reply = await ask(client, "오후에 크루아상 빼고 주문해줘")
    async with app.state.session_factory() as session:
        turns = (
            await session.scalars(
                select(ChatMessage)
                .where(ChatMessage.store_id == STORE, ChatMessage.session_id == reply["session_id"])
                .order_by(ChatMessage.id)
            )
        ).all()
    assert [turn.role for turn in turns] == ["user", "assistant"]
    for turn in turns:
        assert turn.sub_intent == reply["sub_intent"] == "ORDER_EXCLUDE_ITEM"
        assert (
            turn.params_json
            == reply["trace"]["params"]
            == {"base_option": "last_week", "exclude_items": ["버터 크루아상"]}
        )
    assert turns[-1].trace_json == reply["trace"]
    assert turns[-1].trace_json["ignored_params"] == [
        {"name": "condition", "value": "오후", "reason": "오후 조건은 지원하지 않습니다"}
    ]
    assert reply["answer"].count("적용하지 않은 조건:") == 1


async def test_upstream_error_records_only_type_and_a_distinct_answer(app, client, monkeypatch):
    async def unavailable(**kwargs):
        raise TimeoutError("업스트림 상세 오류 내용")

    monkeypatch.setattr(app.state.llm, "complete", unavailable)
    reply = await ask(client, "요즘 손님 반응 어때?")
    assert reply["source"] == "FALLBACK"
    assert reply["trace"]["llm"]["error"] == "TimeoutError"
    assert reply["trace"]["response_reason"] == "llm_unavailable"
    assert "업스트림 상세 오류 내용" not in str(reply)
    assert "잠시 후" in reply["answer"]


async def test_request_log_is_one_structured_line_without_query_or_headers(client, caplog):
    caplog.set_level(logging.INFO, logger="app.orchestration.router")
    message = "오늘 매출 어때"
    reply = await ask(client, message)
    logs = [r.getMessage() for r in caplog.records if r.name == "app.orchestration.router"]
    assert len(logs) == 1
    assert "\n" not in logs[0]
    row = json.loads(logs[0])
    assert row == {
        "event": "chat_request",
        "store_id": STORE,
        "session_id": reply["session_id"],
        "intent": reply["intent"],
        "source": reply["source"],
        "mode": "fast_path",
        "stages": ["SESSION", "RULE"],
        "tools": [],
        "elapsed_ms": reply["trace"]["elapsed_ms"],
    }
