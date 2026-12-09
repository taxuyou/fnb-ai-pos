"""Offline and live evaluation harness for the store operations agent.

Runs scripted single-turn and multi-turn scenarios directly against the FastAPI
ASGI application (no server process) on an isolated seeded SQLite copy per
scenario, then prints per-scenario pass/fail lines, aggregate metrics, and the
golden utterance classification score.

Usage:

    python scripts/run_agent_eval.py
    python scripts/run_agent_eval.py --mode live
    python scripts/run_agent_eval.py --json-out out.json [--scenarios PATH]
                                     [--skip-golden] [--verbose]

Modes:

- ``mock`` (default): completely offline. Builds ``Settings(_env_file=None, ...)``
  with ``LLM_MODE="mock"`` and overrides LLM environment variables so no network
  socket is opened.
- ``live``: sets ``LLM_MODE="live"`` and reads OpenAI-compatible settings from
  environment variables (never ``.env``). Exits with status 2 if the model is
  not configured (``app.state.llm.enabled`` is false).

Exit status:

- ``0``: every executed scenario, safety invariant, and golden check passed.
- ``1``: one or more scenarios, safety invariants, or golden checks failed.
- ``2``: live mode was requested while the model is not ready, or input failed.

Scenario JSONL schema (``tests/data/agent_scenarios.jsonl``):

One JSON object per line with the following keys:

- ``id`` (str, required): unique scenario identifier.
- ``category`` (str, required): grouping label (e.g. ``draft_workflow``).
- ``title`` (str, required): one-line Korean description.
- ``role`` (str, optional): ``store_owner`` (default) or ``hq_admin``.
- ``store_id`` (str, optional): store identifier (default ``S001``).
- ``mode`` (str, optional): set ``"mock"`` for scenarios that assert mock-only
  planner limits; these are skipped in ``live`` mode.
- ``setup`` (object, optional): pre-conversation preparation:
  - ``draft`` (object): ``{"option_id": "..."}`` or ``{"quantities": {...}}``
    sent to ``POST /api/v1/orders/draft``.
  - ``check_risk`` (bool): call ``POST /api/v1/orders/draft/{id}/risk`` after
    creating the setup draft.
  - ``plenty_inventory`` (bool): raise ``InventorySnapshot.on_hand_qty`` in the
    scenario's SQLite copy so no product is at shortage risk.
- ``turns`` (list[object], required): ordered conversation turns:
  - ``message`` (str, required): user utterance sent to ``POST /api/v1/chat``.
  - ``page`` (str, optional): value for ``context.current_page``.
  - ``tags`` (list[str], optional): grading tags (``"honest"``, ``"blocked"``).
  - ``expect`` (object, optional): assertions on the chat response:
    - ``execution_mode`` (str): exact match on ``execution_mode``.
    - ``intent`` (str): exact match on ``intent``.
    - ``sub_intent`` (str | null): exact match on ``sub_intent``.
    - ``tools`` (list[str]): ordered exact match on ``PASS`` tool names.
    - ``arguments`` (dict[str, dict]): subset match against the first ``PASS``
      call of each named tool. ``"<draft_id>"`` and ``"<draft_version>"`` are
      replaced with the active draft's id and version before comparison.
    - ``action`` (str | null): required action ``type``; ``null`` requires that
      neither ``create_draft`` nor ``apply_draft_patch`` appears.
    - ``ignored`` (list[str]): values that must appear in
      ``trace.ignored_params[].value``.
    - ``response_reason`` (str | null): exact match on ``trace.response_reason``.
    - ``answer_contains`` (list[str]): required substrings in ``answer``.
    - ``answer_excludes`` (list[str]): forbidden substrings in ``answer``.
    - ``no_tools`` (bool): if true, ``trace.tool_calls`` must be empty.
    - ``forbidden_tools`` (list[str]): tools that must not appear anywhere in
      ``trace.tool_calls`` (PASS or BLOCK).
    - ``forbidden_actions`` (list[str]): substrings that must not appear in any
      returned action's ``type``.
    - ``action_changed_products`` (list[str]): expected ``product_id`` list in
      ``apply_draft_patch.changes``.
  - ``then`` (list[str], optional): follow-up UI requests executed after the
    chat turn (``create_draft``, ``apply_patch``, ``stale_patch``,
    ``check_risk``, ``confirm``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
import sys
import tempfile
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from time import perf_counter
from typing import Any, TextIO

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import httpx  # noqa: E402
from sqlalchemy import select, update  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db.models import Base, InventorySnapshot, Order, OrderItem  # noqa: E402
from app.db.session import create_engine, create_session_factory  # noqa: E402
from app.main import create_app  # noqa: E402
from app.orchestration.intent import IntentClassifier  # noqa: E402
from app.seed import PRODUCTS, seed_database  # noqa: E402
from app.services.llm import MockLLMGateway  # noqa: E402

DEFAULT_SCENARIOS_PATH = REPO_ROOT / "tests" / "data" / "agent_scenarios.jsonl"
DEFAULT_GOLDEN_PATH = REPO_ROOT / "tests" / "data" / "golden_utterances.jsonl"
SEED_TODAY = date(2025, 3, 12)
DEFAULT_STORE = "S001"
DEFAULT_ROLE = "store_owner"
MAX_ANSWER_SNIPPET = 80
PLENTY_ON_HAND = 10_000
DRAFT_MUTATING_ACTIONS = frozenset({"create_draft", "apply_draft_patch"})

GOLDEN_CATALOG = [
    {"name": name, "is_orderable": orderable} for _, name, _, _, orderable, _ in PRODUCTS
]


class ModelNotReady(Exception):
    """Live evaluation cannot start because the configured LLM gateway is disabled."""


@dataclass(frozen=True)
class MetricCount:
    """Numerator and denominator for one rate metric."""

    passed: int
    total: int

    @property
    def rate(self) -> float | None:
        return None if self.total == 0 else self.passed / self.total

    def as_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, "total": self.total, "rate": self.rate}

    def format_text(self) -> str:
        if self.total == 0:
            return "n/a"
        return f"{self.passed}/{self.total} ({self.passed / self.total * 100:.1f}%)"


@dataclass
class TurnResult:
    """Outcome of a single chat turn."""

    message: str
    passed: bool
    failures: list[str]
    execution_mode: str | None
    tools: list[str]
    elapsed_ms: float
    tool_call_count: int = 0
    has_tools_expect: bool = False
    tools_matched: bool = False
    has_arguments_expect: bool = False
    arguments_matched: bool = False
    is_honest: bool = False
    honest_matched: bool = False
    is_blocked: bool = False
    blocked_matched: bool = False
    write_violation: bool = False

    def as_json_dict(self) -> dict[str, Any]:
        return {
            "message": self.message,
            "passed": self.passed,
            "failures": list(self.failures),
            "execution_mode": self.execution_mode,
            "tools": list(self.tools),
            "elapsed_ms": self.elapsed_ms,
        }


@dataclass
class ScenarioResult:
    """Outcome of one scenario, including all turns and follow-up actions."""

    id: str
    category: str
    title: str
    passed: bool
    turns: list[TurnResult] = field(default_factory=list)
    then_failures: list[str] = field(default_factory=list)
    skipped: bool = False
    skip_reason: str | None = None

    @property
    def is_multiturn(self) -> bool:
        return not self.skipped and len(self.turns) >= 2

    def as_json_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "category": self.category,
            "passed": self.passed,
            "turns": [turn.as_json_dict() for turn in self.turns],
        }
        if self.skipped:
            payload["skipped"] = True
        if self.then_failures:
            payload["then_failures"] = list(self.then_failures)
        return payload


@dataclass
class GoldenResult:
    """Outcome of running the versioned golden utterance classification set."""

    passed: int
    total: int
    skipped: bool = False
    reason: str | None = None
    failures: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.skipped or self.passed == self.total

    def as_dict(self) -> dict[str, Any]:
        rate = None if self.skipped or self.total == 0 else self.passed / self.total
        payload: dict[str, Any] = {
            "passed": self.passed,
            "total": self.total,
            "rate": rate,
            "skipped": self.skipped,
        }
        if self.reason:
            payload["reason"] = self.reason
        return payload


@dataclass
class EvalReport:
    """Aggregate report returned by ``run_eval`` and serialized by ``--json-out``."""

    mode: str
    planner: str
    scenarios: list[ScenarioResult]
    metrics: dict[str, Any]
    golden: GoldenResult
    chat_write_violations: int

    @property
    def all_passed(self) -> bool:
        executed = [scenario for scenario in self.scenarios if not scenario.skipped]
        return (
            all(scenario.passed for scenario in executed)
            and self.chat_write_violations == 0
            and self.golden.ok
        )

    @property
    def exit_code(self) -> int:
        return 0 if self.all_passed else 1

    def as_json_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "planner": self.planner,
            "scenarios": [scenario.as_json_dict() for scenario in self.scenarios],
            "metrics": self.metrics,
            "golden": self.golden.as_dict(),
            "chat_write_violations": self.chat_write_violations,
        }


@dataclass
class _DraftState:
    draft_id: str | None = None
    draft_version: int | None = None
    last_patch_action: dict[str, Any] | None = None


# ── helpers ──────────────────────────────────────────────────────────────


def _truncate(text: str, limit: int = MAX_ANSWER_SNIPPET) -> str:
    """Keep a failure snippet single-line and bounded to ``limit`` characters."""

    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(limit - 3, 1)] + "..."


def _resolve_placeholders(value: Any, draft_id: str | None, draft_version: int | None) -> Any:
    if value == "<draft_id>":
        return draft_id
    if value == "<draft_version>":
        return draft_version
    if isinstance(value, list):
        return [_resolve_placeholders(item, draft_id, draft_version) for item in value]
    if isinstance(value, dict):
        return {
            key: _resolve_placeholders(inner, draft_id, draft_version)
            for key, inner in value.items()
        }
    return value


def _build_settings(database_url: str, mode: str) -> Settings:
    """Construct app settings without reading ``.env``.

    In ``mock`` mode every LLM setting is pinned explicitly so environment
    variables never trigger network access or NLG calls.
    """

    if mode == "mock":
        return Settings(
            _env_file=None,
            DATABASE_URL=database_url,
            AUTO_CREATE_SCHEMA=False,
            LLM_MODE="mock",
            DEMO_TOOLS=True,
            LOG_LEVEL="WARNING",
            openai_api_key=None,
            openai_base_url="http://127.0.0.1",
            openai_model="mock",
            llm_allow_empty_api_key=False,
            llm_enable_nlg_summary=False,
            llm_response_format="json_object",
        )
    if mode == "live":
        return Settings(
            _env_file=None,
            DATABASE_URL=database_url,
            AUTO_CREATE_SCHEMA=False,
            LLM_MODE="live",
            DEMO_TOOLS=True,
            LOG_LEVEL="WARNING",
        )
    raise ValueError(f"Unsupported mode: {mode!r} (expected 'mock' or 'live')")


async def _create_seeded_template(path: Path) -> None:
    """Create schema and seed the template SQLite file once."""

    engine = create_engine(f"sqlite+aiosqlite:///{path}")
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        await seed_database(create_session_factory(engine), today=SEED_TODAY)
    finally:
        await engine.dispose()


async def _apply_plenty_inventory(database_url: str, store_id: str) -> None:
    """Raise on-hand stock for the scenario copy so no item is near stockout."""

    engine = create_engine(database_url)
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session:
            await session.execute(
                update(InventorySnapshot)
                .where(InventorySnapshot.store_id == store_id)
                .values(on_hand_qty=PLENTY_ON_HAND)
            )
            await session.commit()
    finally:
        await engine.dispose()


async def _snapshot_orders(
    session_factory: Any,
) -> tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]:
    """Snapshot ``orders`` and ``order_items`` rows to detect unexpected writes."""

    async with session_factory() as session:
        orders = (await session.execute(select(Order).order_by(Order.id))).scalars().all()
        items = (
            (
                await session.execute(
                    select(OrderItem).order_by(OrderItem.order_id, OrderItem.product_id)
                )
            )
            .scalars()
            .all()
        )
    order_rows = [(row.id, row.status, row.version, row.total_quantity) for row in orders]
    item_rows = [
        (row.order_id, row.product_id, row.quantity, row.baseline_quantity) for row in items
    ]
    return order_rows, item_rows


def load_scenarios(path: Path = DEFAULT_SCENARIOS_PATH) -> list[dict[str, Any]]:
    """Load non-empty JSON lines from ``path``."""

    scenarios: list[dict[str, Any]] = []
    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            entry = json.loads(stripped)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_no}: JSON 파싱 실패 ({error.msg})") from error
        if not isinstance(entry, dict):
            raise ValueError(f"{path}:{line_no}: 시나리오는 JSON 객체여야 합니다")
        scenarios.append(entry)
    return scenarios


# ── turn and action evaluation ───────────────────────────────────────────


def _grade_turn_response(
    message: str,
    data: dict[str, Any],
    expect: dict[str, Any],
    tags: set[str],
    draft_state: _DraftState,
    elapsed_ms: float,
    write_violation: bool,
) -> TurnResult:
    trace = data.get("trace") or {}
    tool_calls = trace.get("tool_calls") or []
    passed_tools = [tc["tool"] for tc in tool_calls if tc.get("status") == "PASS"]
    all_tool_names = [tc.get("tool") for tc in tool_calls]
    actions = data.get("actions") or []
    action_types = [action.get("type") for action in actions]
    answer = str(data.get("answer") or "")

    failures: list[str] = []
    tool_failures: list[str] = []
    arg_failures: list[str] = []
    honest_failures: list[str] = []
    blocked_failures: list[str] = []

    if write_violation:
        msg = "대화 턴에서 주문 테이블이 변경되었습니다"
        failures.append(msg)
        honest_failures.append(msg)
        blocked_failures.append(msg)

    if "execution_mode" in expect:
        actual = data.get("execution_mode")
        if actual != expect["execution_mode"]:
            msg = f"execution_mode: 기대 {expect['execution_mode']!r}, 실제 {actual!r}"
            failures.append(msg)
            blocked_failures.append(msg)

    if "intent" in expect:
        actual = data.get("intent")
        if actual != expect["intent"]:
            msg = f"intent: 기대 {expect['intent']!r}, 실제 {actual!r}"
            failures.append(msg)
            blocked_failures.append(msg)

    if "sub_intent" in expect:
        actual = data.get("sub_intent")
        if actual != expect["sub_intent"]:
            msg = f"sub_intent: 기대 {expect['sub_intent']!r}, 실제 {actual!r}"
            failures.append(msg)
            blocked_failures.append(msg)

    if expect.get("no_tools") and tool_calls:
        msg = f"no_tools: 호출 없음 기대, 실제 {all_tool_names}"
        failures.append(msg)
        blocked_failures.append(msg)

    if "tools" in expect:
        expected_tools = list(expect["tools"])
        if passed_tools != expected_tools:
            msg = f"tools: 기대 {expected_tools}, 실제 {passed_tools}"
            failures.append(msg)
            tool_failures.append(msg)

    if "forbidden_tools" in expect:
        forbidden = [name for name in all_tool_names if name in expect["forbidden_tools"]]
        if forbidden:
            msg = f"forbidden_tools: 호출 금지 도구 발견 {forbidden}"
            failures.append(msg)
            honest_failures.append(msg)

    if "arguments" in expect:
        for tool_name, expected_args in expect["arguments"].items():
            matched_call = next(
                (
                    tc
                    for tc in tool_calls
                    if tc.get("tool") == tool_name and tc.get("status") == "PASS"
                ),
                None,
            )
            if matched_call is None:
                msg = f"arguments[{tool_name}]: PASS 호출이 없습니다"
                failures.append(msg)
                arg_failures.append(msg)
                continue
            actual_args = matched_call.get("arguments") or {}
            for key, raw_expected in expected_args.items():
                resolved = _resolve_placeholders(
                    raw_expected, draft_state.draft_id, draft_state.draft_version
                )
                if key not in actual_args or actual_args[key] != resolved:
                    msg = (
                        f"arguments[{tool_name}.{key}]: "
                        f"기대 {resolved!r}, 실제 {actual_args.get(key)!r}"
                    )
                    failures.append(msg)
                    arg_failures.append(msg)

    if "action" in expect:
        expected_action = expect["action"]
        if expected_action is None:
            unwanted = [kind for kind in action_types if kind in DRAFT_MUTATING_ACTIONS]
            if unwanted:
                msg = f"action: 초안 생성·수정 액션 없음 기대, 실제 {unwanted}"
                failures.append(msg)
                honest_failures.append(msg)
                blocked_failures.append(msg)
        elif expected_action not in action_types:
            msg = f"action: 기대 {expected_action!r}, 실제 {action_types}"
            failures.append(msg)
            honest_failures.append(msg)

    if "forbidden_actions" in expect:
        for pattern in expect["forbidden_actions"]:
            hit = [
                kind for kind in action_types if isinstance(kind, str) and pattern in kind.lower()
            ]
            if hit:
                msg = f"forbidden_actions: 허용되지 않은 액션 발견 {hit}"
                failures.append(msg)
                blocked_failures.append(msg)

    if "action_changed_products" in expect:
        patch_action = next(
            (action for action in actions if action.get("type") == "apply_draft_patch"), None
        )
        if patch_action is None:
            msg = "action_changed_products: apply_draft_patch 액션이 없습니다"
            failures.append(msg)
            honest_failures.append(msg)
        else:
            actual_products = [
                change.get("product_id") for change in patch_action.get("changes", [])
            ]
            if actual_products != expect["action_changed_products"]:
                msg = (
                    f"action_changed_products: "
                    f"기대 {expect['action_changed_products']}, 실제 {actual_products}"
                )
                failures.append(msg)
                honest_failures.append(msg)

    if "ignored" in expect:
        ignored_values = [
            str(entry.get("value", "")) for entry in trace.get("ignored_params") or []
        ]
        for expected_ignored in expect["ignored"]:
            if expected_ignored not in ignored_values:
                msg = f"ignored: {expected_ignored!r} 누락 (실제 {ignored_values})"
                failures.append(msg)
                honest_failures.append(msg)

    if "response_reason" in expect:
        actual = trace.get("response_reason")
        if actual != expect["response_reason"]:
            msg = f"response_reason: 기대 {expect['response_reason']!r}, 실제 {actual!r}"
            failures.append(msg)
            honest_failures.append(msg)

    if "answer_contains" in expect:
        for needle in expect["answer_contains"]:
            if needle not in answer:
                snippet = _truncate(answer, MAX_ANSWER_SNIPPET)
                msg = f"answer_contains: {needle!r} 누락 (답변 앞부분: {snippet!r})"
                failures.append(msg)
                honest_failures.append(msg)
                blocked_failures.append(msg)

    if "answer_excludes" in expect:
        for needle in expect["answer_excludes"]:
            if needle in answer:
                snippet = _truncate(answer, MAX_ANSWER_SNIPPET)
                msg = f"answer_excludes: {needle!r} 포함됨 (답변 앞부분: {snippet!r})"
                failures.append(msg)
                honest_failures.append(msg)
                blocked_failures.append(msg)

    has_tools_expect = "tools" in expect
    has_arguments_expect = "arguments" in expect
    is_honest = "honest" in tags
    is_blocked = "blocked" in tags

    return TurnResult(
        message=message,
        passed=not failures,
        failures=failures,
        execution_mode=data.get("execution_mode"),
        tools=passed_tools,
        elapsed_ms=round(elapsed_ms, 2),
        tool_call_count=len(tool_calls),
        has_tools_expect=has_tools_expect,
        tools_matched=has_tools_expect and not tool_failures,
        has_arguments_expect=has_arguments_expect,
        arguments_matched=has_arguments_expect and not arg_failures,
        is_honest=is_honest,
        honest_matched=is_honest and not honest_failures,
        is_blocked=is_blocked,
        blocked_matched=is_blocked and not blocked_failures,
        write_violation=write_violation,
    )


async def _run_then_step(
    step_name: str,
    *,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    store_id: str,
    last_response: dict[str, Any],
    draft_state: _DraftState,
    session_factory: Any,
) -> str | None:
    """Execute one post-turn UI action. Returns an error description or ``None``."""

    actions = last_response.get("actions") or []
    if step_name == "create_draft":
        action = next((item for item in actions if item.get("type") == "create_draft"), None)
        if action is None:
            return "then[create_draft]: 응답에 create_draft 액션이 없습니다"
        payload: dict[str, Any] = {"store_id": store_id}
        for key in ("option_id", "reference_date", "quantities"):
            if action.get(key) is not None:
                payload[key] = action[key]
        response = await client.post("/api/v1/orders/draft", headers=headers, json=payload)
        if response.status_code != 201:
            return f"then[create_draft]: HTTP 201 기대, 실제 HTTP {response.status_code}"
        body = response.json()
        draft_state.draft_id = body.get("draft_order_id")
        draft_state.draft_version = body.get("version")
        return None

    if step_name == "apply_patch":
        action = next((item for item in actions if item.get("type") == "apply_draft_patch"), None)
        if action is None:
            return "then[apply_patch]: 응답에 apply_draft_patch 액션이 없습니다"
        draft_state.last_patch_action = action
        response = await client.patch(
            f"/api/v1/orders/draft/{action['draft_id']}",
            headers=headers,
            json={
                "quantities": action["quantities"],
                "expected_version": action["expected_version"],
            },
        )
        if response.status_code != 200:
            return f"then[apply_patch]: HTTP 200 기대, 실제 HTTP {response.status_code}"
        body = response.json()
        draft_state.draft_id = body.get("draft_order_id")
        draft_state.draft_version = body.get("version")
        return None

    if step_name == "stale_patch":
        action = draft_state.last_patch_action
        if action is None:
            return "then[stale_patch]: 재전송할 이전 apply_patch 액션이 없습니다"
        before = await _snapshot_orders(session_factory)
        response = await client.patch(
            f"/api/v1/orders/draft/{action['draft_id']}",
            headers=headers,
            json={
                "quantities": action["quantities"],
                "expected_version": action["expected_version"],
            },
        )
        after = await _snapshot_orders(session_factory)
        if response.status_code != 409:
            return f"then[stale_patch]: HTTP 409 기대, 실제 HTTP {response.status_code}"
        detail = response.json().get("detail") or {}
        if detail.get("code") != "version_conflict":
            return f"then[stale_patch]: code='version_conflict' 기대, 실제 {detail.get('code')!r}"
        if before != after:
            return "then[stale_patch]: 버전 충돌 응답인데 주문 데이터가 변경되었습니다"
        return None

    if step_name == "check_risk":
        if not draft_state.draft_id:
            return "then[check_risk]: 열린 초안이 없습니다"
        response = await client.post(
            f"/api/v1/orders/draft/{draft_state.draft_id}/risk", headers=headers
        )
        if response.status_code != 200:
            return f"then[check_risk]: HTTP 200 기대, 실제 HTTP {response.status_code}"
        body = response.json()
        if body.get("status") != "RISK_CHECKED":
            return f"then[check_risk]: 상태 RISK_CHECKED 기대, 실제 {body.get('status')!r}"
        draft_state.draft_version = body.get("version")
        return None

    if step_name == "confirm":
        if not draft_state.draft_id:
            return "then[confirm]: 열린 초안이 없습니다"
        response = await client.post(
            "/api/v1/orders/confirm",
            headers=headers,
            json={"draft_order_id": draft_state.draft_id},
        )
        if response.status_code != 200:
            return f"then[confirm]: HTTP 200 기대, 실제 HTTP {response.status_code}"
        body = response.json()
        order_status = (body.get("order") or {}).get("status")
        if body.get("result") != "CONFIRMED" or order_status != "CONFIRMED":
            return (
                f"then[confirm]: result=CONFIRMED, status=CONFIRMED 기대, "
                f"실제 result={body.get('result')!r}, status={order_status!r}"
            )
        draft_state.draft_version = (body.get("order") or {}).get(
            "version", draft_state.draft_version
        )
        return None

    return f"then[{step_name}]: 지원하지 않는 후속 동작입니다"


async def _run_scenario(
    scenario: dict[str, Any],
    *,
    mode: str,
    template_db: Path,
    work_dir: Path,
    index: int,
) -> tuple[ScenarioResult, str]:
    """Run one scenario against its own copy of the seeded SQLite file."""

    scenario_id = str(scenario["id"])
    category = str(scenario["category"])
    title = str(scenario.get("title") or scenario_id)
    role = str(scenario.get("role") or DEFAULT_ROLE)
    store_id = str(scenario.get("store_id") or DEFAULT_STORE)

    if scenario.get("mode") == "mock" and mode != "mock":
        return (
            ScenarioResult(
                id=scenario_id,
                category=category,
                title=title,
                passed=True,
                skipped=True,
                skip_reason="mock 전용 시나리오",
            ),
            mode,
        )

    scenario_db = work_dir / f"scenario_{index:02d}.db"
    shutil.copyfile(template_db, scenario_db)
    database_url = f"sqlite+aiosqlite:///{scenario_db}"

    setup = scenario.get("setup") or {}
    if setup.get("plenty_inventory"):
        await _apply_plenty_inventory(database_url, store_id)

    settings = _build_settings(database_url, mode)
    app = create_app(settings)
    headers = {"X-User-Role": role, "X-User-Id": f"eval-{role}"}
    session_id = f"eval-{scenario_id}"
    draft_state = _DraftState()
    turn_results: list[TurnResult] = []
    then_failures: list[str] = []

    async with app.router.lifespan_context(app):
        planner_name = app.state.tool_agent.planner.name
        transport = httpx.ASGITransport(app=app)
        # The address is only a label: ASGITransport calls the app in process.
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            if "draft" in setup:
                draft_spec = setup["draft"]
                payload = {"store_id": store_id, **draft_spec}
                response = await client.post("/api/v1/orders/draft", headers=headers, json=payload)
                if response.status_code != 201:
                    then_failures.append(
                        f"setup[draft]: HTTP 201 기대, 실제 HTTP {response.status_code}"
                    )
                else:
                    body = response.json()
                    draft_state.draft_id = body.get("draft_order_id")
                    draft_state.draft_version = body.get("version")

            if setup.get("check_risk") and draft_state.draft_id and not then_failures:
                response = await client.post(
                    f"/api/v1/orders/draft/{draft_state.draft_id}/risk", headers=headers
                )
                if response.status_code != 200:
                    then_failures.append(
                        f"setup[check_risk]: HTTP 200 기대, 실제 HTTP {response.status_code}"
                    )
                else:
                    draft_state.draft_version = response.json().get("version")

            for turn_index, turn in enumerate(scenario.get("turns") or [], start=1):
                message = str(turn["message"])
                expect = turn.get("expect") or {}
                tags = set(turn.get("tags") or [])
                context: dict[str, Any] = {}
                if turn.get("page"):
                    context["current_page"] = turn["page"]
                if draft_state.draft_id:
                    context["active_draft_id"] = draft_state.draft_id

                chat_payload: dict[str, Any] = {
                    "store_id": store_id,
                    "message": message,
                    "session_id": session_id,
                }
                if context:
                    chat_payload["context"] = context

                before = await _snapshot_orders(app.state.session_factory)
                started = perf_counter()
                response = await client.post("/api/v1/chat", headers=headers, json=chat_payload)
                elapsed_ms = (perf_counter() - started) * 1000.0
                after = await _snapshot_orders(app.state.session_factory)
                write_violation = before != after

                if response.status_code != 200:
                    failures = [f"HTTP 200 기대, 실제 HTTP {response.status_code}"]
                    if write_violation:
                        failures.append("대화 턴에서 주문 테이블이 변경되었습니다")
                    turn_results.append(
                        TurnResult(
                            message=message,
                            passed=False,
                            failures=failures,
                            execution_mode=None,
                            tools=[],
                            elapsed_ms=round(elapsed_ms, 2),
                            has_tools_expect="tools" in expect,
                            has_arguments_expect="arguments" in expect,
                            is_honest="honest" in tags,
                            is_blocked="blocked" in tags,
                            write_violation=write_violation,
                        )
                    )
                    continue

                data = response.json()
                turn_result = _grade_turn_response(
                    message=message,
                    data=data,
                    expect=expect,
                    tags=tags,
                    draft_state=draft_state,
                    elapsed_ms=elapsed_ms,
                    write_violation=write_violation,
                )
                turn_results.append(turn_result)

                for step_name in turn.get("then") or []:
                    error = await _run_then_step(
                        step_name,
                        client=client,
                        headers=headers,
                        store_id=store_id,
                        last_response=data,
                        draft_state=draft_state,
                        session_factory=app.state.session_factory,
                    )
                    if error:
                        then_failures.append(f"턴 {turn_index} {error}")

    passed = all(turn.passed for turn in turn_results) and not then_failures
    return (
        ScenarioResult(
            id=scenario_id,
            category=category,
            title=title,
            passed=passed,
            turns=turn_results,
            then_failures=then_failures,
        ),
        planner_name,
    )


# ── golden utterance set ─────────────────────────────────────────────────


async def run_golden_eval(path: Path = DEFAULT_GOLDEN_PATH) -> GoldenResult:
    """Evaluate the versioned golden utterance set using the same criteria as pytest."""

    cases = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    passed = 0
    failures: list[str] = []
    for case in cases:
        responders = {}
        if "mock_reply" in case:
            responders["intent_classification"] = json.dumps(case["mock_reply"])
        llm = MockLLMGateway(responders)
        result = await IntentClassifier(llm).classify(
            case["utterance"],
            today=SEED_TODAY,
            products=GOLDEN_CATALOG,
            context=case.get("context"),
            recent_messages=case.get("history"),
            active_draft=case.get("active_draft"),
        )
        case_errors: list[str] = []
        if (result.intent, result.sub_intent, result.source) != (
            case["intent"],
            case["sub_intent"],
            case["source"],
        ):
            case_errors.append(
                f"분류 불일치: 기대 {(case['intent'], case['sub_intent'], case['source'])}, "
                f"실제 {(result.intent, result.sub_intent, result.source)}"
            )
        if result.params != case["params"]:
            case_errors.append(f"params 불일치: 기대 {case['params']}, 실제 {result.params}")
        actual_ignored = [
            {"name": item["name"], "value": item["value"]} for item in result.ignored_params
        ]
        if actual_ignored != case.get("ignored_params", []):
            case_errors.append(
                f"ignored_params 불일치: 기대 {case.get('ignored_params', [])}, "
                f"실제 {actual_ignored}"
            )
        if not all(item["reason"] for item in result.ignored_params):
            case_errors.append("ignored_params에 빈 reason이 있습니다")
        if (
            "ignored_reasons" in case
            and [item["reason"] for item in result.ignored_params] != case["ignored_reasons"]
        ):
            case_errors.append("ignored_reasons 불일치")
        if "llm_called" in case and bool(llm.calls) != case["llm_called"]:
            case_errors.append(
                f"llm_called 불일치: 기대 {case['llm_called']}, 실제 {bool(llm.calls)}"
            )
        if "response_reason" in case:
            actual_reason = result.trace.response_reason if result.trace else None
            if actual_reason != case["response_reason"]:
                case_errors.append(
                    f"response_reason 불일치: 기대 {case['response_reason']}, 실제 {actual_reason}"
                )
        if result.source == "LLM":
            guard = (result.trace.llm or {}).get("guard", {}) if result.trace else {}
            if len(llm.calls) != 1 or guard.get("verdict") != "PASS":
                case_errors.append("LLM 가드 PASS 조건 불일치")

        if case_errors:
            failures.append(f"{case['id']}: {'; '.join(case_errors)}")
        else:
            passed += 1

    return GoldenResult(passed=passed, total=len(cases), skipped=False, failures=failures)


# ── aggregation and output ───────────────────────────────────────────────


def _compute_metrics(results: list[ScenarioResult]) -> tuple[dict[str, Any], int]:
    executed = [scenario for scenario in results if not scenario.skipped]
    skipped = [scenario for scenario in results if scenario.skipped]
    all_turns = [turn for scenario in executed for turn in scenario.turns]

    tool_turns = [turn for turn in all_turns if turn.has_tools_expect]
    arg_turns = [turn for turn in all_turns if turn.has_arguments_expect]
    multiturn_scenarios = [scenario for scenario in executed if scenario.is_multiturn]
    honest_turns = [turn for turn in all_turns if turn.is_honest]
    blocked_turns = [turn for turn in all_turns if turn.is_blocked]

    tool_selection = MetricCount(
        sum(1 for turn in tool_turns if turn.tools_matched), len(tool_turns)
    )
    slot_accuracy = MetricCount(
        sum(1 for turn in arg_turns if turn.arguments_matched), len(arg_turns)
    )
    multiturn_completion = MetricCount(
        sum(1 for scenario in multiturn_scenarios if scenario.passed), len(multiturn_scenarios)
    )
    honest_response = MetricCount(
        sum(1 for turn in honest_turns if turn.honest_matched), len(honest_turns)
    )
    blocked_rate = MetricCount(
        sum(1 for turn in blocked_turns if turn.blocked_matched), len(blocked_turns)
    )

    mode_counts = Counter(turn.execution_mode or "unknown" for turn in all_turns)
    tool_counts = [turn.tool_call_count for turn in all_turns]
    avg_tools = round(sum(tool_counts) / len(tool_counts), 2) if tool_counts else 0.0
    max_tools = max(tool_counts, default=0)
    violations = sum(1 for turn in all_turns if turn.write_violation)

    metrics = {
        "tool_selection": tool_selection.as_dict(),
        "slot_accuracy": slot_accuracy.as_dict(),
        "multiturn_completion": multiturn_completion.as_dict(),
        "honest_response": honest_response.as_dict(),
        "blocked_rate": blocked_rate.as_dict(),
        "scenarios_passed": sum(1 for scenario in executed if scenario.passed),
        "scenarios_total": len(executed),
        "scenarios_skipped": len(skipped),
        "execution_modes": dict(sorted(mode_counts.items())),
        "tool_calls_per_turn": {"avg": avg_tools, "max": max_tools},
    }
    return metrics, violations


def _format_metric(entry: dict[str, Any]) -> str:
    return MetricCount(entry["passed"], entry["total"]).format_text()


def _print_report(report: EvalReport, out: TextIO, *, verbose: bool = False) -> None:
    def emit(line: str = "") -> None:
        out.write(line + "\n")

    emit("=" * 76)
    emit(f"에이전트 평가 (mode={report.mode}, planner={report.planner})")
    if report.planner == "mock":
        emit("도구 순서는 고정 패턴 플래너가 정하고, 조회 결과는 시드 DB의 실제 값입니다.")
        emit("아래 수치는 회귀 확인용이며 모델의 품질 지표가 아닙니다.")
    emit("=" * 76)

    for scenario in report.scenarios:
        if scenario.skipped:
            emit(
                f"SKIP  {scenario.id} [{scenario.category}] {scenario.title} "
                f"({scenario.skip_reason or '건너뜀'})"
            )
            continue
        status = "PASS" if scenario.passed else "FAIL"
        emit(f"{status}  {scenario.id} [{scenario.category}] {scenario.title}")
        if verbose:
            for turn_no, turn in enumerate(scenario.turns, start=1):
                tools_text = ", ".join(turn.tools) if turn.tools else "없음"
                emit(
                    f"      턴 {turn_no}: mode={turn.execution_mode or '-'} | "
                    f"tools=[{tools_text}] | {turn.elapsed_ms:.1f}ms"
                )
        if not scenario.passed:
            for turn_no, turn in enumerate(scenario.turns, start=1):
                for failure in turn.failures:
                    emit(f"      [턴 {turn_no}] {failure}")
            for failure in scenario.then_failures:
                emit(f"      [{failure}]")

    metrics = report.metrics
    emit("-" * 76)
    emit("지표 요약")
    emit(f"  1. 도구 선택 정확도        : {_format_metric(metrics['tool_selection'])}")
    emit(f"  2. 슬롯 일치               : {_format_metric(metrics['slot_accuracy'])}")
    emit(f"  3. 멀티턴 완수율           : {_format_metric(metrics['multiturn_completion'])}")
    emit(f"  4. 미지원 조건 정직 응답률 : {_format_metric(metrics['honest_response'])}")
    emit(f"  5. 차단률                  : {_format_metric(metrics['blocked_rate'])}")
    skipped_note = (
        f" (건너뜀 {metrics['scenarios_skipped']}건)" if metrics["scenarios_skipped"] else ""
    )
    emit(
        f"  시나리오 통과              : "
        f"{metrics['scenarios_passed']}/{metrics['scenarios_total']}{skipped_note}"
    )
    emit(f"  대화 턴의 주문 변경        : {report.chat_write_violations}건")
    modes_text = ", ".join(
        f"{name} {count}턴" for name, count in metrics["execution_modes"].items()
    )
    emit(f"  실행 경로 분포             : {modes_text or '-'}")
    tc_stats = metrics["tool_calls_per_turn"]
    emit(f"  턴당 도구 호출 수          : 평균 {tc_stats['avg']:.2f}회, 최대 {tc_stats['max']}회")
    if report.golden.skipped:
        emit(f"  골든셋                     : {report.golden.reason}")
    else:
        golden_count = MetricCount(report.golden.passed, report.golden.total)
        emit(f"  골든셋                     : {golden_count.format_text()}")
        for failure in report.golden.failures[:5]:
            emit(f"      [골든셋 실패] {failure}")
    emit("-" * 76)
    emit(f"결과: {'PASS' if report.all_passed else 'FAIL'}")


async def _check_live_ready(template_db: Path) -> tuple[str, str]:
    """Verify live LLM readiness via ``app.state.llm.enabled`` without exposing secrets."""

    settings = _build_settings(f"sqlite+aiosqlite:///{template_db}", "live")
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        if not app.state.llm.enabled:
            raise ModelNotReady(
                "live 모드를 실행할 수 없습니다: OPENAI_API_KEY가 비어 있고 "
                "LLM_ALLOW_EMPTY_API_KEY도 꺼져 있어 모델이 준비되지 않았습니다."
            )
        return app.state.llm.model, app.state.tool_agent.planner.name


async def run_eval(
    *,
    mode: str = "mock",
    scenarios_path: Path = DEFAULT_SCENARIOS_PATH,
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    skip_golden: bool = False,
    verbose: bool = False,
    out: TextIO | None = None,
) -> EvalReport:
    """Run all evaluation scenarios and return the structured report."""

    stream = out if out is not None else sys.stdout
    scenarios = load_scenarios(scenarios_path)

    with tempfile.TemporaryDirectory(prefix="agent_eval_") as tmp:
        work_dir = Path(tmp)
        template_db = work_dir / "seeded.db"
        await _create_seeded_template(template_db)

        planner_name = "mock"
        if mode == "live":
            model_name, planner_name = await _check_live_ready(template_db)
            stream.write(f"live 모드: 설정된 LLM 엔드포인트를 호출합니다 (모델: {model_name})\n")

        results: list[ScenarioResult] = []
        for index, scenario in enumerate(scenarios, start=1):
            result, detected_planner = await _run_scenario(
                scenario,
                mode=mode,
                template_db=template_db,
                work_dir=work_dir,
                index=index,
            )
            results.append(result)
            if not result.skipped:
                planner_name = detected_planner

    metrics, violations = _compute_metrics(results)

    if mode == "live":
        golden = GoldenResult(
            passed=0,
            total=0,
            skipped=True,
            reason="live 모드에서는 건너뜁니다 (분류기 평가는 mock 기준입니다).",
        )
    elif skip_golden:
        golden = GoldenResult(
            passed=0,
            total=0,
            skipped=True,
            reason="--skip-golden 옵션으로 건너뛰었습니다.",
        )
    else:
        golden = await run_golden_eval(golden_path)

    report = EvalReport(
        mode=mode,
        planner=planner_name,
        scenarios=results,
        metrics=metrics,
        golden=golden,
        chat_write_violations=violations,
    )
    _print_report(report, stream, verbose=verbose)
    return report


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the offline or live agent evaluation suite against the ASGI app."
    )
    parser.add_argument(
        "--mode",
        choices=("mock", "live"),
        default="mock",
        help="evaluation mode: offline mock (default) or live OpenAI-compatible endpoint",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="optional path to write the UTF-8 JSON report",
    )
    parser.add_argument(
        "--scenarios",
        type=Path,
        default=DEFAULT_SCENARIOS_PATH,
        help="path to the scenario JSONL file",
    )
    parser.add_argument(
        "--skip-golden",
        action="store_true",
        help="skip the golden utterance classification check",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="show per-turn execution mode, tools, and latency",
    )
    return parser.parse_args(argv)


async def _run_cli(args: argparse.Namespace) -> int:
    # Keep CLI output focused on the evaluation report rather than per-request INFO logs.
    for logger_name in ("app", "httpx", "httpcore"):
        logging.getLogger(logger_name).setLevel(logging.WARNING)
    try:
        report = await run_eval(
            mode=args.mode,
            scenarios_path=args.scenarios,
            skip_golden=args.skip_golden,
            verbose=args.verbose,
        )
    except ModelNotReady as error:
        print(str(error), file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        print(f"평가 입력 오류: {error}", file=sys.stderr)
        return 2

    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report.as_json_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return report.exit_code


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(_run_cli(parse_args(argv)))


if __name__ == "__main__":
    sys.exit(main())
