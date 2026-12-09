"""Validate read/propose calls and compose a turn from bounded planning steps."""

from __future__ import annotations

import json
from collections.abc import Sequence
from time import perf_counter
from typing import Any

from app.agents.tools import (
    InvalidArguments,
    ToolContext,
    ToolNotAllowed,
    ToolRegistry,
    ToolSpec,
    UnknownTool,
)
from app.orchestration.tool_prompt import TOOL_SYSTEM_PROMPT, build_tool_user_prompt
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
    Composer,
    GroundedSummary,
    PlannedCall,
    PlanningSession,
    PlanStep,
    Summarizer,
    ToolCallRecord,
    ToolOutcome,
    ToolPlanner,
    TurnState,
    nlg_off_trace,
)
from app.services.llm import OpenAICompatGateway, ToolsUnsupported


class ToolGuard:
    def __init__(self, registry: ToolRegistry, summarize: Summarizer | None = None) -> None:
        self.registry = registry
        self.summarize = summarize

    async def run(
        self,
        context: ToolContext,
        call: PlannedCall,
        *,
        step: int,
        order: int,
        repaired: bool = False,
    ) -> ToolCallRecord:
        started = perf_counter()
        record = ToolCallRecord(
            step, order, call.name, call.arguments, BLOCK, repaired=repaired, call_id=call.call_id
        )
        try:
            try:
                spec, payload = self.registry.validate(call.name, call.arguments, context.role)
            except (UnknownTool, ToolNotAllowed, InvalidArguments) as error:
                record.reason = error.reason
                record.detail = error.detail
                return record

            session = context.session
            try:
                # A SELECT after a pending write must not autoflush away the evidence.
                with session.no_autoflush:
                    result = await spec.handler(context, payload)
                if not isinstance(result, spec.output_model):
                    raise TypeError("unexpected tool output model")
                output = result.model_dump(mode="json")
            except Exception as error:
                record.reason = "tool_error"
                record.detail = type(error).__name__

            if session.new or session.dirty or session.deleted:
                await session.rollback()
                record.reason = "tool_error"
                record.detail = "write_attempt"
            elif record.reason:
                # A failed statement leaves PostgreSQL refusing the rest of the
                # transaction. Nothing has been written in it, so start a fresh one.
                await session.rollback()
            if record.reason:
                return record

            record.status = PASS
            record.output = output
            if self.summarize is not None:
                try:
                    record.summary = self.summarize(call.name, output)
                except Exception:
                    pass  # A trace label is optional; the verified output is still valid.
            return record
        finally:
            record.duration_ms = round((perf_counter() - started) * 1000, 3)


class BoundedToolOrchestrator:
    def __init__(
        self,
        registry: ToolRegistry,
        composer: Composer,
        *,
        summarize: Summarizer | None = None,
        nlg: GroundedSummary | None = None,
        max_steps: int = MAX_STEPS,
        max_tool_calls: int = MAX_TOOL_CALLS,
    ) -> None:
        self.registry = registry
        self.composer = composer
        self.guard = ToolGuard(registry, summarize)
        self.nlg = nlg
        self.max_steps = max_steps
        self.max_tool_calls = max_tool_calls

    async def run(
        self, planner: ToolPlanner, state: TurnState, context: ToolContext
    ) -> ToolOutcome:
        outcome = ToolOutcome(
            handled=True,
            stop_reason=STOP_MAX_STEPS,
            planner=planner.name,
            nlg=nlg_off_trace(),
            max_steps=self.max_steps,
            max_tool_calls=self.max_tool_calls,
        )
        notices: list[dict[str, Any]] = []
        previous: list[ToolCallRecord] = []
        session = None
        repairing = False
        repair_used = False
        for step in range(1, self.max_steps + 1):
            try:
                if session is None:
                    session = planner.start(state, self.registry.for_role(state.role))
                outcome.steps = step
                plan = await session.next_step(previous)
            except ToolsUnsupported:
                outcome.handled = False
                outcome.stop_reason = STOP_TOOLS_UNSUPPORTED
                break
            except Exception as error:
                outcome.handled = any(record.passed for record in outcome.records)
                outcome.stop_reason = STOP_LLM_ERROR
                outcome.error = type(error).__name__
                break

            notices.extend(plan.notices)
            if step == 1 and (plan.declined or not plan.calls):
                outcome.handled = False
                outcome.stop_reason = STOP_DECLINED
                break
            if not plan.calls:
                outcome.stop_reason = STOP_COMPLETED
                break

            previous = []
            for call in plan.calls:
                order = len(outcome.records) + 1
                if order > self.max_tool_calls:
                    record = ToolCallRecord(
                        step,
                        order,
                        call.name,
                        call.arguments,
                        BLOCK,
                        reason=STOP_MAX_TOOL_CALLS,
                        detail=f"limit={self.max_tool_calls}",
                        repaired=repairing,
                        call_id=call.call_id,
                    )
                else:
                    record = await self.guard.run(
                        context, call, step=step, order=order, repaired=repairing
                    )
                previous.append(record)
                outcome.records.append(record)
            if len(outcome.records) >= self.max_tool_calls:
                outcome.stop_reason = STOP_MAX_TOOL_CALLS
                break

            repairing = any(record.reason == STOP_INVALID_ARGUMENTS for record in previous)
            if repairing and repair_used:
                outcome.stop_reason = STOP_INVALID_ARGUMENTS
                break
            repair_used = repair_used or repairing

        if outcome.handled:
            outcome.reply = self.composer(state, outcome.records, outcome.stop_reason, notices)
            outcome.nlg = await self._summarize(state.message, outcome.records, outcome.reply)
        return outcome

    async def _summarize(
        self, message: str, records: list[ToolCallRecord], reply: ComposedReply
    ) -> dict[str, Any]:
        if self.nlg is None or not self.nlg.active:
            return nlg_off_trace()
        outputs = [
            {"tool": record.name, "output": record.output} for record in records if record.passed
        ]
        if not outputs:
            return nlg_off_trace()
        started = perf_counter()
        try:
            result = await self.nlg.summarize(
                message, outputs, fallback=reply.answer, append_fallback=bool(reply.actions)
            )
        except Exception:
            return {
                **nlg_off_trace(),
                "enabled": True,
                "fallback_reason": "error",
                "duration_ms": round((perf_counter() - started) * 1000, 3),
            }
        reply.answer = result.text
        return result.trace


class LiveToolPlanner:
    name = "live"

    def __init__(self, llm: OpenAICompatGateway, registry: ToolRegistry) -> None:
        self.llm = llm
        self.registry = registry

    def start(self, state: TurnState, tools: Sequence[ToolSpec]) -> PlanningSession:
        return _LiveSession(self.llm, state, self.registry.openai_tools(state.role))


class _LiveSession:
    def __init__(
        self, llm: OpenAICompatGateway, state: TurnState, tools: list[dict[str, Any]]
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": TOOL_SYSTEM_PROMPT},
            {"role": "user", "content": build_tool_user_prompt(state)},
        ]

    async def next_step(self, results: list[ToolCallRecord]) -> PlanStep:
        first = len(self.messages) == 2
        for record in results:
            value = (
                record.output
                if record.passed
                else {"error": record.reason, "detail": record.detail}
            )
            self.messages.append(
                {
                    "role": "tool",
                    "tool_call_id": record.call_id,
                    "content": json.dumps(value, ensure_ascii=False),
                }
            )

        reply = await self.llm.complete_with_tools(
            purpose="tool_planning", messages=self.messages, tools=self.tools
        )
        assistant = {"role": "assistant", "content": reply["content"]}
        calls = [PlannedCall(c["name"], c["arguments"], c["id"]) for c in reply["tool_calls"]]
        if calls:
            assistant["tool_calls"] = [
                {
                    "type": "function",
                    "id": call.call_id,
                    "function": {
                        "name": call.name,
                        "arguments": call.arguments
                        if isinstance(call.arguments, str)
                        else json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in calls
            ]
        self.messages.append(assistant)
        if calls:
            return PlanStep(calls=calls)
        return PlanStep(declined=first, final_text=reply["content"])
