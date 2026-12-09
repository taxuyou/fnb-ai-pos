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

    def step(self, stage: str, outcome: str, detail: str = "") -> None:
        """Append one classification stage: ``outcome`` is match, skip or block."""

        self.steps.append({"stage": stage, "outcome": outcome, "detail": detail})

    def as_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "resolved_query": self.resolved_query,
            "steps": self.steps,
            "llm": self.llm,
            "agent": self.agent,
        }


@dataclass
class IntentResult:
    """Classifier output: the intent, where it came from, and the trace."""

    intent: str
    source: str  # RULE | SESSION | CONTEXT | LLM | FALLBACK
    sub_intent: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    resolved_query: str = ""
    trace: DecisionTrace | None = None
