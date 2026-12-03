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
from commerceops.application.commerce.readonly_inquiry_tools import MockReadFacade
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.agent.registry import ToolRegistry
from commerceops.application.r5.identity import IdentityIndex
from commerceops.application.r5.ledger import preview_settlement
from commerceops.application.r5.tools import (
    ProfitDataset,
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


def build_registry(fixture: Fixture, source: SyntheticProfitSource) -> ToolRegistry:
    return default_registry(MockReadFacade(MockCommerce(fixture)), source)


def fixture_skus(fixture: Fixture) -> tuple[str, ...]:
    """会话上下文缺省 SKU：夹具目录内该店全部商品键（确定性顺序）。"""

    return tuple(product.sku_key for product in fixture.products)


__all__ = [
    "build_registry",
    "fixture_skus",
    "golden_binding",
    "load_commerce_fixture",
    "load_profit_source",
    "settlement_file",
]
