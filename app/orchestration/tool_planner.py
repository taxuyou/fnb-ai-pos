"""The deterministic planner behind ``LLM_MODE=mock``.

It reads the message with fixed patterns and plans tool calls for the request
shapes it knows; everything else it declines, and the older path answers. It
calls no model. The tools it plans are the real ones: they run through the
same registry, guard and limits as a plan made by a live model, and every
figure in the answer comes from what they return.

What it cannot do is read a request it has no pattern for. That is the
difference from live mode, where the model picks the tools and their
arguments itself.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Generator, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from app.agents.tools import ToolSpec
from app.orchestration import tool_gate
from app.orchestration.intent import product_mentions, relative_period_in
from app.orchestration.tool_types import PlannedCall, PlanStep, ToolCallRecord, TurnState

# A plan yields one step at a time and is sent the records of the step it yielded.
Plan = Generator[PlanStep, list[ToolCallRecord], None]

_EXCLUDE = re.compile(r"빼고|빼\s*(?:줘|주세요|주고)|제외(?:\s*(?:하고|해\s*(?:줘|주세요|주고)?))?")
_DELTA = re.compile(
    r"(\d+)\s*개\s*(?:만|씩|를|을)?\s*"
    r"(줄여|줄이|빼|늘려|늘리|더(?:\s*(?:넣어|추가|늘려|주문))?|추가)\S*"
)
_SET = re.compile(r"(\d+)\s*개로(?:\s*(?:맞춰|바꿔|변경|수정|조정|해)\S*)?")
_CLAMP = re.compile(r"(?:안전|적정|권장)\s*범위(?:으로|로|에)?(?:\s*(?:맞춰|조정|바꿔|수정)\S*)?")
_ADD = re.compile(r"넣고|넣어\s*\S*|추가(?:하고|해\s*\S*)")
# Words around a product noun that are not part of it.
_FILLER = re.compile(
    r"(?:발주|주문)?\s*초안\S*|그리고|그럼|그러면|그런데|그다음|다음에|이어서|대신|우선|먼저|일단"
    r"|품절|폐기|소진|전부|모두|나머지\S*|각각|줘|주고|주세요"
)
_STOCK_RISK = re.compile(r"품절|소진|재고\s*(?:가\s*)?(?:부족|없|모자)|떨어[질지]")
_TOP_SELLER = re.compile(r"많이\s*팔|잘\s*(?:팔[리린려]|나가)|인기|베스트|판매\s*상위")
_PURCHASE = re.compile(r"발주|주문")
_LIMIT = re.compile(r"(\d+)\s*(?:개|위|가지)")
_HQ_METRICS = (
    ("order_count", re.compile(r"주문\s*건\s*수|주문\s*수|건\s*수|객수")),
    ("open_alerts", re.compile(r"알림|경고")),
    ("sales_change_pct", re.compile(r"증감|성장|전주\s*대비|지난\s*주\s*대비|늘어난|줄어든")),
)
_LOWEST = re.compile(r"낮은|적은|하위|부진|꼴찌|최하위|안\s*좋")


@dataclass
class EditOperation:
    """One edit the message asks for, before product names are looked up."""

    op: str  # exclude | delta | set | clamp_safe
    names: list[str] = field(default_factory=list)
    quantity: int | None = None
    # clamp_safe only: limit it to items at this risk (SHORTAGE or WASTE).
    risk_type: str | None = None


def parse_edit_operations(
    message: str, products: list[dict[str, Any]]
) -> tuple[list[EditOperation], list[dict[str, Any]]]:
    """Read the draft edits in ``message`` in the order they are written.

    Each edit takes the product nouns written before it, back to the previous
    edit: "A와 B 빼고 C만 10개 줄여줘" is an exclusion of A and B and then a
    change of C. Returns the edits and a notice for each one that cannot be used.
    """

    markers: list[tuple[int, int, str, int | None]] = []
    for match in _DELTA.finditer(message):
        sign = -1 if match[2][0] in "줄빼" else 1
        markers.append((match.start(), match.end(), "delta", sign * int(match[1])))
    for match in _SET.finditer(message):
        markers.append((match.start(), match.end(), "set", int(match[1])))
    for match in _CLAMP.finditer(message):
        markers.append((match.start(), match.end(), "clamp_safe", None))
    taken = [(start, end) for start, end, _kind, _quantity in markers]
    for pattern, kind in ((_EXCLUDE, "exclude"), (_ADD, "add")):
        for match in pattern.finditer(message):
            if not any(match.start() < end and start < match.end() for start, end in taken):
                markers.append((match.start(), match.end(), kind, None))
    markers.sort()

    operations: list[EditOperation] = []
    notices: list[dict[str, Any]] = []
    cursor = 0
    for start, end, kind, quantity in markers:
        clause = message[cursor:start]
        cursor = end
        names, others = product_mentions(_FILLER.sub(" ", clause), products)
        written = message[start:end].strip()
        if kind == "add":
            notices.append(
                _notice(
                    "operation",
                    f"{clause.strip()} {written}".strip(),
                    "초안에 없는 품목을 새로 넣는 것은 지원하지 않아 적용하지 않았습니다",
                )
            )
            continue
        if kind == "clamp_safe":
            risk_type = (
                "SHORTAGE"
                if re.search(r"품절|부족", clause)
                else "WASTE"
                if "폐기" in clause
                else None
            )
            operations.append(EditOperation(kind, [*names, *others], risk_type=risk_type))
            continue
        if not names and not others:
            notices.append(
                _notice(
                    "operation",
                    written,
                    f"‘{written}’의 대상 품목을 알 수 없어 적용하지 않았습니다",
                )
            )
            continue
        operations.append(EditOperation(kind, [*names, *others], quantity))
    return operations, notices


def _notice(name: str, value: Any, reason: str) -> dict[str, Any]:
    return {"name": name, "value": value, "reason": reason}


def _output(records: list[ToolCallRecord], name: str) -> dict[str, Any] | None:
    """The output of the last passed call of ``name`` in ``records``, if any."""

    return next(
        (record.output for record in reversed(records) if record.name == name and record.passed),
        None,
    )


def _resolved(records: list[ToolCallRecord]) -> dict[str, str]:
    """What ``resolve_products`` matched: the name as written -> product id."""

    output = _output(records, "resolve_products") or {}
    return {entry["query"]: entry["product_id"] for entry in output.get("matched", [])}


def _period(message: str) -> dict[str, Any]:
    period = relative_period_in(message)
    return {"relative_period": period} if period else {}


def _limit(message: str) -> dict[str, Any]:
    match = _LIMIT.search(message)
    return {"limit": min(max(int(match[1]), 1), 10)} if match else {}


# ── plans ────────────────────────────────────────────────────────────────


def _draft_edit(state: TurnState) -> Plan:
    draft = state.active_draft
    if draft is None:
        return
    operations, notices = parse_edit_operations(state.message, state.products)
    if not operations:
        return
    names = list(dict.fromkeys(name for operation in operations for name in operation.names))
    calls = [PlannedCall("get_active_draft", {"draft_id": draft["id"]})]
    if names:
        calls.append(PlannedCall("resolve_products", {"names": names}))
    records = yield PlanStep(calls=calls, notices=notices)

    current = _output(records, "get_active_draft")
    if not current or current.get("status") != "ok" or not current.get("editable"):
        return
    product_ids = _resolved(records)
    patch: list[dict[str, Any]] = []
    notices = []
    for operation in operations:
        targets = [product_ids[name] for name in operation.names if name in product_ids]
        if operation.op == "clamp_safe":
            if operation.names:
                patch.extend({"op": "clamp_safe", "product_id": target} for target in targets)
            elif operation.risk_type:
                at_risk = [
                    item["product_id"]
                    for item in current.get("items", [])
                    if item.get("risk_type") == operation.risk_type
                ]
                label = "품절" if operation.risk_type == "SHORTAGE" else "폐기"
                if not at_risk:
                    notices.append(
                        _notice(
                            "operation",
                            "안전 범위",
                            f"지금 초안에는 {label} 위험 품목이 없어 바꿀 것이 없습니다",
                        )
                    )
                patch.extend({"op": "clamp_safe", "product_id": target} for target in at_risk)
            else:
                patch.append({"op": "clamp_safe"})
            continue
        for target in targets:
            entry: dict[str, Any] = {"op": operation.op, "product_id": target}
            if operation.quantity is not None:
                entry["quantity"] = operation.quantity
            patch.append(entry)
    if not patch:
        yield PlanStep(notices=notices)
        return
    yield PlanStep(
        calls=[
            PlannedCall(
                "propose_draft_patch",
                {
                    "draft_id": current["draft_id"],
                    "expected_version": current["version"],
                    "operations": patch[:20],
                },
            )
        ],
        notices=notices,
    )


def _draft_risk(state: TurnState) -> Plan:
    if state.active_draft is None:
        return
    yield PlanStep(calls=[PlannedCall("get_active_draft", {"draft_id": state.active_draft["id"]})])


def _stock_risk_and_top_sellers(state: TurnState) -> Plan:
    """Products about to run out that also sold well: an order proposal for the overlap."""

    message = state.message
    if not (
        _STOCK_RISK.search(message) and _TOP_SELLER.search(message) and _PURCHASE.search(message)
    ):
        return
    ranking = {"order": "top", **_period(message), **_limit(message)}
    records = yield PlanStep(
        calls=[
            PlannedCall("get_inventory_cover", {"only_risk": True}),
            PlannedCall("get_product_ranking", ranking),
        ]
    )
    cover = _output(records, "get_inventory_cover")
    ranked = _output(records, "get_product_ranking")
    if cover is None or ranked is None:
        return
    at_risk = {item["product_id"] for item in cover.get("items", [])}
    overlap = [
        item["product_id"] for item in ranked.get("items", []) if item["product_id"] in at_risk
    ]
    period = (ranked.get("period") or {}).get("label")
    reason = "품절 위험 품목 중 " + (f"{period} " if period else "") + "판매 상위에 든 품목"
    yield PlanStep(
        calls=[
            PlannedCall(
                "propose_order_draft",
                {"base_option": "last_week", "include_product_ids": overlap, "reason": reason},
            )
        ]
    )


def _order_with_exclusions(state: TurnState) -> Plan:
    """A past order minus some products, with what is known about that day."""

    params = state.pre_intent.params if state.pre_intent else {}
    reference_date = params.get("reference_date")
    operations, notices = parse_edit_operations(state.message, state.products)
    names = list(
        dict.fromkeys(
            name
            for operation in operations
            if operation.op == "exclude"
            for name in operation.names
        )
    )
    calls = [
        PlannedCall(
            "get_order_options", {"reference_date": reference_date} if reference_date else {}
        )
    ]
    if names:
        calls.insert(0, PlannedCall("resolve_products", {"names": names}))
    records = yield PlanStep(
        calls=calls, notices=[notice for notice in notices if notice["name"] != "operation"]
    )
    if _output(records, "get_order_options") is None:
        return
    base = (
        {"reference_date": reference_date}
        if reference_date
        else {"base_option": params.get("base_option") or "last_week"}
    )
    excluded = list(dict.fromkeys(_resolved(records).values()))
    yield PlanStep(
        calls=[PlannedCall("propose_order_draft", {**base, "exclude_product_ids": excluded})]
    )


def _weekend_prep(state: TurnState) -> Plan:
    """An order proposal from the most recent Saturday's sales."""

    saturday = state.today + timedelta(days=(5 - state.today.weekday()) % 7)
    records = yield PlanStep(
        calls=[PlannedCall("get_order_options", {"target_date": saturday.isoformat()})]
    )
    options = (_output(records, "get_order_options") or {}).get("options") or []
    if not options:
        return
    yield PlanStep(
        calls=[
            PlannedCall(
                "propose_order_draft",
                {
                    "reference_date": options[0]["reference_date"],
                    "target_date": saturday.isoformat(),
                    "reason": "주말 대비: 가장 최근 토요일 판매량 기준",
                },
            )
        ]
    )


def _waste(state: TurnState) -> Plan:
    yield PlanStep(calls=[PlannedCall("get_waste_summary", _period(state.message))])


def _ranking(state: TurnState) -> Plan:
    arguments: dict[str, Any] = {**_period(state.message), **_limit(state.message)}
    arguments["order"] = "bottom" if state.gate_reason == tool_gate.REVERSE_RANKING else "top"
    if category := tool_gate.category_in(state.message):
        arguments["category"] = category
    yield PlanStep(calls=[PlannedCall("get_product_ranking", arguments)])


def _hq_overview(state: TurnState) -> Plan:
    message = state.message
    metric = next(
        (name for name, pattern in _HQ_METRICS if pattern.search(message)), "sales_amount"
    )
    ranking = {"metric": metric, "order": "bottom" if _LOWEST.search(message) else "top"}
    yield PlanStep(
        calls=[PlannedCall("get_hq_summary", {}), PlannedCall("get_hq_store_ranking", ranking)]
    )


def _own_store_sales(state: TurnState) -> Plan:
    """What a store owner gets when asking for all stores: their own store's figures."""

    yield PlanStep(calls=[PlannedCall("get_sales_comparison", _period(state.message))])


_PLANS: dict[str, Callable[[TurnState], Plan]] = {
    tool_gate.DRAFT_EDIT: _draft_edit,
    tool_gate.DRAFT_RISK: _draft_risk,
    tool_gate.COMPOUND: _stock_risk_and_top_sellers,
    tool_gate.MULTI_STEP_ORDER: _order_with_exclusions,
    tool_gate.WEEKEND_PREP: _weekend_prep,
    tool_gate.WASTE: _waste,
    tool_gate.REVERSE_RANKING: _ranking,
    tool_gate.CATEGORY_RANKING: _ranking,
}


class _Session:
    def __init__(self, plan: Plan | None) -> None:
        self._plan = plan
        self._started = False

    async def next_step(self, results: list[ToolCallRecord]) -> PlanStep:
        if self._plan is None:
            return PlanStep(declined=True)
        try:
            step = self._plan.send(results) if self._started else next(self._plan)
        except StopIteration:
            # Nothing planned at all means this is not a request the patterns cover.
            return PlanStep(declined=not self._started)
        self._started = True
        return step


class MockToolPlanner:
    """Plans by pattern. See the module docstring for what that does and does not cover."""

    name = "mock"

    def start(self, state: TurnState, tools: Sequence[ToolSpec]) -> _Session:
        allowed = {spec.name for spec in tools}
        if state.gate_reason == tool_gate.HQ_OVERVIEW:
            # The head-office tools are not offered to a store owner, so none is planned.
            build = _hq_overview if "get_hq_summary" in allowed else _own_store_sales
        else:
            build = _PLANS.get(state.gate_reason or "")
        return _Session(build(state) if build else None)
