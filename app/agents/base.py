"""Shared reply type and formatting helpers for the agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentReply:
    """What an agent hands back to the router.

    ``answer`` is the text shown to the user. ``data`` carries the numbers the
    answer was written from. ``actions`` are things the UI may offer next;
    none of them is executed by the agent itself. An agent never drops a
    condition silently: what it could not apply goes into ``ignored_params``.
    """

    answer: str
    data: dict[str, Any] = field(default_factory=dict)
    actions: list[dict[str, Any]] = field(default_factory=list)
    # Conditions the agent was given but did not apply, one entry each:
    # ``{"name": "channel", "value": "delivery", "reason": "<why, in Korean>"}``.
    # The router shows them to the user and records them in the trace.
    ignored_params: list[dict[str, Any]] = field(default_factory=list)


def won(amount: int | float) -> str:
    return f"{int(round(amount)):,}원"


def pct_change(current: float, previous: float) -> float | None:
    if not previous:
        return None
    return round((current - previous) / previous * 100, 1)


def signed_pct(value: float | None) -> str:
    return "비교 불가" if value is None else f"{value:+.1f}%"


def josa(word: str, consonant: str, vowel: str) -> str:
    """Pick the Korean particle matching the final Hangul syllable of ``word``.

    Falls back to ``f"{consonant}({vowel})"`` when the final character
    (ignoring closing quotes) is not a Hangul syllable.
    """

    stripped = word.strip().rstrip("'\"’”")
    if not stripped:
        return f"{consonant}({vowel})"
    code = ord(stripped[-1])
    if 0xAC00 <= code <= 0xD7A3:
        return consonant if (code - 0xAC00) % 28 else vowel
    return f"{consonant}({vowel})"


def ignored_param(name: str, value: Any, reason: str) -> dict[str, Any]:
    """Build one ``ignored_params`` entry following the shared router contract."""

    return {"name": name, "value": value, "reason": reason}


VALID_FOLLOW_UPS = frozenset({"why", "detail", "proceed"})


def resolve_follow_up(params: dict[str, Any], ignored: list[dict[str, Any]]) -> str | None:
    """The follow-up kind carried in ``params``. An unknown value is recorded, not used."""

    raw = params.get("follow_up")
    if raw is None or raw == "":
        return None
    key = str(raw).strip().lower()
    if key in VALID_FOLLOW_UPS:
        return key
    ignored.append(
        ignored_param("follow_up", raw, f"알 수 없는 후속 요청({raw})이라 기본 답변으로 답했습니다")
    )
    return None


_DEFAULT_PARAM_LABELS: dict[str, str] = {
    "relative_period": "기간",
    "metric": "지표",
    "channel": "채널",
    "reference_date": "기준일",
    "base_option": "기준안",
    "exclude_items": "제외 품목",
    "period_name": "특수 기간",
    "product_name": "상품",
    "quantity_change": "수량 변경",
    "active_draft_id": "초안",
    "follow_up": "후속 요청",
}


def collect_unused_params(
    params: dict[str, Any],
    handled: set[str] | frozenset[str],
    *,
    reasons: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Record every non-empty parameter that a handler did not consume."""

    unused: list[dict[str, Any]] = []
    custom = reasons or {}
    for key, value in params.items():
        if key in handled:
            continue
        if value is None or value == "" or value == []:
            continue
        if key in custom:
            reason = custom[key]
        else:
            label = _DEFAULT_PARAM_LABELS.get(key, key)
            display = ", ".join(str(item) for item in value) if isinstance(value, list) else value
            reason = f"{label} 조건({display})은 이 요청에 적용하지 않았습니다"
        unused.append(ignored_param(key, value, reason))
    return unused
