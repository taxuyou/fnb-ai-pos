"""Walk through four scenarios against a running API and print how each decision was made.

Start the server, then run:

    python scripts/demo_walkthrough.py [--base-url http://127.0.0.1:8000] [--store S001]
                                       [--scenario all|1|2|3|4] [--no-color]

Scenarios:

1. The word '주문' routed as a sales metric, as a purchase order, by page and by session.
2. The order approval flow: DRAFT -> RISK_CHECKED -> CONFIRMED.
3. The 30-second duplicate-confirm guard.
4. LLM replies blocked by the guardrail.

Nothing shown is canned. Every value printed comes from an API response, and
every step compares the response with an expected value (PASS or FAIL). The
scenario functions take an ``httpx.AsyncClient``, so the tests run the same
code in process against the ASGI app.

Each run orders different quantities. A plan confirmed by one run is still
inside the duplicate window if the next run starts within 30 seconds, so
before confirming a plan the script reads ``workflow.duplicate_guard.active``
from the API and picks other quantities while the plan is inside the window.

Exit status: 0 if every step passed, 1 if any step failed, 2 if the server
could not be reached.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import math
import os
import random
import sys
import unicodedata
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, TextIO

import httpx

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_STORE = "S001"
HEADERS = {"X-User-Role": "store_owner", "X-User-Id": "demo-owner"}

WIDTH = 100  # terminal columns; a Hangul syllable takes two
LABEL_WIDTH = 12
INDENT = "  "
VALUE_WIDTH = WIDTH - len(INDENT) - LABEL_WIDTH - 1  # columns right of a row label

# A question no rule matches, so it reaches the LLM stage.
UNRULED_QUESTION = "요즘 손님 반응 어때?"

# How many other quantities to try while a plan is inside the duplicate window.
MAX_PLAN_ATTEMPTS = 40

GREEN, RED, YELLOW, BOLD = "32", "31", "33", "1"


# ── text layout ──────────────────────────────────────────────────────────


def display_width(text: str) -> int:
    """Terminal columns. Wide and ambiguous-width characters count as two."""

    return sum(2 if unicodedata.east_asian_width(char) in "WFA" else 1 for char in text)


def printable(value: Any) -> str:
    """Text from the API on one line, with nothing a terminal would interpret."""

    text = str(value).replace("\n", "\\n")
    return "".join(char if char.isprintable() else "?" for char in text)


def _fit(text: str, width: int) -> str:
    """The longest prefix of ``text`` that fits in ``width`` columns (at least one character)."""

    used = 0
    for index, char in enumerate(text):
        used += display_width(char)
        if used > width:
            return text[: max(index, 1)]
    return text


def wrap(text: str, width: int) -> list[str]:
    """Break ``text`` into lines of at most ``width`` columns, at spaces where possible."""

    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}" if current else word
        if display_width(candidate) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        while display_width(word) > width:  # one token wider than the line
            head = _fit(word, width)
            lines.append(head)
            word = word[len(head) :]
        current = word
    lines.append(current)
    return lines


def pack(parts: Sequence[str], joiner: str, *, leading: bool = False) -> list[str]:
    """Join ``parts`` into as few value-column lines as fit, breaking only between parts.

    A line break keeps the joiner visible: at the start of the next line if
    ``leading`` (an arrow), otherwise at the end of the line it broke (a comma).
    """

    room = VALUE_WIDTH - display_width(joiner)
    lines: list[str] = []
    for part in parts:
        if lines and display_width(f"{lines[-1]}{joiner}{part}") <= room:
            lines[-1] = f"{lines[-1]}{joiner}{part}"
        elif lines and leading:
            lines.append(f"{joiner.lstrip()}{part}")
        elif lines:
            lines[-1] += joiner.rstrip()
            lines.append(part)
        else:
            lines.append(part)
    return lines or ["-"]


def show(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "true" if value else "false"
    return printable(value)


def seconds(value: Any) -> str:
    return f"{value:g}초" if isinstance(value, int | float) else "-"


def count(value: Any, unit: str = "개") -> str:
    return f"{value:,}{unit}" if isinstance(value, int | float) else f"-{unit}"


# ── API access ───────────────────────────────────────────────────────────


def dig(data: Any, *path: str) -> Any:
    """Nested ``dict`` lookup that returns None where a key is missing."""

    for key in path:
        if not isinstance(data, dict):
            return None
        data = data.get(key)
    return data


@dataclass(frozen=True)
class Reply:
    """An HTTP response reduced to its status code and JSON object."""

    status: int
    body: dict[str, Any]

    def get(self, *path: str) -> Any:
        return dig(self.body, *path)

    @property
    def http(self) -> str:
        """``200``, or ``409 risk_check_required (message)`` for an error response."""

        code = self.get("detail", "code")
        if code is None:
            return str(self.status)
        return f"{self.status} {show(code)} ({show(self.get('detail', 'message'))})"


class Api:
    """The endpoints the walkthrough calls, sent as the demo store owner."""

    def __init__(self, client: httpx.AsyncClient, store: str) -> None:
        self.client = client
        self.store = store

    async def _send(
        self, method: str, path: str, *, json: Any = None, headers: dict[str, str] | None = None
    ) -> Reply:
        response = await self.client.request(method, path, json=json, headers=headers or HEADERS)
        try:
            body = response.json()
        except ValueError:
            body = None
        return Reply(response.status_code, body if isinstance(body, dict) else {})

    async def health(self) -> Reply:
        return await self._send("GET", "/health")

    async def chat(
        self,
        message: str,
        *,
        session_id: str | None = None,
        page: str | None = None,
        mock_llm_reply: str | None = None,
    ) -> Reply:
        body: dict[str, Any] = {"store_id": self.store, "message": message}
        if session_id:
            body["session_id"] = session_id
        if page:
            body["context"] = {"current_page": page}
        if mock_llm_reply is not None:
            body["debug"] = {"mock_llm_reply": mock_llm_reply}
        return await self._send("POST", "/api/v1/chat", json=body)

    async def options(self) -> Reply:
        return await self._send("GET", f"/api/v1/orders/{self.store}/options")

    async def orders(self) -> Reply:
        return await self._send("GET", f"/api/v1/orders/{self.store}")

    async def create_draft(
        self, *, option_id: str | None = None, quantities: dict[str, int] | None = None
    ) -> Reply:
        body: dict[str, Any] = {"store_id": self.store}
        if option_id is not None:
            body["option_id"] = option_id
        if quantities is not None:
            body["quantities"] = quantities
        return await self._send("POST", "/api/v1/orders/draft", json=body)

    async def get_draft(self, draft_id: Any) -> Reply:
        return await self._send("GET", f"/api/v1/orders/draft/{draft_id}")

    async def edit_draft(self, draft_id: Any, quantities: dict[str, int]) -> Reply:
        return await self._send(
            "PATCH", f"/api/v1/orders/draft/{draft_id}", json={"quantities": quantities}
        )

    async def check_risk(self, draft_id: Any) -> Reply:
        return await self._send("POST", f"/api/v1/orders/draft/{draft_id}/risk")

    async def confirm(self, draft_id: Any, *, save_error: bool = False) -> Reply:
        """Confirm a draft; ``save_error`` asks the server to fail the save (demo fault)."""

        headers = {**HEADERS, "X-Demo-Fault": "save_error"} if save_error else HEADERS
        return await self._send(
            "POST", "/api/v1/orders/confirm", json={"draft_order_id": draft_id}, headers=headers
        )


# ── report ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Check:
    """One expectation of a step and what the API actually returned."""

    name: str
    expected: str
    actual: str
    ok: bool


def expect(name: str, actual: Any, expected: Any) -> Check:
    return Check(name, show(expected), show(actual), actual == expected)


class Report:
    """Prints the walkthrough and counts the step results."""

    def __init__(self, out: TextIO, color: bool = False) -> None:
        self.out = out
        self.color = color
        self.passed = 0
        self.failed = 0
        self.skipped = 0

    @property
    def exit_code(self) -> int:
        return 1 if self.failed else 0

    def _paint(self, text: str, style: str | None) -> str:
        return f"\033[{style}m{text}\033[0m" if self.color and style else text

    def text(self, text: str = "", style: str | None = None) -> None:
        for line in wrap(printable(text), WIDTH):
            print(self._paint(line, style), file=self.out)

    def rule(self, char: str = "-") -> None:
        print(char * WIDTH, file=self.out)

    def scenario(self, number: int, title: str, summary: str) -> None:
        self.text()
        self.rule("=")
        self.text(f"시나리오 {number}. {title}", BOLD)
        self.text(summary)
        self.rule("=")

    def step(self, number: str, title: str) -> None:
        self.text()
        self.text(f"[{number}] {title}", BOLD)

    def row(self, label: str, value: Any, style: str | None = None) -> None:
        """One ``label  value`` line; a list value is one line per entry."""

        gap = " " * max(LABEL_WIDTH - display_width(label), 0)
        head = f"{INDENT}{label}{gap} "
        entries = value if isinstance(value, list) else [value]
        lines = [
            line
            for entry in entries or ["-"]
            for line in wrap(show(entry), WIDTH - display_width(head))
        ]
        for index, line in enumerate(lines):
            prefix = head if index == 0 else " " * display_width(head)
            print(prefix + self._paint(line, style), file=self.out)

    def verdict(self, checks: Sequence[Check]) -> None:
        """Print what the step expected and whether the API matched it."""

        self.row("기대", pack([f"{check.name}={check.expected}" for check in checks], ", "))
        misses = [check for check in checks if not check.ok]
        if not misses:
            self.passed += 1
            self.row("판정", "PASS", GREEN)
            return
        self.failed += 1
        self.row(
            "판정",
            [f"FAIL  {c.name}: 기대 {c.expected}, 실제 {c.actual}" for c in misses],
            RED,
        )

    def skip(self, number: str, title: str, reason: str) -> None:
        self.step(number, title)
        self.skipped += 1
        self.row("판정", f"SKIP  {reason}", YELLOW)

    def broken(self, number: int, error: Exception) -> None:
        """A scenario stopped because a request could not be completed."""

        self.failed += 1
        self.text()
        self.row("판정", f"FAIL  시나리오 {number} 중단, 요청 실패: {error!r}", RED)

    def summary(self) -> None:
        total = self.passed + self.failed + self.skipped
        if self.failed:
            outcome = "실패한 단계가 있습니다"
        elif self.skipped:
            outcome = "실행한 단계 통과"
        else:
            outcome = "모든 단계 통과"
        self.text()
        self.rule("=")
        self.text(
            f"요약: {total}단계 중 PASS {self.passed}, FAIL {self.failed}, "
            f"SKIP {self.skipped} - {outcome}",
            RED if self.failed else GREEN,
        )


@dataclass
class Run:
    """What every scenario shares for one run of the walkthrough."""

    store: str
    report: Report
    rng: random.Random
    demo_tools: bool
    llm_mode: str


Scenario = Callable[[httpx.AsyncClient, Run], Awaitable[None]]


# ── scenario 1: one word, several meanings ───────────────────────────────


@dataclass(frozen=True)
class ChatCase:
    """One chat message and what the classifier is expected to decide."""

    number: str
    title: str
    message: str
    # Keys: intent, sub_intent, source, agent, guard, reason.
    expected: dict[str, str]
    page: str | None = None
    same_session: bool = False  # continue the session of the previous case
    mock_llm_reply: str | None = None


def decision_path(steps: Any) -> list[str]:
    """``SESSION skip → RULE match(규칙 ...)``, broken only at the arrows."""

    parts = []
    for step in steps if isinstance(steps, list) else []:
        part = f"{show(dig(step, 'stage'))} {show(dig(step, 'outcome'))}"
        detail = dig(step, "detail")
        if detail and dig(step, "outcome") != "skip":
            part += f"({printable(detail)})"
        parts.append(part)

    return pack(parts, " → ", leading=True)


def actual_of(reply: Reply, key: str) -> Any:
    """The response field a ``ChatCase.expected`` key refers to."""

    paths = {
        "agent": ("trace", "agent"),
        "guard": ("trace", "llm", "guard", "verdict"),
        "reason": ("trace", "llm", "guard", "reason"),
    }
    return reply.get(*paths.get(key, (key,)))


async def chat_step(
    api: Api, report: Report, case: ChatCase, session_id: str | None = None
) -> Reply:
    """Send one message and print how it was classified, routed and answered."""

    report.step(case.number, case.title)
    reply = await api.chat(
        case.message, session_id=session_id, page=case.page, mock_llm_reply=case.mock_llm_reply
    )
    report.row("질의", case.message)
    report.row("화면 맥락", case.page or "없음")
    if session_id:
        report.row("세션", f"앞 단계와 같은 세션 ({show(reply.get('session_id'))})")
    if reply.status != 200:
        report.row("HTTP", reply.http)

    report.row("판단 경로", decision_path(reply.get("trace", "steps")))
    resolved = reply.get("trace", "resolved_query")
    if resolved and resolved != case.message:
        report.row("해석된 질의", resolved)
    llm = reply.get("trace", "llm")
    if llm is not None:
        report.row("LLM 원문", dig(llm, "raw_output"))
        verdict = show(dig(llm, "guard", "verdict"))
        reason = dig(llm, "guard", "reason")
        if reason:
            verdict += f", 사유 {show(reason)} ({show(dig(llm, 'guard', 'detail'))})"
        report.row("가드 판정", verdict)
    report.row("intent", f"{show(reply.get('intent'))} / {show(reply.get('sub_intent'))}")
    params = reply.get("trace", "params")
    if params:
        report.row("파라미터", ", ".join(f"{key}={show(value)}" for key, value in params.items()))
    report.row("source", reply.get("source"))
    report.row("담당", reply.get("trace", "agent"))
    report.row("답변", str(reply.get("answer") or "").split("\n")[0])

    checks = [expect(key, actual_of(reply, key), value) for key, value in case.expected.items()]
    checks.append(expect("HTTP", reply.status, 200))
    if case.mock_llm_reply is not None:
        raw = dig(llm, "raw_output")
        checks.append(Check("LLM 원문", "지정한 응답", show(raw), raw == case.mock_llm_reply))
    report.verdict(checks)
    return reply


ROUTING_CASES = (
    ChatCase(
        "1-1",
        "고객 주문 건수를 묻는 '주문'은 매출 분석으로",
        "전월 대비 배달 주문 건수 비교해줘",
        {"intent": "CHANNEL_ANALYSIS", "source": "RULE", "agent": "sales_agent"},
    ),
    ChatCase(
        "1-2",
        "주문 건수의 추이도 매출 분석으로",
        "주문 건수 추이 알려줘",
        {"intent": "TREND", "source": "RULE", "agent": "sales_agent"},
    ),
    ChatCase(
        "1-3",
        "'~처럼 주문해줘'의 '주문'은 발주로",
        "지난주 화요일처럼 주문해줘",
        {"intent": "order_like_reference", "source": "RULE", "agent": "order_agent"},
    ),
    ChatCase(
        "1-4",
        "규칙에 없는 말은 지금 보고 있는 화면으로 결정",
        "수량 좀 줄여줘",
        {"intent": "ORDER", "sub_intent": "ORDER_ADJUST", "source": "CONTEXT"},
        page="orders",
    ),
    ChatCase(
        "1-5",
        "같은 세션의 짧은 후속 질문은 직전 의도를 승계",
        "왜?",
        {"intent": "ORDER", "sub_intent": "ORDER_RATIONALE", "source": "SESSION"},
        same_session=True,
    ),
    ChatCase(
        "1-6",
        "작년 명절과 비교하는 '주문'도 발주로",
        "작년 추석 연휴 전 주문과 비교해줘",
        {"intent": "order_compare_special", "source": "RULE", "agent": "order_agent"},
    ),
)


async def scenario_order_ambiguity(client: httpx.AsyncClient, run: Run) -> None:
    """The same word '주문' reaches different agents, and each response says why."""

    api, report = Api(client, run.store), run.report
    report.scenario(
        1,
        "'주문' 모호성 분기",
        "'주문'은 고객 주문(매출 지표)일 수도, 발주일 수도 있습니다. 분류는 SESSION → RULE → "
        "CONTEXT → LLM → FALLBACK 순서로 진행하고, 먼저 결정한 단계가 source 로 남습니다. "
        "단계마다 POST /api/v1/chat 을 한 번 호출합니다.",
    )
    session_id = None
    for case in ROUTING_CASES:
        reply = await chat_step(api, report, case, session_id if case.same_session else None)
        session_id = reply.get("session_id")


# ── order views ──────────────────────────────────────────────────────────


def items_of(view: Any) -> list[dict[str, Any]]:
    items = dig(view, "items")
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def quantities_of(view: Any) -> dict[str, int]:
    return {str(item.get("product_id")): item.get("quantity") for item in items_of(view)}


def plan_text(view: Any) -> str:
    """``모닝빵 93개, 브라우니 58개`` from an order view."""

    items = items_of(view)
    return ", ".join(f"{show(i.get('product_name'))} {count(i.get('quantity'))}" for i in items)


def guard_text(view: Any) -> str:
    """The duplicate window of an order view: inactive, or active with the seconds left."""

    guard = dig(view, "workflow", "duplicate_guard")
    if not isinstance(guard, dict):
        return "-"
    if not guard.get("active"):
        return "비활성"
    remaining, ttl = seconds(guard.get("remaining_seconds")), seconds(guard.get("ttl_seconds"))
    return f"활성, 남은 시간 {remaining} / {ttl}"


def in_window(reply: Reply) -> bool:
    """True if the plan of this order view is inside the duplicate window."""

    return bool(reply.get("workflow", "duplicate_guard", "active"))


def risk_rows(report: Report, checked: Reply) -> None:
    """Print the risk level and the items a risk check flagged."""

    report.row(
        "위험 수준",
        f"{show(checked.get('risk', 'level'))} ({show(checked.get('risk', 'summary'))})",
    )
    flagged = [
        f"{show(item.get('risk_type'))} {show(item.get('product_name'))} "
        f"{count(item.get('quantity'))} / 기준 {count(item.get('expected_quantity'))}: "
        f"{show(item.get('message'))}"
        for item in items_of(checked.get("risk"))
    ]
    report.row("위험 품목", flagged or ["없음"])


def risk_type_of(checked: Reply, product_id: Any) -> str | None:
    for item in items_of(checked.get("risk")):
        if item.get("product_id") == product_id:
            return item.get("risk_type")
    return None


def confirm_rows(report: Report, label: str, reply: Reply, before: Any) -> None:
    """Print a confirm response: HTTP status, status change, result and duplicate details."""

    if reply.status != 200:
        report.row(label, f"HTTP {reply.http}")
        return
    after = reply.get("order", "status")
    report.row(label, f"HTTP {reply.http}, 상태 {show(before)} → {show(after)}")
    report.row(f"{label} 결과", f"{show(reply.get('result'))} ({show(reply.get('message'))})")
    if reply.get("result") == "DUPLICATE":
        report.row("원 주문 ID", reply.get("original_order_id"))
        ttl = reply.get("order", "workflow", "duplicate_guard", "ttl_seconds")
        report.row(
            "남은 시간",
            f"{seconds(reply.get('retry_after_seconds'))} (중복 방지 창 {seconds(ttl)})",
        )
    else:
        report.row("중복 방지", guard_text(reply.get("order")))


def within_window(reply: Reply) -> Check:
    """The seconds left on a DUPLICATE answer must be inside the server's window."""

    remaining = reply.get("retry_after_seconds")
    ttl = reply.get("order", "workflow", "duplicate_guard", "ttl_seconds")
    ok = isinstance(remaining, int | float) and isinstance(ttl, int | float)
    return Check(
        "남은 시간",
        f"0초 초과 {seconds(ttl)} 이하",
        seconds(remaining),
        ok and 0 < remaining <= ttl,
    )


# ── scenario 2: the approval flow ────────────────────────────────────────


def nearby(quantity: int) -> list[int]:
    """Other quantities within 15% of ``quantity``: well inside the 80-130% risk band."""

    low, high = math.ceil(quantity * 0.85), math.floor(quantity * 1.15)
    return [value for value in range(low, high + 1) if value != quantity]


async def edit_outside_window(
    api: Api, draft_id: Any, choices: Sequence[dict[Any, Any]]
) -> tuple[Reply, int]:
    """Apply the first of ``choices`` that leaves the draft outside the duplicate window.

    Returns the edited draft and how many choices were passed over.
    """

    for passed_over, quantities in enumerate(choices):
        edited = await api.edit_draft(draft_id, quantities)
        if edited.status != 200 or not in_window(edited) or passed_over + 1 == len(choices):
            return edited, passed_over
    raise ValueError("no quantities to choose from")


async def recheck(api: Api, report: Report, before: Reply, edited: Reply, note: str = "") -> Reply:
    """Print an edit, run the risk check that has to follow it, and print that too."""

    previous = quantities_of(before.body)
    changes = [
        f"{show(item.get('product_name'))} "
        f"{count(previous.get(item.get('product_id')))} → {count(item.get('quantity'))}"
        for item in items_of(edited.body)
        if item.get("quantity") != previous.get(item.get("product_id"))
    ]
    report.row("수량 수정", (", ".join(changes) or "-") + note)
    report.row(
        "초안 수정",
        f"HTTP {edited.http}, 상태 {show(before.get('status'))} → {show(edited.get('status'))}",
    )
    checked = await api.check_risk(before.get("draft_order_id"))
    report.row(
        "위험 재계산",
        f"HTTP {checked.http}, 상태 {show(edited.get('status'))} → {show(checked.get('status'))}",
    )
    risk_rows(report, checked)
    return checked


async def scenario_order_approval(client: httpx.AsyncClient, run: Run) -> None:
    """A recommendation becomes an order only through a reviewed, risk-checked draft."""

    api, report = Api(client, run.store), run.report
    report.scenario(
        2,
        "발주 승인 흐름",
        "추천안은 초안(DRAFT)이 될 뿐입니다. 수량을 고치면 초안은 DRAFT 로 돌아가고, "
        "위험 재계산(RISK_CHECKED)을 거친 초안만 사람이 확정(CONFIRMED)할 수 있습니다.",
    )

    report.step("2-1", "추천 3안 조회")
    options = await api.options()
    choices = options.get("options")
    choices = choices if isinstance(choices, list) else []
    report.row("요청", f"GET /api/v1/orders/{run.store}/options")
    report.row("HTTP", options.http)
    if options.status == 200:
        report.row(
            "발주 대상일",
            f"{show(options.get('target_date'))} (마감 {show(options.get('deadline'))}), "
            f"4주 평균 {count(options.get('four_week_avg_quantity'))}",
        )
    for index, option in enumerate(choices, start=1):
        deviation = dig(option, "deviation_from_avg_pct")
        lines = [
            f"{show(dig(option, 'option_id'))} ({show(dig(option, 'label'))})",
            f"기준일 {show(dig(option, 'reference_date'))}, "
            f"수량 {count(dig(option, 'total_quantity'))}, 4주 평균 대비 "
            + (f"{deviation:+.1f}%" if isinstance(deviation, int | float) else "비교 불가"),
        ]
        flags = dig(option, "flags") or []
        notes = dig(option, "notes") or []
        for position, flag in enumerate(flags):
            note = notes[position] if position < len(notes) else ""
            lines.append(f"플래그 {show(flag)}: {show(note)}")
        report.row(f"추천안 {index}", lines if flags else [*lines, "플래그 없음"])
    report.verdict([expect("HTTP", options.status, 200), expect("추천안 수", len(choices), 3)])

    report.step("2-2", "추천안 option_last_week 로 초안 생성")
    draft = await api.create_draft(option_id="option_last_week")
    draft_id = draft.get("draft_order_id")
    report.row("요청", "POST /api/v1/orders/draft (option_id=option_last_week)")
    report.row("HTTP", draft.http)
    report.row("초안 ID", draft_id)
    report.row("상태", draft.get("status"))
    report.row(
        "수량 합계",
        f"{count(draft.get('total_quantity'))}, {count(draft.get('total_amount'), '원')} "
        f"(품목 {len(items_of(draft.body))}개)",
    )
    report.row("가능한 동작", ", ".join(draft.get("workflow", "allowed_actions") or []))
    report.row("중복 방지", guard_text(draft.body))
    report.verdict(
        [expect("HTTP", draft.status, 201), expect("상태", draft.get("status"), "DRAFT")]
    )

    report.step("2-3", "채팅에서 확정을 요청한 뒤 위험 재계산 없이 확정 시도")
    message = "이대로 주문 확정해줘"
    chat = await api.chat(message)
    actions = [dig(action, "type") for action in chat.get("actions") or []]
    report.row("질의", message)
    report.row("채팅 응답", f"HTTP {chat.http}, {show(chat.get('sub_intent'))}")
    report.row("답변", chat.get("answer"))
    report.row("제안 동작", actions)
    early = await api.confirm(draft_id)
    current = await api.get_draft(draft_id)
    report.row("요청", "POST /api/v1/orders/confirm")
    report.row("HTTP", early.http)
    report.row("초안 재조회", f"상태 {show(current.get('status'))}")
    report.verdict(
        [
            expect("채팅 HTTP", chat.status, 200),
            expect("의도", chat.get("sub_intent"), "ORDER_CONFIRM_REQUEST"),
            expect("제안 동작", actions, ["open_order_options"]),
            expect("HTTP", early.status, 409),
            expect("code", early.get("detail", "code"), "risk_check_required"),
            expect("상태", current.get("status"), "DRAFT"),
        ]
    )

    # The two largest lines give the widest choice of in-range quantities later on.
    largest = sorted(items_of(draft.body), key=lambda item: -int(item.get("quantity") or 0))
    cut, raised = (largest + [{}, {}])[:2]
    cut_id, cut_name, cut_base = cut.get("product_id"), cut.get("product_name"), cut.get("quantity")
    raised_id, raised_name = raised.get("product_id"), raised.get("product_name")
    raised_base = raised.get("quantity")

    report.step("2-4", "한 품목을 50%로 줄이고 위험 재계산")
    edited = await api.edit_draft(draft_id, {cut_id: math.floor(int(cut_base or 0) * 0.5)})
    checked = await recheck(api, report, draft, edited)
    report.verdict(
        [
            expect("수정 후 상태", edited.get("status"), "DRAFT"),
            expect("재계산 후 상태", checked.get("status"), "RISK_CHECKED"),
            expect("위험 수준", checked.get("risk", "level"), "HIGH"),
            expect(show(cut_name), risk_type_of(checked, cut_id), "SHORTAGE"),
        ]
    )

    report.step("2-5", "다른 품목을 150%로 늘리고 위험 재계산")
    widened = await api.edit_draft(draft_id, {raised_id: math.ceil(int(raised_base or 0) * 1.5)})
    rechecked = await recheck(api, report, checked, widened)
    report.verdict(
        [
            expect("수정 후 상태", widened.get("status"), "DRAFT"),
            expect("재계산 후 상태", rechecked.get("status"), "RISK_CHECKED"),
            expect(show(cut_name), risk_type_of(rechecked, cut_id), "SHORTAGE"),
            expect(show(raised_name), risk_type_of(rechecked, raised_id), "WASTE"),
        ]
    )

    report.step("2-6", "두 품목을 범위 안으로 되돌리고 위험 재계산")
    # Never back to the recommended quantities themselves: confirming the untouched
    # option would leave step 2-3 of the next run inside the duplicate window.
    pairs = list(itertools.product(nearby(int(cut_base or 0)), nearby(int(raised_base or 0))))
    run.rng.shuffle(pairs)
    restored, passed_over = await edit_outside_window(
        api,
        draft_id,
        [{cut_id: first, raised_id: second} for first, second in pairs[:MAX_PLAN_ATTEMPTS]]
        or [{cut_id: cut_base, raised_id: raised_base}],
    )
    if passed_over:
        report.row("재선택", f"중복 방지 창 안에 있는 수량 조합 {passed_over}개를 건너뜀")
    settled = await recheck(api, report, rechecked, restored, " (실행마다 다른 수량)")
    report.verdict(
        [
            expect("수정 후 상태", restored.get("status"), "DRAFT"),
            expect("재계산 후 상태", settled.get("status"), "RISK_CHECKED"),
            expect("위험 수준", settled.get("risk", "level"), "LOW"),
        ]
    )

    report.step("2-7", "확정")
    confirmed = await api.confirm(draft_id)
    report.row("요청", "POST /api/v1/orders/confirm")
    confirm_rows(report, "확정", confirmed, settled.get("status"))
    if confirmed.status == 200:
        report.row(
            "확정자",
            f"{show(confirmed.get('order', 'confirmed_by'))}, "
            f"{show(confirmed.get('order', 'confirmed_at'))}",
        )
    report.verdict(
        [
            expect("HTTP", confirmed.status, 200),
            expect("확정 결과", confirmed.get("result"), "CONFIRMED"),
            expect("상태", confirmed.get("order", "status"), "CONFIRMED"),
        ]
    )


# ── scenario 3: the duplicate window ─────────────────────────────────────


def plan_series(rng: random.Random, product_ids: Sequence[str]) -> Iterator[dict[str, int]]:
    """Endless order plans, each differing from the others in exactly one quantity.

    The starting quantities are random, so two runs rarely meet. The caller
    still asks the API whether a plan is inside the duplicate window.
    """

    base = {product_id: rng.randint(40, 160) for product_id in product_ids}
    for step in itertools.count():
        plan = dict(base)
        if product_ids:
            plan[product_ids[-1]] += step
        yield plan


async def draft_outside_window(api: Api, plans: Iterator[dict[str, int]]) -> tuple[Reply, int]:
    """Create a draft from the first plan the server does not treat as a duplicate.

    Returns the draft and how many plans were passed over. A plan passed over
    stays behind as an unconfirmed draft.
    """

    passed_over = 0
    draft = await api.create_draft(quantities=next(plans))
    while draft.status == 201 and in_window(draft) and passed_over < MAX_PLAN_ATTEMPTS - 1:
        draft = await api.create_draft(quantities=next(plans))
        passed_over += 1
    return draft, passed_over


async def risk_checked(api: Api, report: Report, draft: Reply, passed_over: int = 0) -> Reply:
    """Print a new draft, run its risk check, print that, and return the checked draft."""

    report.row("주문안", plan_text(draft.body) or "-")
    report.row("fingerprint", draft.get("workflow", "duplicate_guard", "fingerprint"))
    if passed_over:
        report.row("재선택", f"중복 방지 창 안에 있는 주문안 {passed_over}개를 건너뜀")
    report.row(
        "초안 생성",
        f"HTTP {draft.http}, 상태 {show(draft.get('status'))}, "
        f"초안 ID {show(draft.get('draft_order_id'))}",
    )
    report.row("중복 방지", guard_text(draft.body))
    checked = await api.check_risk(draft.get("draft_order_id"))
    report.row(
        "위험 재계산",
        f"HTTP {checked.http}, 상태 {show(draft.get('status'))} → {show(checked.get('status'))}, "
        f"위험 수준 {show(checked.get('risk', 'level'))}",
    )
    return checked


async def scenario_duplicate_guard(client: httpx.AsyncClient, run: Run) -> None:
    """The same plan confirmed twice inside the window is saved once."""

    api, report = Api(client, run.store), run.report
    report.scenario(
        3,
        "30초 중복 확정 방지",
        "같은 점포의 같은 품목·수량 조합은 확정 뒤 일정 시간 동안 다시 저장되지 않습니다. "
        "수량이 하나라도 다르면 다른 주문안이고, 저장에 실패한 확정은 재시도를 막지 않습니다.",
    )
    # A manual plan needs orderable products: take the two largest lines of a recommendation.
    choices = (await api.options()).get("options")
    recommended = items_of(choices[0] if isinstance(choices, list) and choices else None)
    recommended.sort(key=lambda item: -int(item.get("quantity") or 0))
    plans = plan_series(run.rng, [str(item.get("product_id")) for item in recommended[:2]])

    report.step("3-1", "새 주문안을 확정한 뒤 같은 초안을 곧바로 다시 확정")
    first, passed_over = await draft_outside_window(api, plans)
    first_id = first.get("draft_order_id")
    checked = await risk_checked(api, report, first, passed_over)
    confirmed = await api.confirm(first_id)
    confirm_rows(report, "확정", confirmed, checked.get("status"))
    again = await api.confirm(first_id)
    confirm_rows(report, "재확정", again, confirmed.get("order", "status"))
    report.verdict(
        [
            expect("확정 결과", confirmed.get("result"), "CONFIRMED"),
            expect("재확정 결과", again.get("result"), "DUPLICATE"),
            expect("원 주문 ID", again.get("original_order_id"), first_id),
            within_window(again),
        ]
    )

    report.step("3-2", "같은 품목·수량으로 새 초안을 만들어 확정")
    second = await api.create_draft(quantities=quantities_of(first.body))
    second_id = second.get("draft_order_id")
    checked = await risk_checked(api, report, second)
    duplicate = await api.confirm(second_id)
    confirm_rows(report, "확정", duplicate, checked.get("status"))
    stored = await api.get_draft(second_id)
    report.row(
        "초안 재조회",
        f"HTTP {stored.http}, 상태 {show(stored.get('status'))}, "
        f"확정자 {show(stored.get('confirmed_by'))}",
    )
    report.verdict(
        [
            expect("확정 결과", duplicate.get("result"), "DUPLICATE"),
            expect("원 주문 ID", duplicate.get("original_order_id"), first_id),
            expect("두 번째 초안 상태", stored.get("status"), "RISK_CHECKED"),
        ]
    )

    report.step("3-3", "수량 하나를 바꾼 새 초안을 확정")
    changed, passed_over = await draft_outside_window(api, plans)
    checked = await risk_checked(api, report, changed, passed_over)
    accepted = await api.confirm(changed.get("draft_order_id"))
    confirm_rows(report, "확정", accepted, checked.get("status"))
    report.verdict(
        [
            expect("확정 결과", accepted.get("result"), "CONFIRMED"),
            expect("상태", accepted.get("order", "status"), "CONFIRMED"),
        ]
    )

    title = "저장 실패(X-Demo-Fault: save_error) 뒤 재시도"
    if not run.demo_tools:
        report.skip("3-4", title, "서버 설정이 DEMO_TOOLS=false 이라 저장 장애 시연을 건너뜁니다.")
        return
    if run.llm_mode == "live":
        # The fault header is a demo tool: a server on a live LLM ignores it.
        report.skip("3-4", title, "서버 설정이 LLM_MODE=live 이라 저장 장애 시연을 건너뜁니다.")
        return
    report.step("3-4", title)
    other, passed_over = await draft_outside_window(api, plans)
    other_id = other.get("draft_order_id")
    checked = await risk_checked(api, report, other, passed_over)
    failed = await api.confirm(other_id, save_error=True)
    confirm_rows(report, "확정(장애)", failed, checked.get("status"))
    stored = await api.get_draft(other_id)
    report.row(
        "초안 재조회",
        f"HTTP {stored.http}, 상태 {show(stored.get('status'))}, "
        f"중복 방지 {guard_text(stored.body)}",
    )
    retried = await api.confirm(other_id)
    confirm_rows(report, "재시도", retried, stored.get("status"))
    report.verdict(
        [
            expect("장애 HTTP", failed.status, 503),
            expect("code", failed.get("detail", "code"), "save_failed"),
            expect("실패 후 상태", stored.get("status"), "RISK_CHECKED"),
            expect(
                "duplicate_guard.active",
                stored.get("workflow", "duplicate_guard", "active"),
                False,
            ),
            expect("재시도 결과", retried.get("result"), "CONFIRMED"),
        ]
    )


# ── scenario 4: the LLM guardrail ────────────────────────────────────────

GUARDRAIL_CASES = (
    ChatCase(
        "4-1",
        "규칙에 없는 질문은 LLM 이 분류하고, 응답은 가드레일을 통과해야 반영",
        UNRULED_QUESTION,
        {"source": "LLM", "guard": "PASS"},
    ),
    ChatCase(
        "4-2",
        "LLM 이 잘린 JSON 을 돌려준 경우",
        UNRULED_QUESTION,
        {"guard": "BLOCK", "reason": "invalid_json", "source": "FALLBACK"},
        mock_llm_reply='{"intent": "TREND"',
    ),
    ChatCase(
        "4-3",
        "LLM 이 허용 목록에 없는 의도를 돌려준 경우",
        UNRULED_QUESTION,
        {"guard": "BLOCK", "reason": "intent_not_allowed", "source": "FALLBACK"},
        mock_llm_reply='{"intent": "DROP_ALL_ORDERS", "params": {}}',
    ),
    ChatCase(
        "4-4",
        "LLM 이 스키마에 없는 파라미터(SQL, confirm)를 끼워 넣은 경우",
        UNRULED_QUESTION,
        {"guard": "BLOCK", "reason": "invalid_params", "source": "FALLBACK"},
        mock_llm_reply='{"intent": "ORDER", "params": {"sql": "DROP TABLE orders", "confirm": true}}',
    ),
    ChatCase(
        "4-5",
        "LLM 이 객체가 아닌 배열을 돌려준 경우",
        UNRULED_QUESTION,
        {"guard": "BLOCK", "reason": "not_json_object", "source": "FALLBACK"},
        mock_llm_reply='[{"intent": "ORDER"}]',
    ),
)


def order_states(listing: Reply) -> list[tuple[Any, Any]]:
    """``(order id, status)`` of every order in the store's order list."""

    orders = listing.get("orders")
    orders = orders if isinstance(orders, list) else []
    return [(dig(order, "draft_order_id"), dig(order, "status")) for order in orders]


def states_text(listing: Reply) -> str:
    states = order_states(listing)
    by_status = Counter(show(status) for _, status in states)
    detail = ", ".join(f"{status} {number}건" for status, number in sorted(by_status.items()))
    return f"HTTP {listing.http}, 주문 {len(states)}건" + (f" ({detail})" if detail else "")


async def scenario_llm_guardrail(client: httpx.AsyncClient, run: Run) -> None:
    """A reply the guard rejects never routes a request, and chat never writes an order."""

    api, report = Api(client, run.store), run.report
    report.scenario(
        4,
        "LLM 가드레일 차단",
        "LLM 응답은 JSON 객체 하나, 허용 목록의 intent, 정해진 params 스키마를 모두 만족해야 "
        "합니다. 차단되면 source 는 LLM 이 아니라 FALLBACK 으로 남습니다. 4-2 부터는 요청 본문의 "
        "debug.mock_llm_reply 로 Mock LLM 의 응답을 지정합니다.",
    )
    before = await api.orders()
    skip_reason = ""
    if not run.demo_tools:
        skip_reason = "서버 설정이 DEMO_TOOLS=false 이라 지정된 LLM 응답 시연을 건너뜁니다."
    elif run.llm_mode != "mock":
        skip_reason = f"서버 설정이 LLM_MODE={run.llm_mode} 이라 지정된 LLM 응답 시연을 건너뜁니다."
    for case in GUARDRAIL_CASES:
        if case.mock_llm_reply is not None and skip_reason:
            report.skip(case.number, case.title, skip_reason)
        else:
            await chat_step(api, report, case)
    after = await api.orders()

    report.step("4-6", "대화는 주문을 만들거나 확정하지 않는다")
    report.row("요청", f"GET /api/v1/orders/{run.store} (시나리오 시작 전과 끝난 뒤)")
    report.row("시작 전", states_text(before))
    report.row("끝난 뒤", states_text(after))
    unchanged = order_states(before) == order_states(after)
    report.verdict(
        [
            expect("HTTP", f"{before.status}/{after.status}", "200/200"),
            expect("주문 수", len(order_states(after)), len(order_states(before))),
            Check(
                "주문 ID와 상태",
                "시작 전과 같음",
                "시작 전과 같음" if unchanged else "달라짐",
                unchanged,
            ),
        ]
    )


# ── runner ───────────────────────────────────────────────────────────────

SCENARIOS: dict[int, Scenario] = {
    1: scenario_order_ambiguity,
    2: scenario_order_approval,
    3: scenario_duplicate_guard,
    4: scenario_llm_guardrail,
}


class ServerUnavailable(Exception):
    """The health check did not answer, so no scenario was run."""


async def run_walkthrough(
    client: httpx.AsyncClient,
    *,
    store: str = DEFAULT_STORE,
    scenarios: Sequence[int] = tuple(SCENARIOS),
    out: TextIO | None = None,
    color: bool = False,
    rng: random.Random | None = None,
) -> Report:
    """Run the chosen scenarios with ``client`` and return the counted results."""

    report = Report(out or sys.stdout, color)
    try:
        health = await Api(client, store).health()
    except httpx.HTTPError as error:
        raise ServerUnavailable(f"{type(error).__name__}: {error}") from error
    if health.status != 200:
        raise ServerUnavailable(f"GET /health -> HTTP {health.status}")

    llm_mode, demo_tools = health.get("llm_mode"), health.get("demo_tools")
    run = Run(
        store=store,
        report=report,
        rng=rng or random.Random(),
        demo_tools=demo_tools is True,
        llm_mode=show(llm_mode),
    )

    report.rule("=")
    report.text("F&B AI POS 데모 워크스루", BOLD)
    report.text(
        "실행 중인 API 에 요청을 보내고, 응답에 담긴 판단 근거를 단계별로 보여 줍니다. "
        "아래 값은 모두 API 응답에서 읽은 것입니다."
    )
    report.rule("=")
    report.row("서버", str(client.base_url))
    report.row(
        "서버 설정",
        f"LLM_MODE={show(llm_mode)}, DEMO_TOOLS={show(demo_tools)}, "
        f"DB={show(health.get('database'))}",
    )
    report.row("점포", store)
    report.row("요청 헤더", ", ".join(f"{key}: {value}" for key, value in HEADERS.items()))
    report.row("시나리오", ", ".join(str(number) for number in scenarios))

    for number in scenarios:
        try:
            await SCENARIOS[number](client, run)
        except httpx.HTTPError as error:
            report.broken(number, error)
    report.summary()
    return report


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the demo scenarios against a running server and print each decision."
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="server address")
    parser.add_argument("--store", default=DEFAULT_STORE, help="store id to run against")
    parser.add_argument(
        "--scenario",
        default="all",
        choices=["all", *(str(number) for number in SCENARIOS)],
        help="one scenario, or all of them (default)",
    )
    parser.add_argument("--no-color", action="store_true", help="plain text without ANSI colors")
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> int:
    scenarios = tuple(SCENARIOS) if args.scenario == "all" else (int(args.scenario),)
    color = not args.no_color and sys.stdout.isatty() and "NO_COLOR" not in os.environ
    async with httpx.AsyncClient(base_url=args.base_url, timeout=30.0) as client:
        try:
            report = await run_walkthrough(
                client, store=args.store, scenarios=scenarios, color=color
            )
        except ServerUnavailable as error:
            print(f"서버에 연결할 수 없습니다: {args.base_url} ({error})", file=sys.stderr)
            print("서버를 먼저 실행하세요. 예: uvicorn app.main:app --port 8000", file=sys.stderr)
            return 2
    return report.exit_code


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(_run(parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
