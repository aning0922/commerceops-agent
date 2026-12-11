"""A3 工具实现：M3 只读端口适配 + R5 利润工具（合成数据，无外部调用）。"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import cast
from zoneinfo import ZoneInfo

from commerceops.application.commerce.readonly_inquiry_contracts import (
    InventoryArgs,
    InventoryCall,
    OrdersArgs,
    OrdersCall,
    ProductsArgs,
    ProductsCall,
    ProvenanceEntry,
    ProvenanceKind,
    ReadPort,
    ReadResult,
    ReportsArgs,
    ReportsCall,
    Window,
)
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.agent.contracts import (
    PROFIT_TOOL,
    AgentCall,
    AgentContext,
    AgentToolPort,
    ProfitArgs,
    ProfitCall,
    ProfitFact,
    ProfitMetric,
    ProfitResult,
    ToolCapacityExceeded,
    evidence_key,
)
from commerceops.application.r5.agent.registry import ToolBinding, ToolRegistry, ToolSpec
from commerceops.domain.commerce_values import shop_timezone

BASIS_TO_SOURCE: dict[str, ProvenanceKind] = {
    "settlement_row": "imported_synthetic",
    "imported_synthetic": "imported_synthetic",
    "synthetic": "synthetic",
    "manual": "internal_runtime",
    "reference_rate": "reference_document",
    "allocated": "derived",
}
AMOUNT_UNIT = "金额"
STATUS_UNIT = "状态"
ROW_LIMIT = 10_000


@dataclass(frozen=True)
class ProfitDataset:
    """调用方装载的合成利润输入；binding 为本数据集摘要，随结果披露。"""

    shop_key: str
    shop_id: str
    currency: str
    timezone: str
    binding: str
    observed_at: datetime
    lines: tuple[dto.SettlementLine, ...]
    costs: tuple[dto.CostRecord, ...]
    allocations: tuple[dto.FreightAllocation, ...]
    labels: Mapping[str, str]


def filter_allocation(
    allocation: dto.FreightAllocation, skus: frozenset[str]
) -> dto.FreightAllocation | None:
    entries = tuple(line for line in allocation.allocations if line.sku_key in skus)
    if not entries:
        return None
    allocated = sum((dto.parse_amount(line.amount) for line in entries), Decimal(0))
    residual = dto.parse_amount(allocation.total_amount) - allocated
    return dto.FreightAllocation(
        shipment_id=allocation.shipment_id,
        mode=allocation.mode,
        total_amount=allocation.total_amount,
        currency=allocation.currency,
        occurred_at=allocation.occurred_at,
        source_ref=allocation.source_ref,
        allocations=entries,
        residual=dto.render_amount(residual),
    )


class SyntheticProfitSource:
    """确定性利润数据源：输入为已装载的合成结算行/成本/头程分摊。"""

    def __init__(self, dataset: ProfitDataset) -> None:
        if type(dataset.binding) is not str or len(dataset.binding) != 64:
            raise ValueError("INVALID_DATASET_BINDING")
        if dataset.observed_at.utcoffset() is None:
            raise ValueError("INVALID_OBSERVED_AT")
        if type(dataset.shop_key) is not str or not dataset.shop_key:
            raise ValueError("INVALID_SHOP_KEY")
        if type(dataset.shop_id) is not str or not 1 <= len(dataset.shop_id) <= 64:
            raise ValueError("INVALID_SHOP_ID")
        shop_timezone(dataset.timezone)
        prefix = f"{dataset.shop_key}/"
        if any(not key.startswith(prefix) for key in dataset.labels):
            raise ValueError("LABEL_SHOP_MISMATCH")
        self.dataset = dataset

    def contribution(self, args: ProfitArgs) -> dto.ProfitContribution:
        skus = frozenset(args.skus)
        lines = tuple(line for line in self.dataset.lines if not skus or line.sku_key in skus)
        costs = tuple(cost for cost in self.dataset.costs if not skus or cost.sku_key in skus)
        # 空 SKU 集 = 全店口径：头程必须保留全部分摊，不能过滤成空。
        allocations = (
            self.dataset.allocations
            if not skus
            else tuple(
                filtered
                for allocation in self.dataset.allocations
                if (filtered := filter_allocation(allocation, skus)) is not None
            )
        )
        return compute.contribution(
            shop_key=args.shop_key,
            period_from=args.period_from,
            period_to=args.period_to,
            timezone=self.dataset.timezone,
            currency=self.dataset.currency,
            lines=lines,
            costs=costs,
            allocations=allocations,
            simulation=False,
        )

    def known_skus(self) -> frozenset[str]:
        return frozenset(
            [line.sku_key for line in self.dataset.lines]
            + [cost.sku_key for cost in self.dataset.costs]
        )

    def scanned_rows(self) -> int:
        return len(self.dataset.lines) + len(self.dataset.costs) + len(self.dataset.allocations)


def _window_for(args: ProfitArgs, timezone: str) -> Window:
    zone = ZoneInfo(shop_timezone(timezone))
    start = datetime.combine(args.period_from, time.min, tzinfo=zone)
    try:
        end = datetime.combine(args.period_to + timedelta(days=1), time.min, tzinfo=zone)
    except OverflowError:
        # date.max 无法加一天：以当日最后一刻收口，保持 start < end。
        end = datetime.combine(args.period_to, time.max, tzinfo=zone)
    return Window(start=start, end=end)


def _incomplete(
    context: AgentContext, call: ProfitCall, code: str, rows: int, as_of: datetime
) -> ProfitResult:
    return ProfitResult(
        tool_call_id=call.tool_call_id,
        shop_key=call.args.shop_key,
        shop_id=context.shop_id,
        source_binding=context.profit_binding,
        snapshot_id=evidence_key(context.profit_binding, call.tool_call_id),
        as_of=as_of,
        complete=False,
        quality_flags=(code,),
        scanned_rows=rows,
        sku_keys=(),
        contribution=None,
    )


class ProfitTool:
    """r5.read_profit：纯计算只读工具；未知不写零，PARTIAL 显式披露。"""

    def __init__(self, source: SyntheticProfitSource) -> None:
        self._source = source

    async def read(
        self, context: AgentContext, call: AgentCall, *, deadline: float, rows_remaining: int
    ) -> ReadResult | ProfitResult:
        if not isinstance(call, ProfitCall):
            raise ValueError("UNSUPPORTED_TOOL")
        dataset = self._source.dataset
        args = call.args
        # 数据源自身绑定 shop_id：参数、上下文、数据集三者必须同店，防止跨店套用。
        if (
            args.shop_key != context.shop_key
            or args.shop_key != dataset.shop_key
            or context.shop_id != dataset.shop_id
        ):
            raise ValueError("SHOP_MISMATCH")
        rows = self._source.scanned_rows()
        as_of = dataset.observed_at
        if args.period_from < context.period_from or args.period_to > context.period_to:
            return _incomplete(context, call, "PERIOD_OUT_OF_CONTEXT", rows, as_of)
        if rows > rows_remaining:
            # 容量需以预算终止码上报，不能伪装成来源不完整。
            raise ToolCapacityExceeded("CAPACITY_LIMIT")
        unknown = frozenset(args.skus) - self._source.known_skus()
        if unknown:
            return _incomplete(context, call, "SKU_NOT_FOUND", rows, as_of)
        try:
            value = self._source.contribution(args)
            window = _window_for(args, dataset.timezone)
        except dto.LedgerRejected as exc:
            return _incomplete(context, call, exc.code, rows, as_of)
        except (ValueError, OverflowError):
            return _incomplete(context, call, "INVALID_PERIOD", rows, as_of)
        facts: list[ProfitFact] = []
        components: tuple[tuple[ProfitMetric, str | None, str], ...] = (
            ("net_sales", value.net_sales, AMOUNT_UNIT),
            ("cogs", value.cogs, AMOUNT_UNIT),
            ("marketplace_fees", value.marketplace_fees, AMOUNT_UNIT),
            ("inbound_freight_allocated", value.inbound_freight_allocated, AMOUNT_UNIT),
            ("contribution", value.contribution, AMOUNT_UNIT),
            ("known_subtotal", value.known_subtotal, AMOUNT_UNIT),
        )
        for metric, amount, unit in components:
            facts.append(
                ProfitFact(
                    evidence_id=evidence_key(
                        dataset.binding, call.tool_call_id, metric, str(args.period_from)
                    ),
                    metric=metric,
                    period=window,
                    as_of=as_of,
                    value=amount,
                    unit=unit,
                    currency=value.currency,
                    quality_flags=() if amount is not None else ("VALUE_UNKNOWN",),
                )
            )
        facts.append(
            ProfitFact(
                evidence_id=evidence_key(
                    dataset.binding, call.tool_call_id, "completeness", str(args.period_from)
                ),
                metric="completeness",
                period=window,
                as_of=as_of,
                value=value.completeness,
                unit=STATUS_UNIT,
            )
        )
        sku_keys = tuple(
            sorted(
                {ref.sku_key for ref in value.cost_basis_refs}
                | {component.removeprefix("cogs:") for component in value.unknown_components}
            )
        )
        sku_labels = {
            sku_key: dataset.labels[sku_key] for sku_key in sku_keys if sku_key in dataset.labels
        }
        counts: dict[str, int] = {}
        for count in value.provenance_summary:
            source = BASIS_TO_SOURCE[count.kind]
            counts[source] = counts.get(source, 0) + count.count
        counts["derived"] = counts.get("derived", 0) + len(facts)
        provenance = tuple(
            ProvenanceEntry(kind=cast(ProvenanceKind, kind), count=count)
            for kind, count in sorted(counts.items())
        )
        return ProfitResult(
            tool_call_id=call.tool_call_id,
            shop_key=args.shop_key,
            shop_id=context.shop_id,
            source_binding=dataset.binding,
            snapshot_id=evidence_key(dataset.binding, call.tool_call_id),
            as_of=as_of,
            complete=True,
            quality_flags=() if value.completeness == "COMPLETE" else ("PARTIAL_CONTRIBUTION",),
            scanned_rows=rows,
            sku_keys=sku_keys,
            sku_labels=sku_labels,
            facts=tuple(facts),
            provenance=provenance,
            contribution=value,
        )


class InquiryTool:
    """M3 只读工具适配：同一 ReadPort，A3 上下文只取询单子集。"""

    def __init__(self, port: ReadPort) -> None:
        self._port = port

    async def read(
        self, context: AgentContext, call: AgentCall, *, deadline: float, rows_remaining: int
    ) -> ReadResult | ProfitResult:
        if not isinstance(call, (ProductsCall, OrdersCall, InventoryCall, ReportsCall)):
            raise ValueError("UNSUPPORTED_TOOL")
        return await self._port.read(context.to_inquiry(), call, deadline, rows_remaining)


def default_registry(port: ReadPort, source: SyntheticProfitSource) -> ToolRegistry:
    registry = ToolRegistry()
    inquiry: AgentToolPort = InquiryTool(port)
    tools: tuple[tuple[ToolSpec, AgentToolPort], ...] = (
        (
            ToolSpec(
                name="commerce.read_products",
                domain="catalog",
                effect="read",
                description="按 SKU/标题/SKU 标签在店铺目录内精确匹配商品",
                input_model=ProductsArgs,
                output_name="ReadResult",
                provenance=("synthetic",),
                permission="commerce.read",
                max_calls_per_turn=2,
                max_rows_per_call=ROW_LIMIT,
            ),
            inquiry,
        ),
        (
            ToolSpec(
                name="commerce.read_orders",
                domain="orders",
                effect="read",
                description="读取指定窗口内订单行与退款队列的确定性汇总",
                input_model=OrdersArgs,
                output_name="ReadResult",
                provenance=("synthetic",),
                permission="commerce.read",
                max_calls_per_turn=2,
                max_rows_per_call=ROW_LIMIT,
            ),
            inquiry,
        ),
        (
            ToolSpec(
                name="commerce.read_inventory",
                domain="inventory",
                effect="read",
                description="读取指定 SKU 的可用库存与在途数量",
                input_model=InventoryArgs,
                output_name="ReadResult",
                provenance=("synthetic",),
                permission="commerce.read",
                max_calls_per_turn=2,
                max_rows_per_call=ROW_LIMIT,
            ),
            inquiry,
        ),
        (
            ToolSpec(
                name="reports.read",
                domain="reports",
                effect="read",
                description="按报告标识读取既有已授权分析报告",
                input_model=ReportsArgs,
                output_name="ReadResult",
                provenance=("synthetic",),
                permission="commerce.read",
                max_calls_per_turn=1,
                max_rows_per_call=ROW_LIMIT,
            ),
            inquiry,
        ),
        (
            ToolSpec(
                name=PROFIT_TOOL,
                domain="profit",
                effect="read",
                description="按店铺与期间计算贡献利润（Decimal 精确，未知不写零）",
                input_model=ProfitArgs,
                output_name="ProfitResult",
                provenance=(
                    "imported_synthetic",
                    "derived",
                    "reference_document",
                    "internal_runtime",
                ),
                permission="r5.profit.read",
                max_calls_per_turn=2,
                max_rows_per_call=ROW_LIMIT,
            ),
            ProfitTool(source),
        ),
    )
    for spec, port_entry in tools:
        registry.register(ToolBinding(spec=spec, port=port_entry))
    return registry


__all__ = [
    "BASIS_TO_SOURCE",
    "filter_allocation",
    "InquiryTool",
    "ProfitDataset",
    "ProfitTool",
    "SyntheticProfitSource",
    "default_registry",
]
