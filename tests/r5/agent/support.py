"""A3 测试支持：只读提交夹具；期望值由测试手写，不在此反算。"""

import asyncio
import json
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID

from commerceops.adapters.commerce.mock import Fixture, MockCommerce
from commerceops.application.commerce.readonly_inquiry_contracts import ReadResult
from commerceops.application.commerce.readonly_inquiry_tools import MockReadFacade
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.agent.contracts import (
    AgentCall,
    AgentChoicePort,
    AgentContext,
    AgentIdentityPort,
    AgentOutcome,
    AgentResult,
    ProfitArgs,
    ProfitCall,
    ProfitResult,
)
from commerceops.application.r5.agent.loop import CONTRACT_LIMITS, TurnLimits, run_turn
from commerceops.application.r5.agent.registry import ToolBinding, ToolRegistry, ToolSpec
from commerceops.application.r5.ledger import preview_settlement
from commerceops.application.r5.tools import (
    ProfitDataset,
    ProfitTool,
    SyntheticProfitSource,
    default_registry,
    filter_allocation,
)

from tests.r5.backend import support as r5

ROOT = Path(__file__).resolve().parents[3]
COMMERCE = ROOT / "tests/fixtures/r5/agent/commerce-v1"
GOLDEN_MANIFEST = ROOT / "tests/fixtures/r5/manifest.json"
RUN_ID = UUID("00000000-0000-0000-0000-00000000a3a3")
PERIOD_FROM = date(2026, 10, 1)
PERIOD_TO = date(2026, 10, 31)
TIMEZONE = "Asia/Taipei"
COMMERCE_SKUS = ("sku/shop-a/100/p", "sku/shop-a/101/p")


def golden_binding() -> str:
    manifest = json.loads(GOLDEN_MANIFEST.read_text())
    return str(manifest["bundle_sha256"])


def settlement_lines(shop: str) -> tuple[dto.SettlementLine, ...]:
    return preview_settlement(
        r5.settlement(f"{shop}-2026-10.csv"),
        shop_key=shop,
        file_format="csv",
        mapping=r5.MAPPING,
        index=r5.index(),
    ).lines


def allocations_for(shop: str) -> tuple[dto.FreightAllocation, ...]:
    selected = frozenset(record.sku_key for record in settlement_lines(shop)) | frozenset(
        record.sku_key for record in r5.cost_records() if record.sku_key.startswith(f"{shop}/")
    )
    result = []
    for allocation in r5.allocations():
        filtered = filter_allocation(allocation, selected)
        if filtered is not None:
            result.append(filtered)
    return tuple(result)


def profit_source(shop: str) -> SyntheticProfitSource:
    labels = {
        f"{record.shop_key}/{record.sku.casefold()}": record.sku
        for record in r5.listing_records()
        if record.shop_key == shop
    }
    dataset = ProfitDataset(
        shop_key=shop,
        shop_id=shop,
        currency="TWD" if shop == "shop-a" else "CNY",
        timezone=TIMEZONE,
        binding=golden_binding(),
        observed_at=datetime(2026, 11, 1, tzinfo=UTC),
        lines=settlement_lines(shop),
        costs=r5.cost_records(),
        allocations=allocations_for(shop),
        labels=labels,
    )
    return SyntheticProfitSource(dataset)


def commerce_fixture() -> Fixture:
    return Fixture.load(COMMERCE)


def facade() -> MockReadFacade:
    return MockReadFacade(MockCommerce(commerce_fixture()))


# 窗口 6 实测：模型用 M3 夹具 SKU 查询利润，而 R5 compute 只接受 `shop_key/` 前缀键。
# live 演示在端口层做 SKU 别名（canonical= R5 键），结果再映射回请求键；
# 产品 contracts/tools 零改动，默认（非 live）路径完全不变。
LIVE_SKU_MAP = {
    "sku/shop-a/100/p": "shop-a/sku-a1",
    "sku/shop-a/101/p": "shop-a/sku-a2",
}


class _AliasProfitPort:
    def __init__(self, source: SyntheticProfitSource) -> None:
        self._tool = ProfitTool(source)

    async def read(
        self,
        context: AgentContext,
        call: AgentCall,
        *,
        deadline: float,
        rows_remaining: int,
    ) -> ReadResult | ProfitResult:
        if not isinstance(call, ProfitCall):
            raise ValueError("UNSUPPORTED_TOOL")
        canonical = tuple(LIVE_SKU_MAP.get(sku, sku) for sku in call.args.skus)
        forwarded = call.model_copy(
            update={"args": call.args.model_copy(update={"skus": canonical})}
        )
        result = await self._tool.read(
            context, forwarded, deadline=deadline, rows_remaining=rows_remaining
        )
        if not isinstance(result, ProfitResult) or not result.complete:
            return result
        requested = tuple(sorted(set(call.args.skus)))
        labels = {
            sku: result.sku_labels[LIVE_SKU_MAP.get(sku, sku)]
            for sku in requested
            if LIVE_SKU_MAP.get(sku, sku) in result.sku_labels
        }
        return result.model_copy(update={"sku_keys": requested, "sku_labels": labels})


def live_profit_source() -> SyntheticProfitSource:
    return shop_a_complete_source()


def default_tools(profit_shop: str = "shop-a", *, complete: bool = False) -> ToolRegistry:
    base = default_registry(
        facade(), live_profit_source() if complete else profit_source(profit_shop)
    )
    if not complete or profit_shop != "shop-a":
        return base
    registry = ToolRegistry()
    for name in base.names():
        binding = base.get(name)
        assert binding is not None
        port = _AliasProfitPort(live_profit_source()) if name == "r5.read_profit" else binding.port
        registry.register(ToolBinding(spec=binding.spec, port=port))
    return registry


def live_tools() -> ToolRegistry:
    """live 演示专用注册表：complete 利润源 + M3↔R5 SKU 别名端口。"""

    return default_tools(complete=True)


def profit_registry(source: SyntheticProfitSource, cap: int = 2) -> ToolRegistry:
    """仅注册利润工具，用于单域、跨店与预算边界测试。"""

    registry = ToolRegistry()
    registry.register(
        ToolBinding(
            spec=ToolSpec(
                name="r5.read_profit",
                domain="profit",
                effect="read",
                description="按店铺与期间计算贡献利润",
                input_model=ProfitArgs,
                output_name="ProfitResult",
                provenance=("imported_synthetic", "derived"),
                permission="r5.profit.read",
                max_calls_per_turn=cap,
                max_rows_per_call=10_000,
            ),
            port=ProfitTool(source),
        )
    )
    return registry


def single_tool(profit_shop: str, cap: int) -> ToolRegistry:
    return profit_registry(profit_source(profit_shop), cap)


def shop_a_complete_source() -> SyntheticProfitSource:
    """shop-a 补齐缺失成本后 COMPLETE，并保留 600 全店头程（期望值在测试手写）。"""

    base = profit_source("shop-a").dataset
    extra = dto.CostRecord(
        sku_key="shop-a/sku-a3",
        unit_cost="100",
        currency="TWD",
        basis="imported_synthetic",
        source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest="b" * 64, row=2),
    )
    return SyntheticProfitSource(
        ProfitDataset(
            shop_key=base.shop_key,
            shop_id=base.shop_id,
            currency=base.currency,
            timezone=base.timezone,
            binding=base.binding,
            observed_at=base.observed_at,
            lines=base.lines,
            costs=base.costs + (extra,),
            allocations=base.allocations,
            labels=base.labels,
        )
    )


class AllowIdentity:
    """按 tool_call_id/权限域拒绝的授权桩；None 表示登录级复核。"""

    DEFAULT_PERMISSIONS = frozenset({"commerce.read", "r5.profit.read"})

    def __init__(
        self,
        deny: frozenset[str] = frozenset(),
        permissions: frozenset[str] | None = None,
    ) -> None:
        self.deny = deny
        self.permissions = self.DEFAULT_PERMISSIONS if permissions is None else permissions
        self.calls: list[str | None] = []

    async def authorize(self, context: AgentContext, call: AgentCall | None) -> bool:
        self.calls.append(None if call is None else call.tool_call_id)
        return call is None or call.tool_call_id not in self.deny

    async def permits(self, context: AgentContext, permission: str) -> bool:
        return permission in self.permissions


def context(
    *,
    shop_key: str = "shop-a",
    question: str = "分析 2026-10 期间的利润与库存状况",
    initial_skus: tuple[str, ...] = COMMERCE_SKUS,
) -> AgentContext:
    return AgentContext(
        request_id="req-a3-0001",
        principal_id="principal-a3",
        organization_id="org-a3",
        shop_id=shop_key,
        identity_id="identity-a3",
        auth_version=1,
        source_binding=commerce_fixture().source.provenance.raw_hash,
        profit_binding=golden_binding(),
        question=question,
        shop_key=shop_key,
        period_from=PERIOD_FROM,
        period_to=PERIOD_TO,
        timezone=TIMEZONE,
        initial_skus=initial_skus,
    )


def run(
    chooser: AgentChoicePort,
    *,
    registry: ToolRegistry | None = None,
    identity: AgentIdentityPort | None = None,
    agent_context: AgentContext | None = None,
    limits: TurnLimits = CONTRACT_LIMITS,
) -> AgentOutcome:
    return asyncio.run(
        run_turn(
            agent_context or context(),
            chooser,
            identity or AllowIdentity(),
            registry or default_tools(),
            run_id=RUN_ID,
            limits=limits,
        )
    )


def result(outcome: AgentOutcome) -> AgentResult:
    return AgentResult.from_agent_outcome(outcome)
