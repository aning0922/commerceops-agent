"""R5 合成金标生成/校验。固定种子、自实现 LCG、无外部服务、无被测实现参与。"""

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path

GENERATOR_VERSION = "r5-golden-1"
DEFAULT_SEED = 51001
MASK = (1 << 64) - 1
MULTIPLIER = 6364136223846793005
INCREMENT = 1442695040888963407

# 固定种子对账金标的 canonical SHA-256：由
# tests/r5/backend/test_reconciliation.py::test_fixed_seed_two_runs_give_identical_hashes
# 计算并与本常量逐字比对；verify 校验提交的 manifest 未被改写。
# 仅当金标内容经复核且有意变更时更新本常量，并在 A6 验收文档记录原因。
RECONCILIATION_REPORT_SHA256 = "235e1ef54280771c26cb7eb7209518a8ef9e0c84fc75f144e7c5cc4e9470abf8"

LISTINGS: tuple[tuple[str, ...], ...] = (
    ("shop_key", "listing_id", "sku", "title", "currency"),
    ("shop-a", "L-100", "SKU-A1", "A1 帆布托特包", "TWD"),
    ("shop-a", "L-101", "SKU-A2", "A2 保溫瓶", "TWD"),
    ("shop-a", "L-102", "SKU-SHARED", "跨店同名杯", "TWD"),
    ("shop-a", "L-103", "SKU-A3", "無成本商品", "TWD"),
    ("shop-a", "L-AMB", "SKU-AMB1", "歧義商品一", "TWD"),
    ("shop-a", "L-AMB", "SKU-AMB2", "歧義商品二", "TWD"),
    ("shop-b", "L-200", "SKU-B1", "B1 摺疊傘", "CNY"),
    ("shop-b", "L-201", "SKU-SHARED", "跨店同名杯", "CNY"),
    ("shop-b", "L-202", "SKU-X", "僅B店商品", "CNY"),
)

SETTLEMENT_HEADER = (
    "transaction_id",
    "sku",
    "fee_code",
    "quantity",
    "amount",
    "currency",
    "occurred_at",
)
SETTLEMENT_A: tuple[tuple[str, ...], ...] = (
    ("TXN-A-001", "SKU-A1", "sale", "10", "1500", "TWD", "2026-10-05T02:00:00Z"),
    ("TXN-A-001", "SKU-A1", "commission", "0", "-90", "TWD", "2026-10-05T02:00:00Z"),
    ("TXN-A-002", "SKU-A2", "sale", "20", "2400", "TWD", "2026-10-06T02:00:00Z"),
    ("TXN-A-002", "SKU-A2", "fulfillment", "0", "-60", "TWD", "2026-10-06T02:00:00Z"),
    ("TXN-A-003", "SKU-A3", "sale", "5", "500", "TWD", "2026-10-07T02:00:00Z"),
    ("TXN-A-004", "SKU-A1", "refund", "-1", "-150", "TWD", "2026-10-12T02:00:00Z"),
)
SETTLEMENT_B: tuple[tuple[str, ...], ...] = (
    ("TXN-B-001", "SKU-B1", "sale", "10", "600", "CNY", "2026-10-09T02:00:00Z"),
    ("TXN-B-001", "SKU-B1", "commission", "0", "-30", "CNY", "2026-10-09T02:00:00Z"),
    ("TXN-B-002", "SKU-SHARED", "sale", "4", "240", "CNY", "2026-10-10T02:00:00Z"),
)
SETTLEMENT_CROSS: tuple[tuple[str, ...], ...] = (
    ("TXN-C-001", "SKU-X", "sale", "2", "300", "TWD", "2026-10-08T02:00:00Z"),
)

COSTS: tuple[tuple[str, ...], ...] = (
    (
        "sku_key",
        "unit_cost",
        "currency",
        "basis",
        "effective_from",
        "effective_to",
        "reference_id",
        "source_url",
        "retrieved_at",
        "policy_version",
    ),
    ("shop-a/sku-a1", "80", "TWD", "imported_synthetic", "", "", "", "", "", ""),
    (
        "shop-a/sku-a1",
        "60",
        "TWD",
        "reference_rate",
        "2026-01-01",
        "2026-12-31",
        "RATE-A1-PURCHASE",
        "https://example.invalid/r5/rate-a1",
        "2026-10-01T00:00:00Z",
        "r5-rate-v1",
    ),
    ("shop-a/sku-a2", "120.5", "TWD", "imported_synthetic", "", "", "", "", "", ""),
    ("shop-a/sku-shared", "60", "TWD", "imported_synthetic", "", "", "", "", "", ""),
    ("shop-b/sku-b1", "40", "CNY", "imported_synthetic", "", "", "", "", "", ""),
    ("shop-b/sku-shared", "25", "CNY", "imported_synthetic", "", "", "", "", "", ""),
)

SHIPMENTS: tuple[tuple[str, ...], ...] = (
    (
        "shipment_id",
        "sku_key",
        "quantity",
        "weight_kg",
        "volume_m3",
        "goods_value",
        "freight_total",
        "currency",
        "occurred_at",
        "allocation_basis",
    ),
    (
        "SHIP-100",
        "shop-a/sku-a1",
        "10",
        "2.5",
        "0.01",
        "800",
        "300",
        "TWD",
        "2026-10-20T03:00:00Z",
        "quantity",
    ),
    (
        "SHIP-100",
        "shop-a/sku-a2",
        "20",
        "2.5",
        "0.015",
        "1600",
        "300",
        "TWD",
        "2026-10-20T03:00:00Z",
        "quantity",
    ),
    (
        "SHIP-100",
        "shop-a/sku-a3",
        "20",
        "2.0",
        "0.02",
        "1200",
        "300",
        "TWD",
        "2026-10-20T03:00:00Z",
        "quantity",
    ),
    (
        "SHIP-101",
        "shop-a/sku-a1",
        "10",
        "1.5",
        "0.01",
        "800",
        "300",
        "TWD",
        "2026-10-22T03:00:00Z",
        "billed_weight",
    ),
    (
        "SHIP-101",
        "shop-a/sku-a2",
        "20",
        "2.5",
        "0.015",
        "1600",
        "300",
        "TWD",
        "2026-10-22T03:00:00Z",
        "billed_weight",
    ),
    (
        "SHIP-101",
        "shop-a/sku-a3",
        "20",
        "1.0",
        "0.02",
        "1200",
        "300",
        "TWD",
        "2026-10-22T03:00:00Z",
        "billed_weight",
    ),
)


class Lcg:
    """显式 64-bit LCG；不依赖 random 模块的实现细节。"""

    def __init__(self, seed: int) -> None:
        self.state = (seed * MULTIPLIER + INCREMENT) & MASK

    def next(self) -> int:
        self.state = (MULTIPLIER * self.state + INCREMENT) & MASK
        return self.state >> 33

    def shuffle(self, rows: tuple[tuple[str, ...], ...]) -> tuple[tuple[str, ...], ...]:
        values = list(rows)
        for position in range(len(values), 1, -1):
            swap = self.next() % position
            values[position - 1], values[swap] = values[swap], values[position - 1]
        return tuple(values)


def _csv(rows: tuple[tuple[str, ...], ...]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def build(seed: int = DEFAULT_SEED) -> dict[str, bytes]:
    settlement_a = Lcg(seed ^ 0xA1A2).shuffle(SETTLEMENT_A)
    settlement_b = Lcg(seed ^ 0xB1B2).shuffle(SETTLEMENT_B)
    return {
        "listings.csv": _csv(LISTINGS),
        "settlement/shop-a-2026-10.csv": _csv((SETTLEMENT_HEADER,) + settlement_a),
        "settlement/shop-b-2026-10.csv": _csv((SETTLEMENT_HEADER,) + settlement_b),
        "settlement/shop-a-cross-shop.csv": _csv((SETTLEMENT_HEADER,) + SETTLEMENT_CROSS),
        "costs/purchase-costs.csv": _csv(COSTS),
        "shipments/shipments-2026-10.csv": _csv(SHIPMENTS),
    }


def bundle_digest(files: dict[str, bytes]) -> str:
    material = "".join(
        f"{name}\0{hashlib.sha256(files[name]).hexdigest()}\n" for name in sorted(files)
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def manifest(files: dict[str, bytes], seed: int = DEFAULT_SEED) -> dict[str, object]:
    document: dict[str, object] = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "files": {name: hashlib.sha256(files[name]).hexdigest() for name in sorted(files)},
        "bundle_sha256": bundle_digest(files),
    }
    # 对账金标仅在默认种子下定义；其他种子只承诺文件 bundle 的确定性。
    if seed == DEFAULT_SEED:
        document["reconciliation_report_sha256"] = RECONCILIATION_REPORT_SHA256
    return document


def manifest_bytes(files: dict[str, bytes], seed: int = DEFAULT_SEED) -> bytes:
    return (
        json.dumps(manifest(files, seed), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def generate(out: Path, seed: int = DEFAULT_SEED) -> dict[str, object]:
    files = build(seed)
    for name, data in files.items():
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    document = manifest(files, seed)
    (out / "manifest.json").write_bytes(manifest_bytes(files, seed))
    return document


def verify(out: Path) -> list[str]:
    errors: list[str] = []
    manifest_path = out / "manifest.json"
    try:
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ["MANIFEST_MISSING_OR_INVALID"]
    seed = document.get("seed")
    listed = document.get("files")
    if not isinstance(seed, int) or not isinstance(listed, dict):
        return ["MANIFEST_SHAPE"]
    if seed == DEFAULT_SEED and (
        document.get("reconciliation_report_sha256") != RECONCILIATION_REPORT_SHA256
    ):
        errors.append("RECONCILIATION_DIGEST")
    expected = build(seed)
    if sorted(listed) != sorted(expected):
        errors.append("MANIFEST_FILE_SET")
    for name in sorted(expected):
        path = out / name
        try:
            on_disk = path.read_bytes()
        except OSError:
            errors.append(f"MISSING:{name}")
            continue
        if on_disk != expected[name]:
            errors.append(f"MISMATCH:{name}")
        if listed.get(name) != hashlib.sha256(on_disk).hexdigest():
            errors.append(f"DIGEST:{name}")
    if document.get("bundle_sha256") != bundle_digest(expected):
        errors.append("BUNDLE_DIGEST")
    if (out / "manifest.json").read_bytes() != manifest_bytes(expected, seed):
        errors.append("MANIFEST_BYTES")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    generate_parser = commands.add_parser("generate")
    generate_parser.add_argument("--out", type=Path, required=True)
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    verify_parser = commands.add_parser("verify")
    verify_parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args(argv)
    if arguments.command == "generate":
        document = generate(arguments.out, arguments.seed)
        print(f"r5_golden bundle={document['bundle_sha256']} seed={document['seed']}")
        return 0
    errors = verify(arguments.out)
    for error in errors:
        print(error)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
