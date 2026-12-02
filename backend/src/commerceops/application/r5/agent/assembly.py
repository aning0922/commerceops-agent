"""M-04 离线装配：装载显式配置的已提交夹具，构建只读工具注册表。

只读本地文件；不访问网络、DB 或真实平台。夹具格式固定为 r5-golden-1 与
inventory-v1（Fixture.load 会校验清单哈希）。
"""

import csv
import hashlib
import io
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from commerceops.adapters.commerce.mock import Fixture, MockCommerce
from commerceops.application.commerce.readonly_inquiry_contracts import ReadResult
from commerceops.application.commerce.readonly_inquiry_tools import MockReadFacade
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.agent.contracts import (
    PROFIT_TOOL,
    AgentCall,
    AgentContext,
    ProfitCall,
    ProfitResult,
)
from commerceops.application.r5.agent.registry import ToolBinding, ToolRegistry
from commerceops.application.r5.identity import IdentityIndex
from commerceops.application.r5.ledger import preview_settlement
from commerceops.application.r5.tools import (
    ProfitDataset,
    ProfitTool,
    SyntheticProfitSource,
    default_registry,
    filter_allocation,
)

MAPPING = dto.SettlementColumnMapping(
    transaction_id="transaction_id",
    sku="sku",
    fee_code="fee_code",
    amount="amount",
    currency="currency",
    occurred_at="occurred_at",
    quantity="quantity",
)
SETTLEMENT_NAME = re.compile(r"^(?P<shop>[a-z0-9][a-z0-9-]{0,31})-(?P<period>\d{4}-\d{2})\.csv$")
# 窗口 6/批 7 已验的跨源别名：模型按上下文使用 commerce 夹具 SKU，R5 利润数据用 R5 键。
COMMERCE_PROFIT_SKU_MAP: dict[str, str] = {
    "sku/shop-a/100/p": "shop-a/sku-a1",
    "sku/shop-a/101/p": "shop-a/sku-a2",
}
SHOP_A_COMPLETE_COST = dto.CostRecord(
    sku_key="shop-a/sku-a3",
    unit_cost="100",
    currency="TWD",
    basis="imported_synthetic",
    source_ref=dto.CostSourceRef(kind="imported_synthetic", file_digest="b" * 64, row=2),
)


def load_commerce_fixture(directory: Path, case: str = "baseline") -> Fixture:
    return Fixture.load(directory, case)


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _amount(text: str) -> str:
    return dto.render_amount(Decimal(text))


def listing_records(golden: Path) -> tuple[dto.ListingRecord, ...]:
    return tuple(
        dto.ListingRecord(
            shop_key=row["shop_key"],
            listing_id=row["listing_id"],
            sku=row["sku"],
            title=row["title"],
            currency=row["currency"],  # type: ignore[arg-type]
        )
        for row in _rows(golden / "listings.csv")
    )


def cost_records(golden: Path) -> tuple[dto.CostRecord, ...]:
    data = (golden / "costs" / "purchase-costs.csv").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    records = []
    for number, row in enumerate(
        csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")), start=2
    ):
        if row["basis"] == "reference_rate":
            source_ref = dto.CostSourceRef(
                kind="reference_rate",
                reference_id=row["reference_id"],
                source_url=row["source_url"],
                retrieved_at=datetime.fromisoformat(row["retrieved_at"]),
                effective_from=date.fromisoformat(row["effective_from"]),
                effective_to=date.fromisoformat(row["effective_to"]),
                policy_version=row["policy_version"],
            )
            effective_from = date.fromisoformat(row["effective_from"])
            effective_to = date.fromisoformat(row["effective_to"])
        else:
            source_ref = dto.CostSourceRef(
                kind="imported_synthetic", file_digest=digest, row=number
            )
            effective_from = None
            effective_to = None
        records.append(
            dto.CostRecord(
                sku_key=row["sku_key"],
                unit_cost=_amount(row["unit_cost"]),
                currency=row["currency"],  # type: ignore[arg-type]
                basis=row["basis"],  # type: ignore[arg-type]
                source_ref=source_ref,
                effective_from=effective_from,
                effective_to=effective_to,
            )
        )
    return tuple(records)


def shipment_records(golden: Path) -> tuple[dto.ShipmentRecord, ...]:
    files = sorted((golden / "shipments").glob("*.csv"))
    if len(files) != 1:
        raise ValueError("SHIPMENT_FIXTURE_AMBIGUOUS")
    data = files[0].read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    grouped: dict[str, list[tuple[int, dict[str, str]]]] = {}
    for number, row in enumerate(
        csv.DictReader(io.StringIO(data.decode("utf-8"), newline="")), start=2
    ):
        grouped.setdefault(row["shipment_id"], []).append((number, row))
    shipments = []
    for shipment_id, entries in grouped.items():
        first_number, first = entries[0]
        shipments.append(
            dto.ShipmentRecord(
                shipment_id=shipment_id,
                mode=first["allocation_basis"],  # type: ignore[arg-type]
                freight_total=_amount(first["freight_total"]),
                currency=first["currency"],  # type: ignore[arg-type]
                occurred_at=datetime.fromisoformat(first["occurred_at"]).astimezone(UTC),
                source_ref=dto.CostSourceRef(
                    kind="imported_synthetic", file_digest=digest, row=first_number
                ),
                lines=tuple(
                    dto.FreightLine(
                        sku_key=row["sku_key"],
                        quantity=int(row["quantity"]),
                        weight_kg=_amount(row["weight_kg"]),
                        volume_m3=_amount(row["volume_m3"]),
                        goods_value=_amount(row["goods_value"]),
                    )
                    for _, row in entries
                ),
            )
        )
    return tuple(shipments)


def settlement_file(golden: Path, shop_key: str) -> Path | None:
    """每店恰好一个规范期间结算文件；cross-shop 等附加文件不参与装配。"""

    matches = [
        path
        for path in (golden / "settlement").glob("*.csv")
        if (match := SETTLEMENT_NAME.fullmatch(path.name)) is not None
        and match.group("shop") == shop_key
    ]
    return matches[0] if len(matches) == 1 else None


def golden_binding(golden: Path) -> str:
    manifest = json.loads((golden / "manifest.json").read_text())
    binding = manifest.get("bundle_sha256")
    if not isinstance(binding, str) or len(binding) != 64:
        raise ValueError("INVALID_GOLDEN_BINDING")
    return binding


def load_profit_source(
    golden: Path,
    shop_key: str,
    *,
    timezone: str,
    observed_at: datetime,
) -> SyntheticProfitSource | None:
    """装载一店的合成利润输入；无规范结算文件时返回 None（该店不注册利润工具）。"""

    path = settlement_file(golden, shop_key)
    if path is None:
        return None
    listings = listing_records(golden)
    preview = preview_settlement(
        path.read_bytes(),
        shop_key=shop_key,
        file_format="csv",
        mapping=MAPPING,
        index=IdentityIndex(listings),
    )
    if not preview.lines:
        return None
    costs = cost_records(golden)
    allocations = tuple(compute.allocate_freight(shipment) for shipment in shipment_records(golden))
    selected = frozenset(line.sku_key for line in preview.lines) | frozenset(
        record.sku_key for record in costs if record.sku_key.startswith(f"{shop_key}/")
    )
    filtered = tuple(
        entry
        for allocation in allocations
        if (entry := filter_allocation(allocation, selected)) is not None
    )
    labels = {
        f"{record.shop_key}/{record.sku.casefold()}": record.sku
        for record in listings
        if record.shop_key == shop_key
    }
    return SyntheticProfitSource(
        ProfitDataset(
            shop_key=shop_key,
            shop_id=shop_key,
            currency=preview.lines[0].currency,
            timezone=timezone,
            binding=golden_binding(golden),
            observed_at=observed_at,
            lines=preview.lines,
            costs=costs,
            allocations=filtered,
            labels=labels,
        )
    )


def complete_profit_source(source: SyntheticProfitSource) -> SyntheticProfitSource:
    """与 G5 批 7 同语义：shop-a 补齐 sku-a3 成本，保留全店头程分摊不变。"""

    base = source.dataset
    if base.shop_key != "shop-a":
        return source
    return SyntheticProfitSource(
        ProfitDataset(
            shop_key=base.shop_key,
            shop_id=base.shop_id,
            currency=base.currency,
            timezone=base.timezone,
            binding=base.binding,
            observed_at=base.observed_at,
            lines=base.lines,
            costs=base.costs + (SHOP_A_COMPLETE_COST,),
            allocations=base.allocations,
            labels=base.labels,
        )
    )


def load_complete_profit_source(
    golden: Path,
    shop_key: str,
    *,
    timezone: str,
    observed_at: datetime,
) -> SyntheticProfitSource | None:
    base = load_profit_source(golden, shop_key, timezone=timezone, observed_at=observed_at)
    return None if base is None else complete_profit_source(base)


class AliasProfitPort:
    """模型可见 commerce SKU ↔ R5 利润 SKU 别名（窗口 6/批 7 语义）。"""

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
        canonical = tuple(COMMERCE_PROFIT_SKU_MAP.get(sku, sku) for sku in call.args.skus)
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
            sku: result.sku_labels[COMMERCE_PROFIT_SKU_MAP.get(sku, sku)]
            for sku in requested
            if COMMERCE_PROFIT_SKU_MAP.get(sku, sku) in result.sku_labels
        }
        return result.model_copy(update={"sku_keys": requested, "sku_labels": labels})


def build_registry(fixture: Fixture, source: SyntheticProfitSource) -> ToolRegistry:
    return default_registry(MockReadFacade(MockCommerce(fixture)), source)


def build_runtime_registry(fixture: Fixture, source: SyntheticProfitSource) -> ToolRegistry:
    """默认注册表 + 利润工具接别名端口；其余工具原样复用。"""

    base = build_registry(fixture, source)
    registry = ToolRegistry()
    for name in base.names():
        binding = base.get(name)
        if binding is None:
            continue
        port = AliasProfitPort(source) if name == PROFIT_TOOL else binding.port
        registry.register(ToolBinding(spec=binding.spec, port=port))
    return registry


def fixture_skus(fixture: Fixture) -> tuple[str, ...]:
    """会话上下文缺省 SKU：夹具目录内该店全部商品键（确定性顺序）。"""

    return tuple(product.sku_key for product in fixture.products)


__all__ = [
    "AliasProfitPort",
    "build_registry",
    "build_runtime_registry",
    "COMMERCE_PROFIT_SKU_MAP",
    "complete_profit_source",
    "fixture_skus",
    "golden_binding",
    "load_complete_profit_source",
    "load_commerce_fixture",
    "load_profit_source",
    "settlement_file",
]
