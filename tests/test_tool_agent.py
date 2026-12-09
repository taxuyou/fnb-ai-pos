"""Bounded tool turns with local test handlers and a scripted function-calling endpoint."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.tool_schemas import ToolModel
from app.agents.tools import (
    HQ_ADMIN,
    HQ_ONLY,
    STORE_OWNER,
    ToolContext,
    ToolRegistry,
    ToolSpec,
    build_registry,
)
from app.db.models import Store
from app.db.session import create_engine, create_session_factory
from app.orchestration.tool_orchestrator import BoundedToolOrchestrator, LiveToolPlanner, ToolGuard
from app.orchestration.tool_prompt import (
    TOOL_PROMPT_VERSION,
    TOOL_SYSTEM_PROMPT,
    build_tool_user_prompt,
)
from app.orchestration.tool_types import (
    BLOCK,
    MAX_STEPS,
    MAX_TOOL_CALLS,
    PASS,
    STOP_COMPLETED,
    STOP_DECLINED,
    STOP_INVALID_ARGUMENTS,
    STOP_LLM_ERROR,
    STOP_MAX_STEPS,
    STOP_MAX_TOOL_CALLS,
    STOP_TOOLS_UNSUPPORTED,
    ComposedReply,
    NlgResult,
    PlannedCall,
    PlanStep,
    TurnState,
    nlg_off_trace,
)
from app.services.llm import LLMGatewayError, OpenAICompatGateway, ToolsUnsupported

READ = "get_sales_comparison"


class ReadInput(ToolModel):
    count: int = 1


class ReadOutput(ToolModel):
    count: int
    day: date


@pytest.fixture
def state():
    return TurnState(
        "매출을 조회해 주세요.", "S001", STORE_OWNER, date(2025, 3, 12), date(2025, 3, 11)
    )


@pytest.fixture
async def context(state):
    async with AsyncSession() as session:
        yield ToolContext(session, state.store_id, state.role, state.today, state.latest_biz_date)


@pytest.fixture
def handler():
    async def read(context, args):
        return ReadOutput(count=args.count, day=context.today)

    return AsyncMock(side_effect=read)


@pytest.fixture
def registry(handler):
    return ToolRegistry(
        [
            ToolSpec(READ, "매출 조회", ReadInput, ReadOutput, handler),
            ToolSpec("get_hq_summary", "본사 요약", ReadInput, ReadOutput, handler, roles=HQ_ONLY),
            ToolSpec(
                "get_hq_store_ranking", "점포 순위", ReadInput, ReadOutput, handler, roles=HQ_ONLY
            ),
        ]
    )


@pytest.fixture
def composer():
    return Mock(return_value=ComposedReply("조회 결과입니다."))


class ScriptedPlanner:
    name = "scripted"

    def __init__(self, *steps):
        self.next_step = AsyncMock(side_effect=steps)
        self.start = Mock(return_value=self)


def test_no_write_tools_registered():
    registry = build_registry()
    assert set(registry.names()) == {
        "resolve_products",
        READ,
        "get_channel_breakdown",
        "get_sales_trend",
        "get_product_ranking",
        "get_waste_summary",
        "get_inventory_cover",
        "get_order_options",
        "compare_holiday_sales",
        "get_active_draft",
        "propose_order_draft",
        "propose_draft_patch",
        "get_hq_summary",
        "get_hq_store_ranking",
    }
    forbidden = (
        "create",
        "patch",
        "update",
        "confirm",
        "check_risk",
        "ack",
        "scan",
        "delete",
        "save",
        "write",
    )
    for name in registry.names():
        assert not name.startswith(forbidden)
        assert registry.get(name).read_only
        assert registry.get(name).kind in {"read", "propose"}
    hq_tools = {"get_hq_summary", "get_hq_store_ranking"}
    for role in (STORE_OWNER, HQ_ADMIN):
        expected = set(registry.names())
        if role == STORE_OWNER:
            expected -= hq_tools
        assert {s.name for s in registry.for_role(role)} == expected
        assert {t["function"]["name"] for t in registry.openai_tools(role)} == expected
    directory = Path(__file__).resolve().parents[1] / "app" / "agents"
    paths = list(directory.glob("tool_handlers*.py"))
    assert paths
    for path in paths:
        source = path.read_text(encoding="utf-8")
        for operation in (
            "session.add(",
            ".commit(",
            ".flush(",
            ".delete(",
            ".merge(",
            "insert(",
            "update(",
        ):
            assert operation not in source, (path.name, operation)


@pytest.mark.parametrize(
    ("name", "args", "reason", "detail"),
    [
        ("missing", {}, "unknown_tool", "missing"),
        ("get_hq_summary", {}, "tool_not_allowed", "get_hq_summary"),
        (READ, {"unused": "private value"}, "invalid_arguments", "unused"),
        (READ, "private value", "invalid_arguments", "JSON object"),
    ],
)
async def test_guard_refusals_before_handler(
    context, registry, handler, name, args, reason, detail
):
    record = await ToolGuard(registry).run(context, PlannedCall(name, args, "c1"), step=2, order=3)
    assert (record.status, record.reason, record.arguments) == (BLOCK, reason, args)
    assert (record.call_id, record.step, record.order) == ("c1", 2, 3)
    assert detail in record.detail
    assert "private value" not in record.detail
    assert record.duration_ms >= 0
    handler.assert_not_awaited()


async def test_guard_sanitizes_handler_errors(context, registry, handler):
    handler.side_effect = RuntimeError("private value")
    record = await ToolGuard(registry).run(context, PlannedCall(READ), step=1, order=1)
    assert (record.status, record.reason, record.detail) == (BLOCK, "tool_error", "RuntimeError")
    assert record.output is None


@pytest.mark.parametrize("operation", ["add_and_read", "add_and_raise", "edit", "delete"])
async def test_guard_rolls_back_writes(database_url, context, operation):
    engine = create_engine(database_url)
    factory = create_session_factory(engine)
    try:
        async with factory() as session:
            original = await session.get(Store, "S001")
            name = original.name

            async def write(ctx, args):
                if operation == "edit":
                    original.name = "변경한 점포"
                elif operation == "delete":
                    await ctx.session.delete(original)
                else:
                    ctx.session.add(Store(id="TEST", name="테스트 점포", region="테스트"))
                    if operation == "add_and_raise":
                        raise RuntimeError("private value")
                    await ctx.session.scalars(select(Store))
                return ReadOutput(count=1, day=ctx.today)

            guard = ToolGuard(ToolRegistry([ToolSpec(READ, "조회", ReadInput, ReadOutput, write)]))
            record = await guard.run(
                replace(context, session=session), PlannedCall(READ), step=1, order=1
            )
            assert (record.status, record.reason, record.detail) == (
                BLOCK,
                "tool_error",
                "write_attempt",
            )
            assert record.output is None
            await session.commit()
        async with factory() as session:
            assert await session.get(Store, "TEST") is None
            assert (await session.get(Store, "S001")).name == name
    finally:
        await engine.dispose()


@pytest.mark.parametrize("summary_fails", [False, True])
async def test_guard_pass_json_and_optional_summary(context, registry, summary_fails):
    summarize = Mock(return_value="매출 조회", side_effect=ValueError if summary_fails else None)
    record = await ToolGuard(registry, summarize).run(context, PlannedCall(READ), step=1, order=1)
    assert record.status == PASS
    assert record.output == {"count": 1, "day": context.today.isoformat()}
    summarize.assert_called_once_with(READ, record.output)
    assert record.summary == ("" if summary_fails else "매출 조회")
    assert record.duration_ms == round(record.duration_ms, 3) >= 0


async def test_completed_turn_passes_previous_records_and_notices(
    state, context, registry, composer
):
    initial = {"name": "category", "value": "기타", "reason": "분류를 찾지 못했습니다."}
    final = {"name": "limit", "value": 20, "reason": "조회 범위를 넘었습니다."}
    planner = ScriptedPlanner(
        PlanStep([PlannedCall(READ)], notices=[initial]), PlanStep(notices=[final])
    )
    outcome = await BoundedToolOrchestrator(registry, composer).run(planner, state, context)
    assert outcome.handled and outcome.stop_reason == STOP_COMPLETED
    assert outcome.planner == planner.name and outcome.steps == 2
    assert (outcome.max_steps, outcome.max_tool_calls) == (MAX_STEPS, MAX_TOOL_CALLS)
    planner.start.assert_called_once_with(state, registry.for_role(state.role))
    assert planner.next_step.await_args_list == [call([]), call(outcome.records)]
    composer.assert_called_once_with(state, outcome.records, STOP_COMPLETED, [initial, final])
    assert outcome.reply == composer.return_value
    assert outcome.nlg == nlg_off_trace()


@pytest.mark.parametrize("first", [PlanStep(), PlanStep([PlannedCall(READ)], declined=True)])
async def test_declined_skips_tools_and_composition(
    state, context, registry, handler, composer, first
):
    outcome = await BoundedToolOrchestrator(registry, composer).run(
        ScriptedPlanner(first), state, context
    )
    assert not outcome.handled and outcome.stop_reason == STOP_DECLINED and outcome.steps == 1
    assert not outcome.records and outcome.reply is None
    handler.assert_not_awaited()
    composer.assert_not_called()


async def test_step_limit(state, context, registry, composer):
    step = PlanStep([PlannedCall(READ)])
    planner = ScriptedPlanner(*([step] * (MAX_STEPS + 1)))
    outcome = await BoundedToolOrchestrator(registry, composer).run(planner, state, context)
    assert outcome.handled and outcome.stop_reason == STOP_MAX_STEPS
    assert planner.next_step.await_count == outcome.steps == len(outcome.records) == 4


async def test_call_limit_counts_blocks_and_records_overflow(
    state, context, registry, handler, composer
):
    planner = ScriptedPlanner(
        PlanStep([PlannedCall("missing")]),
        PlanStep([PlannedCall(READ) for _ in range(MAX_TOOL_CALLS + 1)]),
    )
    outcome = await BoundedToolOrchestrator(registry, composer).run(planner, state, context)
    assert outcome.stop_reason == STOP_MAX_TOOL_CALLS and outcome.steps == 2
    assert handler.await_count == 5
    assert [r.order for r in outcome.records] == list(range(1, 9))
    assert [(r.step, r.status, r.reason) for r in outcome.records[6:]] == [
        (2, BLOCK, STOP_MAX_TOOL_CALLS)
    ] * 2
    composer.assert_called_once_with(state, outcome.records, STOP_MAX_TOOL_CALLS, [])


async def test_exact_custom_call_limit_stops_without_replanning(state, context, registry, composer):
    planner = ScriptedPlanner(PlanStep([PlannedCall(READ)]))
    outcome = await BoundedToolOrchestrator(registry, composer, max_steps=2, max_tool_calls=1).run(
        planner, state, context
    )
    assert (outcome.max_steps, outcome.max_tool_calls) == (2, 1)
    assert outcome.stop_reason == STOP_MAX_TOOL_CALLS and planner.next_step.await_count == 1


@pytest.mark.parametrize(
    ("name", "error", "handled", "stop"),
    [
        (READ, LLMGatewayError, True, STOP_LLM_ERROR),
        ("missing", TimeoutError, False, STOP_LLM_ERROR),
        (READ, ToolsUnsupported, False, STOP_TOOLS_UNSUPPORTED),
    ],
)
async def test_planner_error_after_calls(
    state, context, registry, composer, name, error, handled, stop
):
    planner = ScriptedPlanner(PlanStep([PlannedCall(name)]), error("private value"))
    outcome = await BoundedToolOrchestrator(registry, composer).run(planner, state, context)
    assert (outcome.handled, outcome.stop_reason, outcome.steps) == (handled, stop, 2)
    assert outcome.error == (error.__name__ if stop == STOP_LLM_ERROR else None)
    if handled:
        composer.assert_called_once_with(state, outcome.records, stop, [])
    else:
        composer.assert_not_called()


async def test_repair_is_available_only_once_across_steps(state, context, registry, composer):
    invalid = PlanStep([PlannedCall(READ, {"invalid": 1})])
    planner = ScriptedPlanner(invalid, PlanStep([PlannedCall(READ)]), invalid)
    outcome = await BoundedToolOrchestrator(registry, composer).run(planner, state, context)
    assert outcome.stop_reason == STOP_INVALID_ARGUMENTS and outcome.steps == 3
    assert [(r.status, r.repaired) for r in outcome.records] == [
        (BLOCK, False),
        (PASS, True),
        (BLOCK, False),
    ]


@pytest.mark.parametrize(
    ("active", "passed", "actions", "fails"),
    [
        (False, True, [], False),
        (True, False, [], False),
        (True, True, [], False),
        (True, True, [{"type": "proposal"}], False),
        (True, True, [], True),
    ],
)
async def test_nlg_receives_only_verified_outputs(
    state, context, registry, composer, active, passed, actions, fails
):
    calls = [PlannedCall("missing")]
    if passed:
        calls.append(PlannedCall(READ))
    planner = ScriptedPlanner(PlanStep(calls), PlanStep())
    fixed = composer.return_value.answer
    composer.return_value.actions = actions
    trace = {**nlg_off_trace(), "enabled": True, "used": True}
    nlg = Mock(active=active)
    nlg.summarize = AsyncMock(
        return_value=NlgResult("요약입니다.", trace), side_effect=ValueError if fails else None
    )
    outcome = await BoundedToolOrchestrator(registry, composer, nlg=nlg).run(
        planner, state, context
    )
    assert outcome.handled
    composer.assert_called_once_with(state, outcome.records, STOP_COMPLETED, [])
    if not (active and passed):
        nlg.summarize.assert_not_awaited()
        assert outcome.nlg == nlg_off_trace() and outcome.reply.answer == fixed
    else:
        nlg.summarize.assert_awaited_once_with(
            state.message,
            [{"tool": READ, "output": outcome.records[1].output}],
            fallback=fixed,
            append_fallback=bool(actions),
        )
        if fails:
            assert outcome.reply.answer == fixed
            assert (
                outcome.nlg["enabled"]
                and not outcome.nlg["used"]
                and outcome.nlg["fallback_reason"] == "error"
            )
        else:
            assert outcome.reply.answer == "요약입니다." and outcome.nlg == trace


def _message(**message):
    return httpx.Response(200, json={"choices": [{"message": message}]})


def _function(call_id, name=READ, arguments="{}"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": arguments}}


@pytest.fixture
def run_live(state, context, registry, composer):
    async def run(*responses, role=STORE_OWNER):
        requests = []
        replies = iter(responses)

        def respond(request):
            requests.append(json.loads(request.content))
            response = next(replies)
            if isinstance(response, Exception):
                raise response
            return response

        gateway = OpenAICompatGateway(
            api_key=None,
            allow_empty_api_key=True,
            base_url="http://test/v1",
            model="local-model",
            transport=httpx.MockTransport(respond),
        )
        try:
            outcome = await BoundedToolOrchestrator(registry, composer).run(
                LiveToolPlanner(gateway, registry),
                replace(state, role=role),
                replace(context, role=role),
            )
        finally:
            await gateway.close()
        return outcome, requests

    return run


@pytest.mark.parametrize("role", [STORE_OWNER, HQ_ADMIN])
async def test_live_messages_role_scoping_and_call_ids(run_live, registry, handler, role):
    calls = [_function("c1", arguments='{"count": 2}'), _function("c2", name="get_hq_summary")]
    outcome, requests = await run_live(
        _message(tool_calls=calls), _message(content="자유 응답"), role=role
    )
    assert (outcome.planner, outcome.steps, outcome.stop_reason) == ("live", 2, STOP_COMPLETED)
    assert outcome.handled and outcome.reply.answer == "조회 결과입니다."
    first, second = requests
    assert first["tools"] == second["tools"] == registry.openai_tools(role)
    assert first["tool_choice"] == "auto" and "response_format" not in first
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert first["messages"][0]["content"] == TOOL_SYSTEM_PROMPT
    assert first["messages"][1]["content"].endswith("질의: 매출을 조회해 주세요.")
    assert second["messages"][:2] == first["messages"]
    assistant, sales, hq = second["messages"][2:]
    assert assistant == {"role": "assistant", "content": None, "tool_calls": calls}
    assert sales["role"] == hq["role"] == "tool"
    assert (sales["tool_call_id"], hq["tool_call_id"]) == ("c1", "c2")
    assert json.loads(sales["content"]) == outcome.records[0].output
    hq_definitions = {"get_hq_summary", "get_hq_store_ranking"}
    tool_names = {tool["function"]["name"] for tool in first["tools"]}
    if role == STORE_OWNER:
        assert hq_definitions.isdisjoint(tool_names)
        assert json.loads(hq["content"]) == {
            "error": "tool_not_allowed",
            "detail": "get_hq_summary",
        }
        assert outcome.records[1].status == BLOCK and handler.await_count == 1
    else:
        assert hq_definitions <= tool_names
        assert json.loads(hq["content"]) == outcome.records[1].output
        assert outcome.records[1].status == PASS and handler.await_count == 2


@pytest.mark.parametrize("invalid", ['{"count": "private value"}', '{"count":'])
@pytest.mark.parametrize("fixed", [True, False])
async def test_live_repair_replays_error_and_limits_retries(run_live, invalid, fixed):
    retry = '{"count": 3}' if fixed else invalid
    responses = [
        _message(tool_calls=[_function("first", arguments=invalid)]),
        _message(tool_calls=[_function("retry", arguments=retry)]),
    ]
    if fixed:
        responses.append(_message(content="완료"))
    outcome, requests = await run_live(*responses)
    assert len(requests) == outcome.steps == (3 if fixed else 2)
    first, second = outcome.records
    assert (first.status, first.reason, first.repaired) == (BLOCK, STOP_INVALID_ARGUMENTS, False)
    assert first.detail and "private value" not in first.detail
    if invalid.endswith(":"):
        assert first.arguments == invalid
    assistant, tool = requests[1]["messages"][-2:]
    assert assistant["tool_calls"][0]["function"]["arguments"] == invalid
    assert tool["role"] == "tool" and tool["tool_call_id"] == "first"
    assert json.loads(tool["content"]) == {"error": "invalid_arguments", "detail": first.detail}
    assert second.call_id == "retry" and second.repaired
    if fixed:
        assert second.status == PASS and second.output["count"] == 3
        assert outcome.stop_reason == STOP_COMPLETED
    else:
        assert (
            second.status == BLOCK
            and second.reason == outcome.stop_reason == STOP_INVALID_ARGUMENTS
        )


@pytest.mark.parametrize(
    ("response", "attempts", "reason", "error"),
    [
        (httpx.Response(400), 1, STOP_TOOLS_UNSUPPORTED, None),
        (httpx.Response(503), 2, STOP_LLM_ERROR, "LLMGatewayError"),
        (httpx.ReadTimeout("private value"), 2, STOP_LLM_ERROR, "LLMTimeout"),
        (_message(content="자유 응답"), 1, STOP_DECLINED, None),
        (_message(content=None, tool_calls=None), 1, STOP_DECLINED, None),
    ],
)
async def test_live_fallbacks(run_live, composer, response, attempts, reason, error):
    outcome, requests = await run_live(*([response] * attempts))
    assert len(requests) == attempts and outcome.steps == 1
    assert not outcome.handled and outcome.stop_reason == reason and outcome.error == error
    assert outcome.reply is None and outcome.nlg == nlg_off_trace()
    composer.assert_not_called()


def test_tool_prompt_context_and_budget(state):
    state.active_draft = {
        "id": "draft-1",
        "version": 4,
        "status": "DRAFT",
        "items": [{"name": "모닝빵", "quantity": 3}],
    }
    state.products = [
        {"name": "드립 커피", "is_orderable": False, "category": "음료"},
        {"name": "모닝빵", "is_orderable": True, "category": "빵"},
    ]
    state.recent_messages = [
        {"role": role, "content": f"대화 {i} {role}" + "가" * 200}
        for i in range(5)
        for role in ("user", "assistant")
    ]
    prompt = build_tool_user_prompt(state)
    for fragment in (
        "2025-03-12 (수)",
        "2025-03-11",
        "store_owner",
        "id=draft-1",
        "버전=4",
        "DRAFT",
        "모닝빵 3개",
        "드립 커피 (발주 불가, 음료)",
        "모닝빵 (발주 가능, 빵)",
        "사용자: 대화 1 user",
        "도우미: 대화 4 assistant",
    ):
        assert fragment in prompt
    assert "대화 0" not in prompt and "가" * 101 not in prompt
    assert TOOL_PROMPT_VERSION == "2026-12-10.1"
    state.products *= 200
    state.message = "매출\n조회"
    prompt = build_tool_user_prompt(state)
    assert len(prompt) <= 2400 and prompt.splitlines()[-1] == "질의: 매출 조회"
    assert len(build_tool_user_prompt(replace(state, message="가" * 3000))) == 2400
