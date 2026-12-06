"""A6a owned PG：两类新导入的统一 preview→confirm→回执、幂等、来源绑定与核算衔接。"""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg
import pytest
from commerceops.application.r5 import compute
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.identity import IdentityIndex
from commerceops.application.r5.ledger import (
    preview_freight_batch,
    preview_settlement,
    preview_sku_cost,
)
from commerceops.application.r5.store import R5LedgerStore
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from psycopg import sql
from psycopg.types.json import Jsonb

from tests.r5.backend import support

pytestmark = pytest.mark.integration
APP = "commerceops_app"


@pytest.fixture
def database() -> Iterator[tuple[DatabaseSettings, UUID, UUID, UUID]]:
    base = DatabaseSettings()
    name = "r5_a6_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(
            f"DO $$ BEGIN IF to_regrole('{APP}') IS NULL "
            f"THEN CREATE ROLE {APP} NOLOGIN; END IF; END $$"
        )
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            organization, shop_a, shop_b = uuid4(), uuid4(), uuid4()
            with connect(owner) as db:
                db.execute("GRANT USAGE ON SCHEMA business TO commerceops_app")
                db.execute(
                    """INSERT INTO business.organizations
                    (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
                    (organization, "R5 A6a fixture", str(uuid4()), str(uuid4())),
                )
                for shop, currency in ((shop_a, "TWD"), (shop_b, "CNY")):
                    db.execute(
                        """INSERT INTO business.shops
                        (id,organization_id,adapter_kind,external_shop_key,timezone,
                         currency,config_ref,environment)
                        VALUES (%s,%s,'mock',%s,'Asia/Taipei',%s,'r5_fixture','test')""",
                        (shop, organization, str(uuid4()), currency),
                    )
            yield owner, organization, shop_a, shop_b
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _cost_preview(
    data: bytes | None = None, existing: frozenset[str] = frozenset()
) -> dto.SkuCostPreview:
    return preview_sku_cost(
        data if data is not None else support.cost_import(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.COST_MAPPING,
        index=support.index(),
        existing_cost_keys=existing,
    )


def _freight_preview(
    data: bytes | None = None, existing: frozenset[str] = frozenset()
) -> dto.FreightBatchPreview:
    return preview_freight_batch(
        data if data is not None else support.freight_import(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=support.index(),
        existing_freight_keys=existing,
    )


def _settlement_preview() -> dto.SettlementPreview:
    return preview_settlement(
        support.settlement("shop-a-2026-10.csv"),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )


def _confirm(
    store: R5LedgerStore,
    shop: UUID,
    job: dto.StoredJobRef,
    preview: dto.ImportPreview,
    request_key: UUID | None = None,
    *,
    supersede: bool = False,
) -> dto.LedgerImportReceipt:
    return store.confirm(
        dto.ConfirmLedgerImport(
            shop_id=shop,
            request_key=request_key or uuid4(),
            job_id=job.job_id,
            expected_job_digest=preview.job_digest,
            supersede=supersede,
        )
    )


def _count(owner: DatabaseSettings, table: str, shop: UUID) -> int:
    with connect(owner) as db:
        row = db.execute(
            sql.SQL("SELECT count(*) AS n FROM business.{} WHERE shop_id=%s").format(
                sql.Identifier(table)
            ),
            (shop,),
        ).fetchone()
    assert row is not None
    return int(row["n"])


def test_sku_cost_pipeline_readback_and_contribution(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _cost_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    assert job.state == "READY" and job.row_count == 3
    request_key = uuid4()
    receipt = _confirm(store, shop_a, job, preview, request_key)
    assert receipt.row_count == 3
    replay = _confirm(store, shop_a, job, preview, request_key)
    assert replay.receipt_id == receipt.receipt_id
    assert store.lookup(shop_a, request_key).status == "COMMITTED"
    with connect(owner) as db:
        head = db.execute("SELECT version_num FROM business.alembic_version").fetchone()
        rows = db.execute(
            """SELECT row_number, sku_key, unit_cost, provenance, basis, cost_key,
            effective_from, effective_to, source_ref FROM business.r5_sku_costs
            WHERE shop_id=%s ORDER BY row_number""",
            (shop_a,),
        ).fetchall()
    assert head == {"version_num": "0028_r5_cost_freight_recon"}
    assert len(rows) == 3
    imported, reference, manual = rows
    assert imported["provenance"] == "imported"
    assert imported["basis"] == "imported_synthetic"
    assert imported["cost_key"] == "shop-a/sku-a1|imported_synthetic||"
    assert imported["unit_cost"] == Decimal("80.00000")
    assert imported["source_ref"]["job_id"] == str(job.job_id)
    assert imported["source_ref"]["row"] == imported["row_number"]
    assert imported["effective_from"] is None
    assert reference["effective_from"].isoformat() == "2026-01-01"
    assert reference["source_ref"]["reference_id"] == "RATE-A1-PURCHASE"
    assert manual["provenance"] == "manual"
    assert manual["source_ref"]["reference_id"] == "MAN-A2-2026-10"
    records = store.cost_records(shop_a)
    assert {(record.sku_key, record.basis, record.unit_cost) for record in records} == {
        ("shop-a/sku-a1", "imported_synthetic", "80"),
        ("shop-a/sku-a1", "reference_rate", "60"),
        ("shop-a/sku-a2", "manual", "120.5"),
    }

    settlement = _settlement_preview()
    settlement_job = store.save_preview(shop_a, settlement, request_key=uuid4())
    _confirm(store, shop_a, settlement_job, settlement)
    freight = _freight_preview()
    freight_job = store.save_preview(shop_a, freight, request_key=uuid4())
    _confirm(store, shop_a, freight_job, freight)
    shipments = store.shipments(shop_a)
    assert [shipment.shipment_id for shipment in shipments] == ["SHIP-100", "SHIP-101"]
    allocations = tuple(compute.allocate_freight(shipment) for shipment in shipments)
    result = compute.contribution(
        shop_key="shop-a",
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        timezone="Asia/Taipei",
        currency="TWD",
        lines=settlement.lines,
        costs=store.cost_records(shop_a),
        allocations=allocations,
    )
    assert result.completeness == "PARTIAL"
    assert result.contribution is None and result.cogs is None
    assert result.unknown_components == ("cogs:shop-a/sku-a3",)
    assert (result.net_sales, result.marketplace_fees) == ("4250", "150")
    assert result.inbound_freight_allocated == "600"
    assert result.known_subtotal == "3500"
    assert {entry.kind: entry.count for entry in result.provenance_summary} == {
        "allocated": 4,
        "imported_synthetic": 1,
        "manual": 1,
        "settlement_row": 2,
    }
    assert [
        (conflict.sku_key, conflict.reason, conflict.ignored_basis) for conflict in result.conflicts
    ] == [("shop-a/sku-a1", "REFERENCE_RATE_HISTORICAL", "reference_rate")]


def test_duplicate_cost_file_is_blocked(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _cost_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    _confirm(store, shop_a, job, preview)
    second = store.save_preview(shop_a, _cost_preview(), request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, second, preview)
    assert caught.value.code == "DUPLICATE_IMPORT"
    assert _count(owner, "r5_sku_costs", shop_a) == 3
    assert _count(owner, "r5_import_receipts", shop_a) == 1
    state = store.job(second.job_id)
    assert state is not None and state.state == "READY"


def test_overlapping_cost_key_is_rejected_atomically(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _cost_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    _confirm(store, shop_a, job, preview)
    overlap = _cost_preview(
        b"sku,unit_cost,currency,provenance,effective_from,effective_to,"
        b"reference_id,source_url,retrieved_at,policy_version\n"
        b"SKU-A1,85,TWD,imported,,,,,,\n"
        b"SKU-SHARED,60,TWD,imported,,,,,,\n"
    )
    assert overlap.state == "READY"
    second = store.save_preview(shop_a, overlap, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, second, overlap)
    assert caught.value.code == "LEDGER_CONFLICT"
    assert _count(owner, "r5_sku_costs", shop_a) == 3
    assert _count(owner, "r5_import_receipts", shop_a) == 1


def test_same_request_key_with_different_kind_conflicts(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    cost = _cost_preview()
    cost_job = store.save_preview(shop_a, cost, request_key=uuid4())
    request_key = uuid4()
    _confirm(store, shop_a, cost_job, cost, request_key)
    freight = _freight_preview()
    freight_job = store.save_preview(shop_a, freight, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, freight_job, freight, request_key)
    assert caught.value.code == "IDEMPOTENCY_CONFLICT"
    assert _count(owner, "r5_freight_lines", shop_a) == 0


def test_freight_pipeline_grouping_and_replay(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _freight_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    receipt = _confirm(store, shop_a, job, preview)
    assert receipt.row_count == 4
    with connect(owner) as db:
        rows = db.execute(
            """SELECT row_number, shipment_id, freight_key, provenance, source_ref
            FROM business.r5_freight_lines WHERE shop_id=%s ORDER BY row_number""",
            (shop_a,),
        ).fetchall()
    assert len(rows) == 4
    assert rows[0]["freight_key"] == "SHIP-100|shop-a/sku-a1"
    assert rows[0]["source_ref"]["job_id"] == str(job.job_id)
    assert rows[3]["provenance"] == "manual"
    assert rows[3]["source_ref"]["reference_id"] == "MAN-SHIP-101"
    shipments = store.shipments(shop_a)
    assert [shipment.shipment_id for shipment in shipments] == ["SHIP-100", "SHIP-101"]
    allocations = [compute.allocate_freight(shipment) for shipment in shipments]
    assert [(line.sku_key, line.amount) for line in allocations[0].allocations] == [
        ("shop-a/sku-a1", "100"),
        ("shop-a/sku-a2", "200"),
    ]
    assert [(line.sku_key, line.amount) for line in allocations[1].allocations] == [
        ("shop-a/sku-a1", "112.5"),
        ("shop-a/sku-a2", "187.5"),
    ]
    assert all(allocation.residual == "0" for allocation in allocations)


def test_duplicate_freight_file_and_changed_line_are_blocked(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _freight_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    _confirm(store, shop_a, job, preview)
    second = store.save_preview(shop_a, _freight_preview(), request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, second, preview)
    assert caught.value.code == "DUPLICATE_IMPORT"
    changed = _freight_preview(
        b"shipment_id,sku,quantity,weight_kg,volume_m3,goods_value,freight_total,"
        b"currency,occurred_at,allocation_basis,provenance,reference_id,retrieved_at\n"
        b"SHIP-100,SKU-A1,10,2.5,0.01,800,999,TWD,2026-10-20T03:00:00Z,"
        b"quantity,imported,,\n"
    )
    assert changed.state == "READY"
    third = store.save_preview(shop_a, changed, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, third, changed)
    assert caught.value.code == "LEDGER_CONFLICT"
    assert _count(owner, "r5_freight_lines", shop_a) == 4
    assert _count(owner, "r5_import_receipts", shop_a) == 1


def test_shipment_group_conflict_across_jobs_is_blocked(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _freight_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    _confirm(store, shop_a, job, preview)
    extra_sku = _freight_preview(
        b"shipment_id,sku,quantity,weight_kg,volume_m3,goods_value,freight_total,"
        b"currency,occurred_at,allocation_basis,provenance,reference_id,retrieved_at\n"
        b"SHIP-100,SKU-SHARED,5,1,0.01,100,300,TWD,2026-10-20T03:00:00Z,"
        b"quantity,imported,,\n"
    )
    assert extra_sku.state == "READY"
    second = store.save_preview(shop_a, extra_sku, request_key=uuid4())
    _confirm(store, shop_a, second, extra_sku)
    assert _count(owner, "r5_freight_lines", shop_a) == 5

    conflicting = _freight_preview(
        b"shipment_id,sku,quantity,weight_kg,volume_m3,goods_value,freight_total,"
        b"currency,occurred_at,allocation_basis,provenance,reference_id,retrieved_at\n"
        b"SHIP-100,SKU-SHARED,5,1,0.01,100,999,TWD,2026-10-20T03:00:00Z,"
        b"quantity,imported,,\n"
    )
    third = store.save_preview(shop_a, conflicting, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, third, conflicting)
    assert caught.value.code == "LEDGER_CONFLICT"
    assert _count(owner, "r5_freight_lines", shop_a) == 5


def test_new_tables_have_least_privilege_and_job_bound_sources(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, organization, shop_a, _ = database
    with connect(owner) as db:
        for table in ("r5_sku_costs", "r5_freight_lines"):
            for privilege, allowed in (
                ("SELECT", True),
                ("INSERT", True),
                ("UPDATE", False),
                ("DELETE", False),
                ("TRUNCATE", False),
            ):
                assert db.execute(
                    "SELECT has_table_privilege(%s,%s,%s) AS allowed",
                    (APP, "business." + table, privilege),
                ).fetchone() == {"allowed": allowed}
        job_id = uuid4()
        file_digest = uuid4().hex + uuid4().hex
        job_digest = uuid4().hex + uuid4().hex
        db.execute(
            """INSERT INTO business.r5_import_jobs
            (id,organization_id,shop_id,preview_key,kind,file_digest,job_digest,state,
             row_count,issue_count,canonical_preview,expires_at)
            VALUES (%s,%s,%s,%s,'sku_cost',%s,%s,'READY',1,0,'{}',
             clock_timestamp() + interval '10 minutes')""",
            (job_id, organization, shop_a, uuid4(), file_digest, job_digest),
        )
    with connect(owner) as db:
        db.execute("SET ROLE commerceops_app")
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                """INSERT INTO business.r5_sku_costs
                (job_id,row_number,organization_id,shop_id,sku,sku_key,unit_cost,currency,
                 provenance,basis,cost_key,source_ref)
                VALUES (%s,2,%s,%s,'SKU-A1','shop-a/sku-a1',80,'TWD','imported',
                 'imported_synthetic','shop-a/sku-a1|imported_synthetic||',%s)""",
                (
                    job_id,
                    organization,
                    shop_a,
                    Jsonb(
                        {
                            "kind": "imported_synthetic",
                            "job_id": str(uuid4()),
                            "file_digest": file_digest,
                            "row": 2,
                        }
                    ),
                ),
            )


def _wide_index(count: int) -> IdentityIndex:
    return IdentityIndex(
        tuple(
            dto.ListingRecord(
                shop_key="shop-a",
                listing_id=f"L-WIDE{position}",
                sku=f"SKU-WIDE{position}",
                title=f"Wide {position}",
                currency="TWD",
            )
            for position in range(count)
        )
    )


def _wide_rows(positions: range) -> bytes:
    header = (
        "shipment_id,sku,quantity,weight_kg,volume_m3,goods_value,freight_total,"
        "currency,occurred_at,allocation_basis,provenance,reference_id,retrieved_at\n"
    )
    rows = "".join(
        f"SHIP-BIG,SKU-WIDE{position},1,1,0.01,100,30,TWD,"
        f"2026-10-20T03:00:00Z,quantity,imported,,\n"
        for position in positions
    )
    return (header + rows).encode()


def test_shipment_over_100_skus_across_jobs_is_rejected(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    index = _wide_index(101)
    first = preview_freight_batch(
        _wide_rows(range(100)),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=index,
    )
    assert first.state == "READY"
    job = store.save_preview(shop_a, first, request_key=uuid4())
    _confirm(store, shop_a, job, first)
    second = preview_freight_batch(
        _wide_rows(range(100, 101)),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=index,
    )
    assert second.state == "READY"
    job2 = store.save_preview(shop_a, second, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, job2, second)
    assert caught.value.code == "SHIPMENT_TOO_LARGE"
    assert _count(owner, "r5_freight_lines", shop_a) == 100


COST_HEADER = (
    "sku,unit_cost,currency,provenance,effective_from,effective_to,"
    "reference_id,source_url,retrieved_at,policy_version\n"
)
FREIGHT_HEADER = (
    "shipment_id,sku,quantity,weight_kg,volume_m3,goods_value,freight_total,"
    "currency,occurred_at,allocation_basis,provenance,reference_id,retrieved_at\n"
)


def test_cost_supersede_appends_a_version_and_readback_uses_it(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    first = _cost_preview()
    first_job = store.save_preview(shop_a, first, request_key=uuid4())
    _confirm(store, shop_a, first_job, first)
    correction = preview_sku_cost(
        (COST_HEADER + "SKU-A1,82,TWD,imported,,,,,,\n").encode(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.COST_MAPPING,
        index=support.index(),
        existing_cost_keys=frozenset({"shop-a/sku-a1|imported_synthetic||"}),
        supersede=True,
    )
    assert correction.state == "READY"
    job = store.save_preview(shop_a, correction, request_key=uuid4())
    receipt = _confirm(store, shop_a, job, correction, supersede=True)
    assert receipt.row_count == 1
    with connect(owner) as db:
        rows = db.execute(
            """SELECT cost_key, version, supersedes_job_id, unit_cost
            FROM business.r5_sku_costs WHERE shop_id=%s
             AND cost_key='shop-a/sku-a1|imported_synthetic||'
            ORDER BY version""",
            (shop_a,),
        ).fetchall()
    assert [item["version"] for item in rows] == [1, 2]
    assert rows[0]["supersedes_job_id"] is None
    assert rows[1]["supersedes_job_id"] == first_job.job_id
    assert rows[1]["unit_cost"] == Decimal("82.00000")
    records = store.cost_records(shop_a)
    assert sorted((record.sku_key, record.basis, record.unit_cost) for record in records) == [
        ("shop-a/sku-a1", "imported_synthetic", "82"),
        ("shop-a/sku-a1", "reference_rate", "60"),
        ("shop-a/sku-a2", "manual", "120.5"),
    ]
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, job, correction)
    assert caught.value.code == "NOT_CONFIRMABLE"


def test_settlement_jobs_cannot_supersede(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    preview = _settlement_preview()
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, job, preview, supersede=True)
    assert caught.value.code == "SUPERSEDE_UNSUPPORTED"
    assert _count(owner, "r5_settlement_rows", shop_a) == 0
    assert _count(owner, "r5_import_receipts", shop_a) == 0


def test_freight_line_supersede_appends_a_version_and_readback_uses_it(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    first = _freight_preview()
    first_job = store.save_preview(shop_a, first, request_key=uuid4())
    _confirm(store, shop_a, first_job, first)
    correction = preview_freight_batch(
        (
            FREIGHT_HEADER + "SHIP-100,SKU-A1,12,2.5,0.01,800,300,TWD,"
            "2026-10-20T03:00:00Z,quantity,imported,,\n"
        ).encode(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=support.index(),
        existing_freight_keys=frozenset({"SHIP-100|shop-a/sku-a1"}),
        supersede=True,
    )
    assert correction.state == "READY"
    job = store.save_preview(shop_a, correction, request_key=uuid4())
    _confirm(store, shop_a, job, correction, supersede=True)
    with connect(owner) as db:
        rows = db.execute(
            """SELECT version, supersedes_job_id, quantity FROM business.r5_freight_lines
            WHERE shop_id=%s AND freight_key='SHIP-100|shop-a/sku-a1'
            ORDER BY version""",
            (shop_a,),
        ).fetchall()
    assert [(item["version"], item["quantity"]) for item in rows] == [(1, 10), (2, 12)]
    assert rows[1]["supersedes_job_id"] == first_job.job_id
    shipments = store.shipments(shop_a)
    quantity = shipments[0]
    assert quantity.shipment_id == "SHIP-100"
    assert [(line.sku_key, line.quantity) for line in quantity.lines] == [
        ("shop-a/sku-a1", 12),
        ("shop-a/sku-a2", 20),
    ]
    allocation = compute.allocate_freight(quantity)
    assert [(line.sku_key, line.amount) for line in allocation.allocations] == [
        ("shop-a/sku-a1", "112.5"),
        ("shop-a/sku-a2", "187.5"),
    ]
    assert allocation.residual == "0"

    header_change = preview_freight_batch(
        (
            FREIGHT_HEADER + "SHIP-100,SKU-A1,12,2.5,0.01,800,999,TWD,"
            "2026-10-20T03:00:00Z,quantity,imported,,\n"
        ).encode(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=support.index(),
        existing_freight_keys=frozenset({"SHIP-100|shop-a/sku-a1"}),
        supersede=True,
    )
    assert header_change.state == "READY"
    conflicting = store.save_preview(shop_a, header_change, request_key=uuid4())
    with pytest.raises(dto.LedgerRejected) as caught:
        _confirm(store, shop_a, conflicting, header_change, supersede=True)
    assert caught.value.code == "LEDGER_CONFLICT"
    assert _count(owner, "r5_freight_lines", shop_a) == 5


def test_reconcile_over_ledger_readback(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    cost = _cost_preview()
    cost_job = store.save_preview(shop_a, cost, request_key=uuid4())
    _confirm(store, shop_a, cost_job, cost)
    settlement = _settlement_preview()
    settlement_job = store.save_preview(shop_a, settlement, request_key=uuid4())
    _confirm(store, shop_a, settlement_job, settlement)
    freight = _freight_preview()
    freight_job = store.save_preview(shop_a, freight, request_key=uuid4())
    _confirm(store, shop_a, freight_job, freight)
    report = compute.reconcile(
        shop_key="shop-a",
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        timezone="Asia/Taipei",
        currency="TWD",
        lines=settlement.lines,
        costs=store.cost_records(shop_a),
        shipments=store.shipments(shop_a),
    )
    assert report.state == "PARTIAL"
    assert report.contribution.known_subtotal == "3500"
    by_sku = {row.sku_key: row for row in report.rows}
    assert by_sku["shop-a/sku-a1"].contribution == "327.5"
    assert by_sku["shop-a/sku-a2"].contribution == "-457.5"
    assert by_sku["shop-a/sku-a3"].state == "PARTIAL"
    assert by_sku["shop-a/sku-a3"].cogs is None
    assert report.unexplained == ("cogs:shop-a/sku-a3",)
    purchase_locators = [
        source.locator for source in by_sku["shop-a/sku-a1"].sources if source.component == "cogs"
    ]
    assert len(purchase_locators) == 1
    assert purchase_locators[0].startswith("cost:imported_synthetic:")
    freight_locators = [
        source.locator
        for source in by_sku["shop-a/sku-a1"].sources
        if source.component == "inbound_freight"
    ]
    assert freight_locators == [
        "freight:SHIP-100:shop-a/sku-a1",
        "freight:SHIP-101:shop-a/sku-a1",
    ]
    assert report.contribution.conflicts[0].reason == "REFERENCE_RATE_HISTORICAL"


def test_superseding_one_of_one_hundred_existing_skus_is_allowed(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    index = _wide_index(100)
    first = preview_freight_batch(
        _wide_rows(range(100)),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=index,
    )
    job = store.save_preview(shop_a, first, request_key=uuid4())
    _confirm(store, shop_a, job, first)
    correction = preview_freight_batch(
        (
            FREIGHT_HEADER + "SHIP-BIG,SKU-WIDE0,2,1,0.01,100,30,TWD,"
            "2026-10-20T03:00:00Z,quantity,imported,,\n"
        ).encode(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=index,
        existing_freight_keys=frozenset({"SHIP-BIG|shop-a/sku-wide0"}),
        supersede=True,
    )
    assert correction.state == "READY"
    correction_job = store.save_preview(shop_a, correction, request_key=uuid4())
    _confirm(store, shop_a, correction_job, correction, supersede=True)
    with connect(owner) as db:
        versions = db.execute(
            """SELECT version FROM business.r5_freight_lines
            WHERE shop_id=%s AND freight_key='SHIP-BIG|shop-a/sku-wide0'
            ORDER BY version""",
            (shop_a,),
        ).fetchall()
        keys = db.execute(
            """SELECT count(DISTINCT freight_key) AS n FROM business.r5_freight_lines
            WHERE shop_id=%s""",
            (shop_a,),
        ).fetchone()
    assert [item["version"] for item in versions] == [1, 2]
    assert keys == {"n": 100}
    assert _count(owner, "r5_freight_lines", shop_a) == 101


def _wait_for_blocked_receipt_inserts(owner: DatabaseSettings, expected: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with connect(owner) as db:
            row = db.execute(
                """SELECT count(*) AS n FROM pg_stat_activity
                WHERE datname=current_database() AND wait_event_type='Lock'
                 AND query ILIKE '%INSERT INTO business.r5_import_receipts%'"""
            ).fetchone()
        if row is not None and row["n"] >= expected:
            return
        time.sleep(0.05)
    raise AssertionError("confirm transactions did not block on the receipt table")


def test_concurrent_supersedes_never_fork_the_version_chain(
    database: tuple[DatabaseSettings, UUID, UUID, UUID],
) -> None:
    owner, _, shop_a, _ = database
    store = R5LedgerStore(owner)
    first = _cost_preview()
    first_job = store.save_preview(shop_a, first, request_key=uuid4())
    _confirm(store, shop_a, first_job, first)
    corrections: list[tuple[dto.SkuCostPreview, dto.StoredJobRef]] = []
    for unit_cost in ("82", "83"):
        preview = preview_sku_cost(
            (COST_HEADER + f"SKU-A1,{unit_cost},TWD,imported,,,,,,\n").encode(),
            shop_key="shop-a",
            file_format="csv",
            mapping=support.COST_MAPPING,
            index=support.index(),
            existing_cost_keys=frozenset({"shop-a/sku-a1|imported_synthetic||"}),
            supersede=True,
        )
        assert preview.state == "READY"
        job = store.save_preview(shop_a, preview, request_key=uuid4())
        corrections.append((preview, job))

    def run(index: int) -> dto.LedgerImportReceipt | str:
        preview, job = corrections[index]
        try:
            return R5LedgerStore(owner).confirm(
                dto.ConfirmLedgerImport(
                    shop_id=shop_a,
                    request_key=uuid4(),
                    job_id=job.job_id,
                    expected_job_digest=preview.job_digest,
                    supersede=True,
                )
            )
        except dto.LedgerRejected as error:
            return error.code

    # 表锁保证两个事务都先读到 v1 再进入 receipt INSERT；锁必须在收集 future 之前释放。
    pool = ThreadPoolExecutor(max_workers=2)
    try:
        with connect(owner) as locker:
            locker.execute("LOCK TABLE business.r5_import_receipts IN EXCLUSIVE MODE")
            futures = [pool.submit(run, index) for index in range(2)]
            _wait_for_blocked_receipt_inserts(owner, 2)
        results = [future.result(timeout=30) for future in futures]
    finally:
        pool.shutdown(wait=True)
    successes = [item for item in results if isinstance(item, dto.LedgerImportReceipt)]
    failures = [item for item in results if item == "LEDGER_CONFLICT"]
    assert len(successes) == 1 and len(failures) == 1
    with connect(owner) as db:
        versions = db.execute(
            """SELECT version FROM business.r5_sku_costs
            WHERE shop_id=%s AND cost_key='shop-a/sku-a1|imported_synthetic||'
            ORDER BY version""",
            (shop_a,),
        ).fetchall()
        states = db.execute(
            """SELECT state FROM business.r5_import_jobs WHERE id = ANY(%s)
            ORDER BY state""",
            ([job.job_id for _, job in corrections],),
        ).fetchall()
    assert [item["version"] for item in versions] == [1, 2]
    assert [item["state"] for item in states] == ["COMMITTED", "READY"]
    assert _count(owner, "r5_import_receipts", shop_a) == 2
