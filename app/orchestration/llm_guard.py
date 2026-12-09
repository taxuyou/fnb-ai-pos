"""Validation of the LLM's intent-classification reply.

The LLM is consulted only when neither a rule nor the conversation context
settles the intent. Its reply is untrusted text. Before it may influence
routing it has to pass every check below; otherwise it is blocked and the
caller falls back to keyword defaults, labelled FALLBACK (never LLM).

Checks, in order:

1. The whole reply is one JSON object (a code fence around it is allowed).
   An array or scalar is rejected, and no object is searched for inside an
   array or inside surrounding text.
2. ``intent`` is present and is on the allow-list.
3. ``params`` matches a typed schema with no unknown keys.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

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

ShortText = str


class IntentParams(BaseModel):
    """Parameters an intent may carry. Unknown keys are rejected."""

    model_config = ConfigDict(extra="forbid")

    relative_period: (
        Literal["today", "yesterday", "this_week", "last_week", "this_month", "last_month"] | None
    ) = None
    metric: Literal["sales", "order_count"] | None = None
    channel: Literal["in_store", "takeout", "delivery"] | None = None
    reference_date: date | None = None
    base_option: Literal["last_week", "two_weeks", "four_weeks"] | None = None
    exclude_items: list[ShortText] = Field(default_factory=list, max_length=10)
    period_name: ShortText | None = Field(default=None, max_length=20)
    product_name: ShortText | None = Field(default=None, max_length=40)

    @field_validator("exclude_items")
    @classmethod
    def _short_items(cls, value: list[str]) -> list[str]:
        if any(len(item) > 40 for item in value):
            raise ValueError("exclude_items entries must be at most 40 characters")
        return value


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

    @property
    def passed(self) -> bool:
        return self.verdict == "PASS"

    def as_dict(self) -> dict[str, Any]:
        return {"verdict": self.verdict, "reason": self.reason, "detail": self.detail}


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


def validate_intent_reply(raw: str | None) -> GuardVerdict:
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
    if intent not in ALLOWED_LLM_INTENTS:
        return _block("intent_not_allowed", f"허용되지 않은 의도입니다: {intent[:60]}")

    try:
        reply = LLMIntentReply.model_validate(payload)
    except ValidationError as error:
        first = error.errors()[0]
        location = ".".join(str(part) for part in first.get("loc", ()))
        return _block("invalid_params", f"params 스키마 위반: {location} ({first.get('type')})")

    return GuardVerdict(
        verdict="PASS",
        intent=reply.intent,
        params=reply.params.model_dump(mode="json", exclude_defaults=True),
    )
