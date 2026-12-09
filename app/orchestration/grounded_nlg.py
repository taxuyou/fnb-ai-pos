"""Optional grounded summary (NLG) and numeric verification for tool outputs.

The deterministic composer always writes the fallback answer from the tool
records. When ``LLM_MODE=live`` and ``LLM_ENABLE_NLG_SUMMARY=true``,
``GroundedNlg`` asks the live model for a 2-4 sentence Korean summary of the
tool outputs and checks it before showing it to the user:

1. Length and non-empty check.
2. State-claim check (tools only read and propose; never claim a write happened).
3. Numeric grounding check against the full, untruncated tool outputs.

If any check fails or the LLM call errors, the fallback answer is returned
unchanged and the reason is recorded in ``NlgResult.trace``.
"""

from __future__ import annotations

import json
import math
import re
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation
from time import perf_counter
from typing import Any

from app.orchestration.tool_types import NlgResult
from app.services.llm import LLMTimeout

NLG_PROMPT_VERSION = "2026-12-10.1"
MAX_SUMMARY_CHARS = 400
MAX_TOOL_OUTPUT_CHARS = 6000

NLG_SYSTEM_PROMPT = "\n".join(
    [
        "당신은 베이커리 카페 매장 운영 도우미의 결과 요약기입니다.",
        "제공된 도구 출력 JSON만 근거로 사용자 질문에 대한 핵심 내용을 2~4문장의 평이한 한국어 존댓말로 요약하세요.",
        "",
        "[작성 규칙]",
        "- 모든 숫자는 도구 출력에 들어 있는 값만 아라비아 숫자로 그대로 쓰세요. "
        "한글 수사(예: 세 개, 두 배)로 바꾸거나 합계·차이·비율·단위 변환을 새로 계산하지 마세요.",
        "- 도구 출력에 없는 사실, 원인 추측, 향후 전망, 외부 정보를 덧붙이지 마세요.",
        "- 이 시스템의 도구는 조회와 제안만 수행합니다. "
        "주문이나 발주 초안이 생성·수정·반영·적용·저장·확정되었다거나 발주를 넣었다고 쓰지 마세요.",
        "- 목록 기호, 번호 매기기, 마크다운 강조 없이 자연스러운 문장으로만 답하세요.",
    ]
)

_SIGN_PREFIX = r"(?:(?<![\d.])[+\-−])?"
_NUM_ATOM = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?"
_KO_SCALE = r"[천만억조]+"

_TOKEN_RE = re.compile(
    rf"(?P<dotdate>(?<!\d)\d{{4}}\.\d{{1,2}}\.\d{{1,2}}(?!\d))"
    rf"|(?P<ko>{_SIGN_PREFIX}{_NUM_ATOM}{_KO_SCALE}(?:[ \t]*{_NUM_ATOM}{_KO_SCALE})*(?:[ \t]*{_NUM_ATOM})?%?)"
    rf"|(?P<plain>{_SIGN_PREFIX}{_NUM_ATOM}%?)"
)

_KO_PART_RE = re.compile(rf"({_NUM_ATOM})({_KO_SCALE})?")

_KO_UNIT_SCALES: dict[str, int] = {
    "천조": 10**15,
    "조": 10**12,
    "천억": 10**11,
    "억": 10**8,
    "천만": 10**7,
    "만": 10**4,
    "천": 10**3,
    "": 1,
}

_STATE_CLAIM_RE = re.compile(
    r"(?:"
    r"(?:적용|반영|확정|발주|주문|생성|수정|저장|처리|완료)(?:했|하였|되었|됐)"
    r"|만들(?:었|어졌)"
    r"|발주를\s*넣(?:었|습|음)"
    r")"
)
_SHORT_NEGATION_RE = re.compile(r"(?:안|못)\s+$")
_POST_NEGATION_RE = re.compile(
    r"^(?:[가-힣]*?(?:는|ㄴ)?\s*(?:게|것이|것은|건|뜻이|뜻은|의미가|의미는)\s*아(?:니|닙|닌|닐|녔)|지\s*(?:않|못))"
)


def _decimal_places_of_value(value: Decimal) -> int:
    """Number of significant fractional digits of a normalized Decimal."""

    if value == value.to_integral_value():
        return 0
    exponent = value.normalize().as_tuple().exponent
    return -exponent if isinstance(exponent, int) and exponent < 0 else 0


def _parse_number_token(token: str) -> tuple[Decimal, int] | None:
    """Parse one numeric token into ``(abs_value, decimal_places)`` or ``None``.

    Handles thousand commas, decimals, leading ``+``/``-``/``−``, trailing ``%``,
    and Korean scale units (``천``, ``만``, ``억``, ``조``). Returns ``None``
    when a Korean unit expression is malformed or cannot be expanded cleanly.
    """

    body = token.strip()
    if body and body[0] in "+-−":
        body = body[1:]
    if body.endswith("%"):
        body = body[:-1]
    if not body:
        return None

    has_ko_scale = any(ch in body for ch in "천만억조")
    if not has_ko_scale:
        cleaned = body.replace(",", "")
        try:
            value = Decimal(cleaned)
        except InvalidOperation:
            return None
        if not value.is_finite():
            return None
        decimal_places = len(cleaned.split(".", 1)[1]) if "." in cleaned else 0
        return abs(value), decimal_places

    parts: list[tuple[Decimal, int, bool]] = []
    pos = 0
    length = len(body)
    while pos < length:
        while pos < length and body[pos] in " \t":
            pos += 1
        if pos >= length:
            break
        match = _KO_PART_RE.match(body, pos)
        if match is None:
            return None
        num_str = match.group(1).replace(",", "")
        unit_str = match.group(2) or ""
        scale = _KO_UNIT_SCALES.get(unit_str)
        if scale is None:
            return None
        try:
            num = Decimal(num_str)
        except InvalidOperation:
            return None
        if not num.is_finite():
            return None
        parts.append((num, scale, "." in num_str))
        pos = match.end()

    if not parts:
        return None

    # Scales must strictly decrease (e.g. 억 -> 만 -> 천 -> base).
    for idx in range(1, len(parts)):
        if parts[idx][1] >= parts[idx - 1][1]:
            return None

    # A fractional component is only unambiguous as a standalone scaled value
    # such as "1.2억" or "3.5만", never mixed with trailing parts.
    if len(parts) > 1 and any(has_dot for _, _, has_dot in parts):
        return None

    # Each trailing tail must fit strictly below the scale before it so
    # malformed mixes such as "1만 20,000" or "3천 1,500" fail cleanly.
    running_tail = Decimal(0)
    for idx in range(len(parts) - 1, -1, -1):
        num, scale, _ = parts[idx]
        if idx < len(parts) - 1 and running_tail >= Decimal(scale):
            return None
        running_tail += num * Decimal(scale)

    total = abs(running_tail)
    return total, _decimal_places_of_value(total)


def _is_tool_envelope_list(value: Any) -> bool:
    """True when ``value`` is the standard ``[{"tool": name, "output": ...}]`` list."""

    return (
        isinstance(value, list)
        and len(value) > 0
        and all(
            isinstance(item, dict)
            and set(item.keys()) == {"tool", "output"}
            and isinstance(item["tool"], str)
            for item in value
        )
    )


def _collect_grounded_numbers(value: Any, out: set[Decimal]) -> None:
    """Recursively collect grounded numeric values (as non-negative Decimals).

    Dict keys and ``bool`` values are excluded. List lengths and numbers inside
    strings (including ``YYYY-MM-DD`` date components) are included.
    """

    if value is None or isinstance(value, bool):
        return

    if isinstance(value, int):
        out.add(abs(Decimal(value)))
        return

    if isinstance(value, float):
        if math.isfinite(value):
            out.add(abs(Decimal(str(value))))
        return

    if isinstance(value, Decimal):
        if value.is_finite():
            out.add(abs(value))
        return

    if isinstance(value, (date, datetime)):
        _collect_from_string(value.isoformat(), out)
        return

    if isinstance(value, str):
        _collect_from_string(value, out)
        return

    if isinstance(value, (list, tuple)):
        out.add(Decimal(len(value)))
        for item in value:
            _collect_grounded_numbers(item, out)
        return

    if isinstance(value, dict):
        for item in value.values():
            _collect_grounded_numbers(item, out)


def _collect_from_string(text: str, out: set[Decimal]) -> None:
    """Extract numeric values from a tool-output string."""

    for match in _TOKEN_RE.finditer(text):
        dotdate = match.group("dotdate")
        if dotdate is not None:
            for part in dotdate.split("."):
                out.add(Decimal(int(part)))
            continue
        parsed = _parse_number_token(match.group(0))
        if parsed is not None:
            out.add(parsed[0])


def _matches_grounded(
    value: Decimal,
    decimal_places: int,
    grounded: set[Decimal],
    grounded_fractional: list[Decimal],
) -> bool:
    """Check exact equality or rounding match at ``decimal_places``."""

    if value in grounded:
        return True
    if not grounded_fractional:
        return False

    quant = Decimal(1) if decimal_places == 0 else Decimal(10) ** -decimal_places
    for ref in grounded_fractional:
        if abs(ref - value) > quant:
            continue
        try:
            if ref.quantize(quant, rounding=ROUND_HALF_UP) == value:
                return True
            if ref.quantize(quant, rounding=ROUND_HALF_EVEN) == value:
                return True
        except InvalidOperation:
            continue
    return False


def verify_grounded_numbers(summary_text: str, tool_outputs: Any) -> list[str]:
    """Return ungrounded numeric tokens from ``summary_text`` in order, deduplicated.

    Every Arabic-numeral token (commas, decimals, ``+``/``-``/``−``, trailing
    ``%``, and Korean scale units ``천``/``만``/``억``/``조``) is checked against
    numbers collected recursively from ``tool_outputs`` (int/float values except
    ``bool``, numbers inside strings including ``YYYY-MM-DD`` components, and
    list lengths; dict keys are ignored). Comparisons use absolute values and
    allow rounding a grounded value to the token's decimal places, but never
    derived arithmetic (sums, differences, ratios, or unit conversions).

    Limitation: pure Korean number words without Arabic digits (such as
    "세 개" or "두 배") are not detected here; the system prompt instructs the
    model to write all quantities as Arabic numerals directly from tool outputs.
    """

    grounded: set[Decimal] = set()
    if _is_tool_envelope_list(tool_outputs):
        for entry in tool_outputs:
            _collect_grounded_numbers(entry["output"], grounded)
    elif isinstance(tool_outputs, list) and not tool_outputs:
        # An empty top-level tool_outputs list carries no evidence at all.
        pass
    else:
        _collect_grounded_numbers(tool_outputs, grounded)

    grounded_fractional = [num for num in grounded if num != num.to_integral_value()]

    ungrounded: list[str] = []
    seen: set[str] = set()

    def _record(surface: str) -> None:
        if surface not in seen:
            seen.add(surface)
            ungrounded.append(surface)

    for match in _TOKEN_RE.finditer(summary_text):
        dotdate = match.group("dotdate")
        if dotdate is not None:
            for part in dotdate.split("."):
                parsed_part = _parse_number_token(part)
                if parsed_part is None or not _matches_grounded(
                    parsed_part[0], parsed_part[1], grounded, grounded_fractional
                ):
                    _record(part)
            continue

        surface = match.group(0)
        parsed = _parse_number_token(surface)
        if parsed is None:
            _record(surface)
            continue
        value, decimal_places = parsed
        if not _matches_grounded(value, decimal_places, grounded, grounded_fractional):
            _record(surface)

    return ungrounded


def find_state_claims(text: str) -> list[str]:
    """Return completed state-change expressions found in ``text``, ignoring negations."""

    claims: list[str] = []
    seen: set[str] = set()
    for match in _STATE_CLAIM_RE.finditer(text):
        before = text[: match.start()]
        after = text[match.end() :]
        if _SHORT_NEGATION_RE.search(before):
            continue
        if _POST_NEGATION_RE.match(after):
            continue
        phrase = match.group(0)
        if phrase not in seen:
            seen.add(phrase)
            claims.append(phrase)
    return claims


def _build_user_prompt(question: str, tool_outputs: list[dict[str, Any]]) -> str:
    clean_question = " ".join(str(question or "").split())
    serialized = json.dumps(tool_outputs, ensure_ascii=False, default=str)
    if len(serialized) > MAX_TOOL_OUTPUT_CHARS:
        serialized = serialized[:MAX_TOOL_OUTPUT_CHARS]
    return f"질문: {clean_question}\n도구 출력:\n{serialized}"


def _make_trace(
    *,
    enabled: bool,
    used: bool,
    fallback_reason: str | None,
    ungrounded_tokens: list[str],
    started: float,
) -> dict[str, Any]:
    return {
        "enabled": enabled,
        "used": used,
        "fallback_reason": fallback_reason,
        "ungrounded_tokens": list(ungrounded_tokens),
        "duration_ms": round((perf_counter() - started) * 1000, 1),
    }


class GroundedNlg:
    """Optional live-LLM summarizer checked against tool outputs."""

    def __init__(self, llm: Any, *, enabled: bool) -> None:
        self._llm = llm
        self._enabled = bool(enabled)

    @property
    def active(self) -> bool:
        return bool(
            self._enabled
            and self._llm is not None
            and getattr(self._llm, "mode", None) == "live"
            and getattr(self._llm, "enabled", False)
        )

    async def summarize(
        self,
        question: str,
        tool_outputs: list[dict[str, Any]],
        fallback: str,
        *,
        append_fallback: bool = False,
    ) -> NlgResult:
        """Return a verified summary of ``tool_outputs``, or ``fallback`` on any failure."""

        started = perf_counter()
        if not self.active:
            return NlgResult(
                text=fallback,
                trace=_make_trace(
                    enabled=False,
                    used=False,
                    fallback_reason="disabled",
                    ungrounded_tokens=[],
                    started=started,
                ),
            )

        try:
            user_prompt = _build_user_prompt(question, tool_outputs)
            raw = await self._llm.complete(
                purpose="nlg_summary",
                system_prompt=NLG_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                json_mode=False,
            )
        except LLMTimeout:
            return NlgResult(
                text=fallback,
                trace=_make_trace(
                    enabled=True,
                    used=False,
                    fallback_reason="timeout",
                    ungrounded_tokens=[],
                    started=started,
                ),
            )
        except Exception:
            return NlgResult(
                text=fallback,
                trace=_make_trace(
                    enabled=True,
                    used=False,
                    fallback_reason="llm_error",
                    ungrounded_tokens=[],
                    started=started,
                ),
            )

        try:
            summary = raw.strip() if isinstance(raw, str) else ""
            if not summary:
                return NlgResult(
                    text=fallback,
                    trace=_make_trace(
                        enabled=True,
                        used=False,
                        fallback_reason="empty",
                        ungrounded_tokens=[],
                        started=started,
                    ),
                )

            if len(summary) > MAX_SUMMARY_CHARS:
                return NlgResult(
                    text=fallback,
                    trace=_make_trace(
                        enabled=True,
                        used=False,
                        fallback_reason="too_long",
                        ungrounded_tokens=[],
                        started=started,
                    ),
                )

            if find_state_claims(summary):
                return NlgResult(
                    text=fallback,
                    trace=_make_trace(
                        enabled=True,
                        used=False,
                        fallback_reason="state_claim",
                        ungrounded_tokens=[],
                        started=started,
                    ),
                )

            # Always verify against the full, untruncated tool_outputs.
            ungrounded = verify_grounded_numbers(summary, tool_outputs)
            if ungrounded:
                return NlgResult(
                    text=fallback,
                    trace=_make_trace(
                        enabled=True,
                        used=False,
                        fallback_reason="ungrounded_numbers",
                        ungrounded_tokens=ungrounded,
                        started=started,
                    ),
                )

            final_text = f"{summary}\n\n{fallback}" if append_fallback else summary
            return NlgResult(
                text=final_text,
                trace=_make_trace(
                    enabled=True,
                    used=True,
                    fallback_reason=None,
                    ungrounded_tokens=[],
                    started=started,
                ),
            )
        except Exception:
            return NlgResult(
                text=fallback,
                trace=_make_trace(
                    enabled=True,
                    used=False,
                    fallback_reason="llm_error",
                    ungrounded_tokens=[],
                    started=started,
                ),
            )
