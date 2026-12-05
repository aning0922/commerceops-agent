"""R5 夹具装载器：只读提交金标文件；期望值由测试手写，不在此反算。"""

import csv
import hashlib
import io
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.identity import IdentityIndex

ROOT = Path(__file__).resolve().parents[3]
GOLDEN = ROOT / "tests" / "fixtures" / "r5"
PERIOD_FROM = date(2026, 10, 1)
PERIOD_TO = date(2026, 10, 31)
MAPPING = dto.SettlementColumnMapping(
    transaction_id="transaction_id",
    sku="sku",
    fee_code="fee_code",
    amount="amount",
    currency="currency",
    occurred_at="occurred_at",
    quantity="quantity",
)
COST_MAPPING = dto.SkuCostColumnMapping(
    sku="sku",
    unit_cost="unit_cost",
    currency="currency",
    provenance="provenance",
    effective_from="effective_from",
    effective_to="effective_to",
    reference_id="reference_id",
    source_url="source_url",
    retrieved_at="retrieved_at",
    policy_version="policy_version",
)
FREIGHT_MAPPING = dto.FreightBatchColumnMapping(
    shipment_id="shipment_id",
    sku="sku",
    quantity="quantity",
    weight_kg="weight_kg",
    volume_m3="volume_m3",
    goods_value="goods_value",
    freight_total="freight_total",
    currency="currency",
    occurred_at="occurred_at",
    allocation_basis="allocation_basis",
    provenance="provenance",
    reference_id="reference_id",
    retrieved_at="retrieved_at",
)


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _amount(text: str) -> str:
    return dto.render_amount(Decimal(text))


def listing_records() -> tuple[dto.ListingRecord, ...]:
    return tuple(
        dto.ListingRecord(
            shop_key=row["shop_key"],
            listing_id=row["listing_id"],
            sku=row["sku"],
            title=row["title"],
            currency=row["currency"],  # type: ignore[arg-type]
        )
        for row in _rows(GOLDEN / "listings.csv")
    )


def index() -> IdentityIndex:
    return IdentityIndex(listing_records())


def settlement(name: str) -> bytes:
    return (GOLDEN / "settlement" / name).read_bytes()


def cost_import(name: str = "shop-a-costs-2026-10.csv") -> bytes:
    return (GOLDEN / "imports" / name).read_bytes()


def freight_import(name: str = "shop-a-freight-2026-10.csv") -> bytes:
    return (GOLDEN / "imports" / name).read_bytes()


def cost_records() -> tuple[dto.CostRecord, ...]:
    data = (GOLDEN / "costs" / "purchase-costs.csv").read_bytes()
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


def shipment_records() -> tuple[dto.ShipmentRecord, ...]:
    data = (GOLDEN / "shipments" / "shipments-2026-10.csv").read_bytes()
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


def allocations() -> tuple[dto.FreightAllocation, ...]:
    return tuple(compute.allocate_freight(shipment) for shipment in shipment_records())


def preview_name(shop: str) -> str:
    return f"{shop}-2026-10.csv"
