"""Shared types of the bounded tool agent: plan, execute, compose.

A planner proposes tool calls, the guard checks and runs them, and a composer
writes the answer from what the tools returned. The planner is the only part
that differs between ``LLM_MODE=mock`` (deterministic patterns) and
``LLM_MODE=live`` (OpenAI-compatible function calling); the registry, the
guard, the limits and the composer are the same code in both.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from app.agents.tools import ToolSpec
from app.orchestration.trace import IntentResult
from app.services.llm import ToolsUnsupported

__all__ = ["ToolsUnsupported"]

# One turn may plan at most this many times and run at most this many tools.
MAX_STEPS = 4
MAX_TOOL_CALLS = 6

PASS = "PASS"
BLOCK = "BLOCK"

# Why a turn ended. ``completed`` is the planner saying it has what it needs.
STOP_COMPLETED = "completed"
STOP_MAX_STEPS = "max_steps"
STOP_MAX_TOOL_CALLS = "max_tool_calls"
STOP_INVALID_ARGUMENTS = "invalid_arguments"
# The three below mean the tool agent did not answer and the caller falls back.
STOP_DECLINED = "declined"
STOP_TOOLS_UNSUPPORTED = "tools_unsupported"
STOP_LLM_ERROR = "llm_error"

_TRACE_ARGUMENT_CHARS = 800


@dataclass
class ToolCallRecord:
    """One attempted call: what was asked, whether it ran, what came back."""

    step: int
    order: int
    name: str
    arguments: Any
    status: str  # PASS | BLOCK
    # BLOCK only: unknown_tool, tool_not_allowed, invalid_arguments, max_tool_calls, tool_error.
    reason: str | None = None
    detail: str | None = None
    # PASS only: the tool output as JSON-compatible data.
    output: dict[str, Any] | None = None
    summary: str = ""
    duration_ms: float = 0.0
    # True when this call is the retry that followed an ``invalid_arguments`` block.
    repaired: bool = False
    call_id: str | None = None

    @property
    def passed(self) -> bool:
        return self.status == PASS

    def as_trace(self) -> dict[str, Any]:
        arguments = self.arguments
        text = json.dumps(arguments, ensure_ascii=False, default=str)
        if len(text) > _TRACE_ARGUMENT_CHARS:
            arguments = {"_truncated": text[:_TRACE_ARGUMENT_CHARS]}
        return {
            "step": self.step,
            "order": self.order,
            "tool": self.name,
            "status": self.status,
            "reason": self.reason,
            "detail": self.detail,
            "arguments": arguments,
            "summary": self.summary,
            "duration_ms": self.duration_ms,
            "repaired": self.repaired,
        }


@dataclass
class TurnState:
    """What a planner and the composer may look at for one message."""

    message: str
    store_id: str
    role: str
    # The day being ordered for, and the latest day with sales data.
    today: date
    latest_biz_date: date | None
    # ``product_id``, ``name``, ``category``, ``is_orderable`` of every active product.
    products: list[dict[str, Any]] = field(default_factory=list)
    # The draft open on the screen, if it is still editable:
    # ``id``, ``status``, ``version``, ``total_quantity``,
    # ``items`` of ``product_id``, ``name``, ``quantity``.
    active_draft: dict[str, Any] | None = None
    recent_messages: list[dict[str, Any]] = field(default_factory=list)
    # Why the router handed this turn to the tool agent (see ``tool_gate``).
    gate_reason: str | None = None
    # What the SESSION and RULE stages decided, when they matched.
    pre_intent: IntentResult | None = None


@dataclass
class PlannedCall:
    name: str
    # A JSON object is expected; the guard rejects anything else.
    arguments: Any = field(default_factory=dict)
    call_id: str | None = None


@dataclass
class PlanStep:
    """One planning step. No calls means the planner has finished."""

    calls: list[PlannedCall] = field(default_factory=list)
    # The planner has nothing to do with this message; the caller falls back.
    declined: bool = False
    # Conditions that could not be honoured, as ``ignored_params`` entries
    # (``{"name", "value", "reason"}``); they are shown with the answer.
    notices: list[dict[str, Any]] = field(default_factory=list)
    # live only: the model's closing text. Used only by the grounded summary.
    final_text: str | None = None


class PlanningSession(Protocol):
    async def next_step(self, results: list[ToolCallRecord]) -> PlanStep:
        """Plan the next calls given the records of the previous step (empty at first)."""


class ToolPlanner(Protocol):
    # "mock" or "live"; recorded in the trace.
    name: str

    def start(self, state: TurnState, tools: Sequence[ToolSpec]) -> PlanningSession:
        """Begin planning one turn with the tools this caller's role may use."""


@dataclass
class ComposedReply:
    """The deterministic answer written from the tool records."""

    answer: str
    # Kept in the conversation so a follow-up turn has something to continue from.
    intent: str = "FAQ"
    sub_intent: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    actions: list[dict[str, Any]] = field(default_factory=list)
    ignored_params: list[dict[str, Any]] = field(default_factory=list)


# (state, records, stop_reason, notices) -> reply
Composer = Callable[[TurnState, list[ToolCallRecord], str, list[dict[str, Any]]], ComposedReply]
# (tool name, output) -> one line for the trace
Summarizer = Callable[[str, dict[str, Any]], str]


@dataclass
class NlgResult:
    """The text to show and the ``trace.nlg`` entry that explains it."""

    text: str
    # enabled, used, fallback_reason, ungrounded_tokens, duration_ms
    trace: dict[str, Any]


def nlg_off_trace() -> dict[str, Any]:
    """``trace.nlg`` for a turn where no summary was attempted."""

    return {
        "enabled": False,
        "used": False,
        "fallback_reason": None,
        "ungrounded_tokens": [],
        "duration_ms": 0.0,
    }


class GroundedSummary(Protocol):
    """Optional rewrite of the fixed answer by the model, checked against the tool outputs."""

    @property
    def active(self) -> bool:
        """True only when summaries are switched on and a live model is available."""

    async def summarize(
        self,
        question: str,
        tool_outputs: list[dict[str, Any]],
        fallback: str,
        *,
        append_fallback: bool = False,
    ) -> NlgResult:
        """Return the summary when every check passes, ``fallback`` otherwise.

        ``tool_outputs`` are ``{"tool": name, "output": {...}}`` and ``fallback``
        is the fixed answer. ``append_fallback`` is set for a turn that carries
        a proposal: the fixed answer then stays in full below the summary.
        """


@dataclass
class ToolOutcome:
    """What one tool-agent turn produced."""

    # False: the tool agent did not answer (see the STOP_* fallbacks above).
    handled: bool
    stop_reason: str
    planner: str
    steps: int = 0
    records: list[ToolCallRecord] = field(default_factory=list)
    reply: ComposedReply | None = None
    nlg: dict[str, Any] | None = None
    # Class name of the error behind ``llm_error``; never a message or a URL.
    error: str | None = None
    max_steps: int = MAX_STEPS
    max_tool_calls: int = MAX_TOOL_CALLS

    def tool_calls(self) -> list[dict[str, Any]]:
        return [record.as_trace() for record in self.records]

    def as_trace(self) -> dict[str, Any]:
        return {
            "planner": self.planner,
            "steps": self.steps,
            "stop_reason": self.stop_reason,
            "max_steps": self.max_steps,
            "max_tool_calls": self.max_tool_calls,
            "error": self.error,
        }
