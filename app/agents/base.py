"""Shared reply type and formatting helpers for the agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentReply:
    """What an agent hands back to the router.

    ``answer`` is the text shown to the user. ``data`` carries the numbers the
    answer was written from. ``actions`` are things the UI may offer next;
    none of them is executed by the agent itself.
    """

    answer: str
    data: dict[str, Any] = field(default_factory=dict)
    actions: list[dict[str, Any]] = field(default_factory=list)


def won(amount: int | float) -> str:
    return f"{int(round(amount)):,}원"


def pct_change(current: float, previous: float) -> float | None:
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def signed_pct(value: float | None) -> str:
    return "비교 불가" if value is None else f"{value:+.1f}%"
