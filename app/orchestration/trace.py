"""Decision trace: a record of how one request was classified and routed.

The trace is returned with every chat response so the path a query took
(rule, session, page context, LLM, fallback) can be inspected instead of
inferred. The demo console renders it as-is.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class DecisionTrace:
    query: str
    resolved_query: str | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)
    llm: dict[str, Any] | None = None
    agent: str | None = None
    model: str | None = None
    prompt_version: str | None = None
    rules_version: str | None = None
    matched_rules: list[str] = field(default_factory=list)
    stage_durations_ms: dict[str, float] = field(default_factory=dict)
    response_reason: str | None = None
    active_draft_id: str | None = None
    # Conditions that were recognised but not applied (see ``AgentReply.ignored_params``).
    ignored_params: list[dict[str, Any]] = field(default_factory=list)
    # How the answer was produced: fast_path (SESSION, RULE or CONTEXT decided),
    # tool_agent, legacy_classifier (the guarded LLM classification) or fallback.
    mode: str | None = None
    # tool_agent only: every attempted tool call in order, and how the turn ended.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_agent: dict[str, Any] | None = None
    # The optional grounded summary: whether it was used or why it was not.
    nlg: dict[str, Any] | None = None

    def step(self, stage: str, outcome: str, detail: str = "") -> None:
        """Append one classification stage: ``outcome`` is match, skip or block."""

        self.steps.append({"stage": stage, "outcome": outcome, "detail": detail})

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "resolved_query": self.resolved_query,
            "steps": self.steps,
            "llm": self.llm,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "rules_version": self.rules_version,
            "matched_rules": self.matched_rules,
            "stage_durations_ms": self.stage_durations_ms,
            "response_reason": self.response_reason,
            "active_draft_id": self.active_draft_id,
            "agent": self.agent,
            "ignored_params": self.ignored_params,
            "mode": self.mode,
            "tool_calls": self.tool_calls,
            "tool_agent": self.tool_agent,
            "nlg": self.nlg,
        }


@dataclass
class IntentResult:
    """Classifier output: the intent, where it came from, and the trace."""

    intent: str
    source: str  # RULE | SESSION | CONTEXT | LLM | FALLBACK | TOOL_AGENT
    sub_intent: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    resolved_query: str = ""
    trace: DecisionTrace | None = None
    # Conditions the classifier saw in the query but no agent supports.
    ignored_params: list[dict[str, Any]] = field(default_factory=list)
