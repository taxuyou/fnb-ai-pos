"""Read/propose tools: the only things the tool agent can do.

A tool reads the store's data or assembles a proposal for the UI. None of
them writes: creating, editing, risk-checking or confirming an order, and
acknowledging or scanning alerts, are HTTP endpoints a person triggers, and
they are deliberately not registered here.

Tools are scoped by role. A tool a role may not use is absent from the list
shown to the planner and refused if it is called anyway.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents import tool_handlers as handlers
from app.agents import tool_schemas as schemas
from app.agents.tool_schemas import ToolModel

STORE_OWNER = "store_owner"
HQ_ADMIN = "hq_admin"
EVERY_ROLE = frozenset({STORE_OWNER, HQ_ADMIN})
HQ_ONLY = frozenset({HQ_ADMIN})


@dataclass(frozen=True)
class ToolContext:
    """What a handler may use: one store, one caller, one read session."""

    session: AsyncSession
    store_id: str
    role: str
    # The day being ordered for, and the latest day with sales data.
    today: date
    latest_biz_date: date | None = None


Handler = Callable[[ToolContext, Any], Awaitable[ToolModel]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_model: type[ToolModel]
    output_model: type[ToolModel]
    handler: Handler
    # read: looks data up. propose: assembles a payload the UI may act on.
    kind: str = "read"
    roles: frozenset[str] = EVERY_ROLE

    @property
    def read_only(self) -> bool:
        """Always true: a tool that writes cannot be expressed here."""

        return True

    def parameters_schema(self) -> dict[str, Any]:
        return self.input_model.model_json_schema()


class ToolError(Exception):
    """A call the registry refused. ``reason`` is recorded in the trace."""

    reason = "tool_error"

    def __init__(self, detail: str = "") -> None:
        super().__init__(detail)
        self.detail = detail


class UnknownTool(ToolError):
    reason = "unknown_tool"


class ToolNotAllowed(ToolError):
    reason = "tool_not_allowed"


class InvalidArguments(ToolError):
    reason = "invalid_arguments"


def _validation_detail(error: ValidationError) -> str:
    """Field paths and messages only: never the rejected values."""

    parts = []
    for issue in error.errors(include_url=False, include_input=False)[:5]:
        location = ".".join(str(part) for part in issue["loc"]) or "(root)"
        parts.append(f"{location}: {issue['msg']}")
    return "; ".join(parts)


class ToolRegistry:
    def __init__(self, specs: Iterable[ToolSpec]) -> None:
        self._specs: dict[str, ToolSpec] = {}
        for spec in specs:
            if spec.name in self._specs:
                raise ValueError(f"duplicate tool: {spec.name}")
            self._specs[spec.name] = spec

    def __contains__(self, name: str) -> bool:
        return name in self._specs

    def names(self) -> list[str]:
        return list(self._specs)

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def for_role(self, role: str) -> list[ToolSpec]:
        """The tools a caller with ``role`` is shown and may call."""

        return [spec for spec in self._specs.values() if role in spec.roles]

    def openai_tools(self, role: str) -> list[dict[str, Any]]:
        """The role's tools as OpenAI-compatible function definitions."""

        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters_schema(),
                },
            }
            for spec in self.for_role(role)
        ]

    def describe(self) -> list[dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "kind": spec.kind,
                "roles": sorted(spec.roles),
                "read_only": spec.read_only,
            }
            for spec in self._specs.values()
        ]

    def validate(self, name: str, arguments: Any, role: str) -> tuple[ToolSpec, ToolModel]:
        """Check the name, the role and the arguments. Raises ``ToolError``."""

        spec = self._specs.get(name)
        if spec is None:
            raise UnknownTool(name)
        if role not in spec.roles:
            raise ToolNotAllowed(name)
        if not isinstance(arguments, dict):
            raise InvalidArguments("arguments must be a JSON object")
        try:
            return spec, spec.input_model.model_validate(arguments)
        except ValidationError as error:
            raise InvalidArguments(_validation_detail(error)) from None

    async def execute(self, context: ToolContext, name: str, arguments: Any) -> ToolModel:
        """Validate, run and type-check one call."""

        spec, payload = self.validate(name, arguments, context.role)
        result = await spec.handler(context, payload)
        if not isinstance(result, spec.output_model):
            raise ToolError(f"{name} returned {type(result).__name__}")
        return result


def default_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            "resolve_products",
            "품목 이름이나 줄임말을 이 점포의 상품(product_id)으로 풉니다. "
            "하나로 정해지지 않는 이름과 없는 이름을 따로 돌려줍니다.",
            schemas.ResolveProductsInput,
            schemas.ResolveProductsOutput,
            handlers.resolve_products,
        ),
        ToolSpec(
            "get_sales_comparison",
            "기간의 매출·주문 건수·객단가를 직전 같은 길이의 기간과 비교합니다. "
            "채널 하나로 좁힐 수 있습니다.",
            schemas.SalesComparisonInput,
            schemas.SalesComparisonOutput,
            handlers.get_sales_comparison,
        ),
        ToolSpec(
            "get_channel_breakdown",
            "기간의 채널(매장·포장·배달)별 주문 건수, 매출, 비중과 증감을 조회합니다.",
            schemas.ChannelBreakdownInput,
            schemas.ChannelBreakdownOutput,
            handlers.get_channel_breakdown,
        ),
        ToolSpec(
            "get_sales_trend",
            "기간의 일별 매출 추이와 데이터가 실제로 있는 일수를 조회합니다.",
            schemas.SalesTrendInput,
            schemas.SalesTrendOutput,
            handlers.get_sales_trend,
        ),
        ToolSpec(
            "get_product_ranking",
            "기간의 상품 판매 순위를 조회합니다. 상위·하위, 분류, 개수를 고를 수 있습니다.",
            schemas.ProductRankingInput,
            schemas.ProductRankingOutput,
            handlers.get_product_ranking,
        ),
        ToolSpec(
            "get_waste_summary",
            "기간의 폐기 수량과 폐기율을 직전 기간과 비교하고 폐기가 많은 상품을 조회합니다.",
            schemas.WasteSummaryInput,
            schemas.WasteSummaryOutput,
            handlers.get_waste_summary,
        ),
        ToolSpec(
            "get_inventory_cover",
            "현재고가 몇 시간분인지와 소진 위험을 조회합니다. 위험 품목만 볼 수 있습니다.",
            schemas.InventoryCoverInput,
            schemas.InventoryCoverOutput,
            handlers.get_inventory_cover,
        ),
        ToolSpec(
            "get_order_options",
            "발주 추천안을 조회합니다. 1·2·4주 전 같은 요일 또는 지정한 날의 판매량이며 "
            "그날의 프로모션과 품절 여부가 함께 표시됩니다.",
            schemas.OrderOptionsInput,
            schemas.OrderOptionsOutput,
            handlers.get_order_options,
        ),
        ToolSpec(
            "compare_holiday_sales",
            "명절 같은 특수 기간의 판매량을 평소와 비교합니다.",
            schemas.HolidayComparisonInput,
            schemas.HolidayComparisonOutput,
            handlers.compare_holiday_sales,
        ),
        ToolSpec(
            "get_active_draft",
            "이 점포의 발주 초안 하나를 읽습니다. 버전, 상태, 품목별 기준 수량과 현재 수량, "
            "위험 판정을 돌려줍니다.",
            schemas.ActiveDraftInput,
            schemas.ActiveDraftOutput,
            handlers.get_active_draft,
        ),
        ToolSpec(
            "propose_order_draft",
            "추천안에서 품목을 고르거나 빼서 새 발주 초안 제안을 만듭니다. "
            "저장하지 않고 화면이 쓸 create_draft 제안만 돌려줍니다.",
            schemas.ProposeOrderDraftInput,
            schemas.ProposeOrderDraftOutput,
            handlers.propose_order_draft,
            kind="propose",
        ),
        ToolSpec(
            "propose_draft_patch",
            "열려 있는 초안의 수량 변경을 계산해 봅니다. 저장하지 않고 변경 전후 차이, "
            "합계 변화, 예상 위험과 화면이 쓸 apply_draft_patch 제안만 돌려줍니다.",
            schemas.ProposeDraftPatchInput,
            schemas.ProposeDraftPatchOutput,
            handlers.propose_draft_patch,
            kind="propose",
        ),
        ToolSpec(
            "get_hq_summary",
            "전체 점포의 매출, 주문, 발주 진행, 알림 합계를 조회합니다. 본사 권한 전용입니다.",
            schemas.HqSummaryInput,
            schemas.HqSummaryOutput,
            handlers.get_hq_summary,
            roles=HQ_ONLY,
        ),
        ToolSpec(
            "get_hq_store_ranking",
            "점포별 매출·주문·전주 대비 증감·알림을 순위로 조회합니다. 본사 권한 전용입니다.",
            schemas.HqStoreRankingInput,
            schemas.HqStoreRankingOutput,
            handlers.get_hq_store_ranking,
            roles=HQ_ONLY,
        ),
    ]


def build_registry() -> ToolRegistry:
    return ToolRegistry(default_tool_specs())
