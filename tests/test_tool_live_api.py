"""``LLM_MODE=live`` through the chat API, with the model endpoint scripted.

The model's side of function calling is played by an ``httpx.MockTransport``:
it returns the tool calls a model would, and records what it was sent. The
tools, the guard, the limits and the database are the real ones. No test
opens a network connection.
"""

from __future__ import annotations

import json

import httpx
import pytest
from sqlalchemy import select

from app.db.models import Order
from tests.conftest import HQ, OWNER, STORE, http_client, running_app

LIVE = {
    "LLM_MODE": "live",
    "LLM_ALLOW_EMPTY_API_KEY": True,
    "OPENAI_BASE_URL": "http://test/v1",
    "OPENAI_MODEL": "test-model",
}
# No rule and no page context matches this one, so in live mode the model is asked.
UNRULED = "요즘 손님 반응 어때?"
HQ_TOOLS = {"get_hq_summary", "get_hq_store_ranking"}


def tool_calls(*calls: tuple[str, object]) -> httpx.Response:
    """A model reply that asks for tools. Arguments may be a dict or a raw string."""

    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": f"call_{index}",
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": arguments
                                    if isinstance(arguments, str)
                                    else json.dumps(arguments, ensure_ascii=False),
                                },
                            }
                            for index, (name, arguments) in enumerate(calls, start=1)
                        ],
                    }
                }
            ]
        },
    )


def text(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


class Model:
    """Replies in order and keeps every request body it received."""

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append(body)
        assert self.replies, f"unexpected model request: {body.get('messages', [])[-1]}"
        reply = self.replies.pop(0)
        return reply(body) if callable(reply) else reply

    @property
    def planning(self) -> list[dict]:
        return [body for body in self.requests if "tools" in body]


async def chat(database_url, clock, model: Model, message: str, *, headers=OWNER, **overrides):
    """Send one message to a live-mode app. Returns the reply and the order rows around it."""

    settings = {**LIVE, **overrides}
    transport = httpx.MockTransport(model)

    async def order_rows(app) -> list:
        async with app.state.session_factory() as session:
            rows = await session.execute(
                select(Order.id, Order.status, Order.version, Order.total_quantity).order_by(
                    Order.id
                )
            )
            return list(rows.all())

    async with (
        running_app(database_url, clock, llm_transport=transport, **settings) as app,
        http_client(app) as client,
    ):
        before = await order_rows(app)
        response = await client.post(
            "/api/v1/chat", headers=headers, json={"store_id": STORE, "message": message}
        )
        assert response.status_code == 200, response.text
        return response.json(), (before, await order_rows(app))


def offered(body: dict) -> set[str]:
    return {tool["function"]["name"] for tool in body["tools"]}


async def test_the_model_picks_the_tools_and_the_answer_comes_from_their_output(
    database_url, clock
):
    model = Model(
        tool_calls(("get_sales_trend", {"relative_period": "this_week"})),
        text("이번 주 매출은 99,999,999원으로 크게 올랐습니다."),
    )
    body, _ = await chat(database_url, clock, model, UNRULED)

    assert (body["execution_mode"], body["source"], body["intent"]) == (
        "tool_agent",
        "TOOL_AGENT",
        "TREND",
    )
    assert body["trace"]["tool_agent"] == {
        "planner": "live",
        "steps": 2,
        "stop_reason": "completed",
        "max_steps": 4,
        "max_tool_calls": 6,
        "error": None,
        "gate_reason": "unmatched",
        "handled": True,
    }
    assert [step["stage"] for step in body["trace"]["steps"]] == [
        "SESSION",
        "RULE",
        "CONTEXT",
        "TOOL",
    ]
    call = body["trace"]["tool_calls"][0]
    assert (call["tool"], call["status"], call["arguments"]) == (
        "get_sales_trend",
        "PASS",
        {"relative_period": "this_week"},
    )
    # The wording is the fixed one written from the tool output. What the model said
    # at the end, figure included, is not shown: summaries are off by default.
    assert "99,999,999" not in body["answer"]
    output = body["data"]["tools"][0]["output"]
    assert output["status"] == "ok" and output["days"]
    assert body["trace"]["nlg"]["enabled"] is False

    first, second = model.requests
    assert first["tool_choice"] == "auto" and "response_format" not in first
    assert len(offered(first)) == 12 and not HQ_TOOLS & offered(first)
    assert [message["role"] for message in first["messages"]] == ["system", "user"]
    assert first["messages"][1]["content"].endswith(f"질의: {UNRULED}")
    # The second request carries the tool result back, tied to the call that asked for it.
    result = second["messages"][-1]
    assert (result["role"], result["tool_call_id"]) == ("tool", "call_1")
    assert json.loads(result["content"]) == output


async def test_an_endpoint_without_tool_calling_falls_back_to_classification(database_url, clock):
    def no_tools(body: dict) -> httpx.Response:
        assert "tools" in body
        return httpx.Response(400, json={"error": {"message": "tools is not supported"}})

    model = Model(no_tools, text('{"intent": "TREND", "confidence": 0.9, "params": {}}'))
    body, _ = await chat(database_url, clock, model, UNRULED)

    assert (body["execution_mode"], body["source"], body["intent"]) == (
        "legacy_classifier",
        "LLM",
        "TREND",
    )
    assert body["trace"]["tool_agent"]["stop_reason"] == "tools_unsupported"
    assert body["trace"]["tool_agent"]["handled"] is False
    assert body["trace"]["tool_calls"] == []
    assert "TOOL" not in [step["stage"] for step in body["trace"]["steps"]]
    assert body["trace"]["llm"]["guard"]["verdict"] == "PASS"
    # One refused request with tools, then the single guarded JSON classification.
    assert len(model.requests) == 2 and "tools" not in model.requests[1]
    assert "tools is not supported" not in str(body)


async def test_a_store_owner_call_of_a_head_office_tool_is_blocked(database_url, clock):
    model = Model(
        tool_calls(("get_hq_summary", {})),
        tool_calls(("get_sales_comparison", {})),
        text("끝"),
    )
    body, _ = await chat(database_url, clock, model, "전체 점포 매출 비교해줘")

    assert not HQ_TOOLS & offered(model.requests[0])
    blocked, passed = body["trace"]["tool_calls"]
    assert (blocked["tool"], blocked["status"], blocked["reason"]) == (
        "get_hq_summary",
        "BLOCK",
        "tool_not_allowed",
    )
    assert (passed["tool"], passed["status"]) == ("get_sales_comparison", "PASS")
    # The model is told why, and so is the user.
    refused = json.loads(model.requests[1]["messages"][-1]["content"])
    assert refused["error"] == "tool_not_allowed"
    assert [entry["tool"] for entry in body["data"]["tools"]] == ["get_sales_comparison"]
    assert "본사 권한에서만" in body["answer"] and "get_hq_summary" in body["answer"]


async def test_head_office_is_offered_and_may_call_the_all_store_tools(database_url, clock):
    model = Model(
        tool_calls(("get_hq_summary", {}), ("get_hq_store_ranking", {"metric": "sales_amount"})),
        text("끝"),
    )
    body, _ = await chat(database_url, clock, model, "전체 점포 매출 비교해줘", headers=HQ)
    assert HQ_TOOLS <= offered(model.requests[0]) and len(offered(model.requests[0])) == 14
    assert [call["status"] for call in body["trace"]["tool_calls"]] == ["PASS", "PASS"]
    assert body["intent"] == "HQ_OVERVIEW"


async def test_invalid_arguments_are_fed_back_for_one_repair(database_url, clock):
    model = Model(
        tool_calls(("get_product_ranking", {"order": "worst", "sort": "asc"})),
        tool_calls(("get_product_ranking", {"order": "bottom"})),
        text("끝"),
    )
    body, _ = await chat(database_url, clock, model, "제일 안 팔리는 메뉴 알려줘")

    first, second = body["trace"]["tool_calls"]
    assert (first["status"], first["reason"], first["repaired"]) == (
        "BLOCK",
        "invalid_arguments",
        False,
    )
    assert (second["status"], second["repaired"]) == ("PASS", True)
    feedback = json.loads(model.requests[1]["messages"][-1]["content"])
    assert feedback["error"] == "invalid_arguments"
    # Which fields were wrong is fed back; the values the model sent are not echoed.
    assert "order" in feedback["detail"] and "sort" in feedback["detail"]
    assert "worst" not in feedback["detail"]
    assert body["trace"]["tool_agent"]["stop_reason"] == "completed"
    # A call that was repaired is not reported to the user as a failure.
    assert body["trace"]["ignored_params"] == []
    assert "판매 하위" in body["answer"]


async def test_a_second_invalid_call_ends_the_turn(database_url, clock):
    model = Model(
        tool_calls(("get_product_ranking", {"order": "worst"})),
        tool_calls(("get_product_ranking", "{not json")),
    )
    body, _ = await chat(database_url, clock, model, "제일 안 팔리는 메뉴 알려줘")
    assert [call["reason"] for call in body["trace"]["tool_calls"]] == ["invalid_arguments"] * 2
    assert body["trace"]["tool_agent"]["stop_reason"] == "invalid_arguments"
    # The model is not asked a third time, and nothing is made up in place of a result.
    assert len(model.requests) == 2
    assert body["data"] == {"tools": []} and body["actions"] == []
    assert "실행하지 못했습니다" in body["answer"]


async def test_the_limits_hold_whatever_the_model_asks_for(database_url, clock):
    many = tool_calls(*[("get_sales_trend", {})] * 8)
    body, _ = await chat(database_url, clock, Model(many), UNRULED)
    statuses = [(call["status"], call["reason"]) for call in body["trace"]["tool_calls"]]
    assert statuses == [("PASS", None)] * 6 + [("BLOCK", "max_tool_calls")] * 2
    assert body["trace"]["tool_agent"]["stop_reason"] == "max_tool_calls"
    assert "상한" in body["answer"]

    endless = Model(*[tool_calls(("get_sales_trend", {}))] * 4)
    body, _ = await chat(database_url, clock, endless, UNRULED)
    # Four planning steps and no fifth request, even though the model never stopped.
    assert len(endless.requests) == 4
    assert body["trace"]["tool_agent"]["stop_reason"] == "max_steps"
    assert len(body["trace"]["tool_calls"]) == 4


@pytest.mark.parametrize(
    "name", ["confirm_order", "create_order_draft", "patch_order_draft", "ack_alert", "scan_alerts"]
)
async def test_a_write_tool_does_not_exist_for_the_model_to_call(database_url, clock, name):
    model = Model(tool_calls((name, {"draft_order_id": "x"})), text("끝"))
    body, (before, after) = await chat(database_url, clock, model, UNRULED)
    assert name not in offered(model.planning[0])
    (call,) = body["trace"]["tool_calls"]
    assert (call["tool"], call["status"], call["reason"]) == (name, "BLOCK", "unknown_tool")
    assert body["actions"] == []
    assert before and after == before


async def test_deterministic_stages_never_reach_the_model(database_url, clock):
    for message in ("원가 알려줘", "안녕", "오늘 매출 어때", "추천 주문 보여줘"):
        model = Model()
        body, _ = await chat(database_url, clock, model, message)
        assert body["execution_mode"] == "fast_path"
        assert model.requests == []


async def test_a_model_outage_falls_back_without_leaking_details(database_url, clock):
    model = Model(*[httpx.Response(503, text="upstream detail")] * 2)
    body, _ = await chat(database_url, clock, model, UNRULED)
    assert body["trace"]["tool_agent"]["stop_reason"] == "llm_error"
    assert body["trace"]["tool_agent"]["error"] == "LLMGatewayError"
    assert body["trace"]["tool_agent"]["handled"] is False
    assert body["execution_mode"] == "fallback"
    assert "upstream detail" not in str(body) and "http://test" not in str(body)


# ── optional grounded summary ────────────────────────────────────────────

WASTE = "전주 대비 폐기량 알려줘"


async def summarized(database_url, clock, write_summary):
    """Ask the waste question with summaries on; ``write_summary`` gets the tool output."""

    seen: dict = {}

    def summary(body: dict) -> httpx.Response:
        assert "tools" not in body and "response_format" not in body
        prompt = body["messages"][1]["content"]
        seen["output"] = json.loads(prompt[prompt.index("[") :])[0]["output"]
        return text(write_summary(seen["output"]))

    model = Model(
        tool_calls(("get_waste_summary", {"relative_period": "this_week"})), text("끝"), summary
    )
    body, _ = await chat(database_url, clock, model, WASTE, LLM_ENABLE_NLG_SUMMARY=True)
    return body, seen["output"], model


async def test_a_summary_whose_figures_are_in_the_tool_output_is_used(database_url, clock):
    def grounded(output: dict) -> str:
        return (
            f"이번 주 폐기 수량은 {output['waste_qty']}개입니다. "
            f"지난주 같은 기간에는 {output['previous_waste_qty']}개였습니다."
        )

    body, output, model = await summarized(database_url, clock, grounded)
    assert body["answer"] == grounded(output)
    assert body["trace"]["nlg"]["enabled"] is True and body["trace"]["nlg"]["used"] is True
    assert body["trace"]["nlg"]["fallback_reason"] is None
    assert len(model.requests) == 3


async def test_a_summary_with_a_figure_from_nowhere_is_replaced(database_url, clock):
    def invented(output: dict) -> str:
        return f"이번 주 폐기 수량은 {output['waste_qty']}개이고 손실액은 987,654원입니다."

    body, output, _ = await summarized(database_url, clock, invented)
    nlg = body["trace"]["nlg"]
    assert (nlg["enabled"], nlg["used"], nlg["fallback_reason"]) == (
        True,
        False,
        "ungrounded_numbers",
    )
    assert nlg["ungrounded_tokens"] == ["987,654"]
    # The fixed wording is shown instead, with only figures the tool returned.
    assert "987,654" not in body["answer"]
    assert f"폐기 수량은 {output['waste_qty']:,}개" in body["answer"]


async def test_a_summary_claiming_a_change_is_replaced(database_url, clock):
    body, _, _ = await summarized(
        database_url, clock, lambda output: "폐기를 줄이도록 발주 초안에 반영했습니다."
    )
    assert body["trace"]["nlg"]["fallback_reason"] == "state_claim"
    assert "반영했습니다" not in body["answer"]


async def test_summaries_stay_off_unless_switched_on(database_url, clock):
    model = Model(tool_calls(("get_waste_summary", {})), text("끝"))
    body, _ = await chat(database_url, clock, model, WASTE)
    assert body["trace"]["nlg"]["enabled"] is False
    assert len(model.requests) == 2
