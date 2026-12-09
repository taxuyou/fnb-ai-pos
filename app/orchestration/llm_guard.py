"""Validation of the LLM's intent-classification reply.

The LLM is consulted only when neither a rule nor the conversation context
settles the intent. Its reply is untrusted text. Before it may influence
routing it has to pass every check below; otherwise it is blocked and the
caller falls back to keyword defaults, labelled FALLBACK (never LLM).

Checks, in order:

1. The whole reply is one JSON object (a code fence around it is allowed).
   An array or scalar is rejected, and no object is searched for inside an
   array or inside surrounding text.
2. ``intent`` is present and normalises (trim + case) to an allow-listed intent.
3. ``params`` matches a typed schema with no unknown keys.
4. ``reference_date`` (when ``today`` is given) falls within a reasonable range.
5. Parameters not applicable to the chosen intent are stripped and recorded in
   ``GuardVerdict.dropped_params``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
)

ALLOWED_LLM_INTENTS: frozenset[str] = frozenset(
    {
        "SALES_COMPARISON",
        "CHANNEL_ANALYSIS",
        "TREND",
        "RANKING",
        "DAILY_SUMMARY",
        "PRODUCTION",
        "ORDER",
        "order_like_reference",
        "order_exclude_item",
        "order_compare_special",
        "SENSITIVE_BLOCKED",
        "FAQ",
    }
)

_CANONICAL_INTENTS: dict[str, str] = {name.lower(): name for name in ALLOWED_LLM_INTENTS}

_SALES_PARAMS: frozenset[str] = frozenset({"relative_period", "metric", "channel", "product_name"})

ALLOWED_PARAMS_BY_INTENT: dict[str, frozenset[str]] = {
    "SALES_COMPARISON": _SALES_PARAMS,
    "CHANNEL_ANALYSIS": _SALES_PARAMS,
    "TREND": _SALES_PARAMS,
    "RANKING": _SALES_PARAMS,
    "DAILY_SUMMARY": _SALES_PARAMS,
    "PRODUCTION": frozenset({"product_name"}),
    "ORDER": frozenset({"base_option", "product_name"}),
    "order_like_reference": frozenset({"reference_date"}),
    "order_exclude_item": frozenset({"base_option", "exclude_items"}),
    "order_compare_special": frozenset({"period_name"}),
    "SENSITIVE_BLOCKED": frozenset(),
    "FAQ": frozenset(),
}

# Reasonable window for a historical sales reference_date relative to ``today``.
REFERENCE_DATE_MAX_PAST_DAYS = 730
REFERENCE_DATE_MAX_FUTURE_DAYS = 0

_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

ShortItem = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
ShortPeriodName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=20)
]
ShortProductName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
]


class IntentParams(BaseModel):
    """Parameters an intent may carry. Unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid")

    relative_period: (
        Literal["today", "yesterday", "this_week", "last_week", "this_month", "last_month"] | None
    ) = None
    metric: Literal["sales", "order_count", "avg_ticket"] | None = None
    channel: Literal["in_store", "takeout", "delivery"] | None = None
    reference_date: date | None = None
    base_option: Literal["last_week", "two_weeks", "four_weeks"] | None = None
    exclude_items: list[ShortItem] = Field(default_factory=list, max_length=10)
    period_name: ShortPeriodName | None = None
    product_name: ShortProductName | None = None

    @field_validator("reference_date", mode="before")
    @classmethod
    def _strict_iso_date(cls, value: Any) -> Any:
        """Accept only ``YYYY-MM-DD`` strings or ``date`` instances, not epoch numbers."""

        if value is None:
            return None
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            if _ISO_DATE.fullmatch(stripped):
                return date.fromisoformat(stripped)
        raise ValueError("reference_date must be an ISO YYYY-MM-DD date string")


class LLMIntentReply(BaseModel):
    """Schema of the classification reply. Extra top-level keys are ignored."""

    model_config = ConfigDict(extra="ignore")

    intent: str = Field(min_length=1)
    params: IntentParams = Field(default_factory=IntentParams)

    @field_validator("params", mode="before")
    @classmethod
    def _null_params_mean_empty(cls, value: Any) -> Any:
        return {} if value is None else value


@dataclass(frozen=True)
class GuardVerdict:
    """Outcome of validating one LLM reply."""

    verdict: str  # PASS | BLOCK
    reason: str | None = None  # machine-readable block reason
    detail: str | None = None  # human-readable specifics
    intent: str | None = None
    params: dict[str, Any] = field(default_factory=dict)
    dropped_params: dict[str, Any] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.verdict == "PASS"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "verdict": self.verdict,
            "reason": self.reason,
            "detail": self.detail,
        }
        if self.dropped_params:
            payload["dropped_params"] = dict(self.dropped_params)
        return payload


def _block(reason: str, detail: str) -> GuardVerdict:
    return GuardVerdict(verdict="BLOCK", reason=reason, detail=detail)


_CODE_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```$", re.DOTALL)


def extract_json_object(raw: str) -> tuple[dict[str, Any] | None, str | None]:
    """Return ``(object, None)`` or ``(None, block_reason)``.

    The whole reply must be one JSON object, optionally inside a code fence.
    Nothing is searched for inside surrounding text or inside an array, so a
    reply cannot smuggle an object past the check by wrapping it.
    """

    text = (raw or "").strip()
    if not text:
        return None, "empty_output"
    fenced = _CODE_FENCE.match(text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        value = json.loads(text)
    except ValueError:
        # Unparseable text that opens like an array is reported as such.
        return None, "not_json_object" if text.startswith("[") else "invalid_json"
    if not isinstance(value, dict):
        return None, "not_json_object"
    return value, None


def validate_intent_reply(raw: str | None, *, today: date | None = None) -> GuardVerdict:
    """Validate a raw LLM reply and return a PASS or BLOCK verdict."""

    payload, reason = extract_json_object(raw or "")
    if payload is None:
        details = {
            "empty_output": "LLM 응답이 비어 있습니다.",
            "invalid_json": "JSON으로 해석할 수 없는 응답입니다.",
            "not_json_object": "최상위 값이 JSON 객체가 아닙니다(배열·스칼라 거부).",
        }
        return _block(reason or "invalid_json", details.get(reason or "", "JSON 오류"))

    intent = payload.get("intent")
    if not isinstance(intent, str) or not intent.strip():
        return _block("missing_intent", "intent 필드가 없거나 문자열이 아닙니다.")
    canonical_intent = _CANONICAL_INTENTS.get(intent.strip().lower())
    if canonical_intent is None:
        return _block("intent_not_allowed", f"허용되지 않은 의도입니다: {intent.strip()[:60]}")

    try:
        reply = LLMIntentReply.model_validate({**payload, "intent": canonical_intent})
    except ValidationError as error:
        first = error.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ()))
        return _block("invalid_params", f"params 스키마 위반: {location} ({first.get('type')})")

    if today is not None and reply.params.reference_date is not None:
        earliest = today - timedelta(days=REFERENCE_DATE_MAX_PAST_DAYS)
        latest = today + timedelta(days=REFERENCE_DATE_MAX_FUTURE_DAYS)
        ref = reply.params.reference_date
        if ref < earliest or ref > latest:
            return _block(
                "reference_date_out_of_range",
                f"reference_date가 허용 범위({earliest.isoformat()}~{latest.isoformat()})를 "
                f"벗어났습니다: {ref.isoformat()}",
            )

    raw_params = reply.params.model_dump(mode="json", exclude_defaults=True)
    allowed_keys = ALLOWED_PARAMS_BY_INTENT[canonical_intent]
    kept_params = {k: v for k, v in raw_params.items() if k in allowed_keys}
    dropped_params = {k: v for k, v in raw_params.items() if k not in allowed_keys}

    return GuardVerdict(
        verdict="PASS",
        intent=canonical_intent,
        params=kept_params,
        dropped_params=dropped_params,
    )
