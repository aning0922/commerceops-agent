"""A6c：只读对账端点复用会话/店铺授权，只消费已提交台账并回传 ReconciliationReport。"""

import csv
import io
import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.identity import IdentityIndex
from commerceops.application.r5.ledger import (
    preview_freight_batch,
    preview_settlement,
    preview_sku_cost,
)
from commerceops.application.r5.store import R5LedgerStore
from commerceops.application.replenishment.security import password_hash
from commerceops.entrypoints.api import create_app
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import SessionStore
from fastapi.testclient import TestClient
from psycopg import sql

from tests.r5.backend import support

pytestmark = pytest.mark.integration

ORIGIN = "http://127.0.0.1"
PATH = "/api/v5/r5/ledger/reconciliation"
SESSION = "commerceops_session"
PARAMS = {"shop_key": "shop-a", "period_from": "2026-10-01", "period_to": "2026-10-31"}


@dataclass
class Fixture:
    owner: DatabaseSettings
    organization: UUID
    shop_a: UUID
    shop_b: UUID
    config: WebConfig
    token: str


@pytest.fixture
def fixture() -> Iterator[Fixture]:
    base = DatabaseSettings()
    name = "r5_recon_http_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            organization, shop_a, shop_b = uuid4(), uuid4(), uuid4()
            app_id, tenant = str(uuid4()), str(uuid4())
            login = "r5-" + uuid4().hex[:12]
            password = secrets.token_urlsafe(24)
            with connect(owner) as db:
                db.execute(
                    """INSERT INTO business.organizations
                    (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
                    (organization, "R5 A6c HTTP fixture", app_id, tenant),
                )
                for shop, shop_key in ((shop_a, "shop-a"), (shop_b, "shop-b")):
                    db.execute(
                        """INSERT INTO business.shops
                        (id,organization_id,adapter_kind,external_shop_key,timezone,
                         currency,config_ref,environment)
                        VALUES (%s,%s,'mock',%s,'Asia/Taipei','TWD','r5_fixture','test')""",
                        (shop, organization, shop_key),
                    )
                _principal(db, organization, shop_a, app_id, tenant, login, password)
            _seed_ledger(owner, shop_a)
            config = WebConfig(
                owner,
                secrets.token_bytes(32),
                secrets.token_bytes(32),
                (ORIGIN,),
                transport_mode="local_http",
            )
            sessions = SessionStore(config)
            bootstrap, _ = sessions.bootstrap(None)
            assert bootstrap is not None
            token, _ = sessions.login(bootstrap, login, password, "127.0.0.1")
            yield Fixture(owner, organization, shop_a, shop_b, config, token)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _principal(
    db: psycopg.Connection[dict[str, Any]],
    organization: UUID,
    shop: UUID,
    app_id: str,
    tenant: str,
    login: str,
    password: str,
) -> UUID:
    principal, identity = uuid4(), uuid4()
    db.execute(
        """INSERT INTO business.principals
        (id,organization_id,display_name,roles) VALUES (%s,%s,'R5 user','{operator}')""",
        (principal, organization),
    )
    db.execute(
        """INSERT INTO business.identities
        (id,organization_id,principal_id,provider,app_id,tenant_key,external_subject)
        VALUES (%s,%s,%s,'web',%s,%s,%s)""",
        (identity, organization, principal, app_id, tenant, login),
    )
    db.execute(
        "INSERT INTO business.web_credentials VALUES (%s,%s,%s,%s,%s,true)",
        (login, organization, principal, identity, password_hash(password)),
    )
    db.execute(
        "INSERT INTO business.principal_shop_scopes VALUES (%s,%s,%s,true)",
        (organization, shop, principal),
    )
    db.execute(
        "INSERT INTO business.principal_role_shop_grants VALUES (%s,%s,%s,'operator',true)",
        (organization, shop, principal),
    )
    return principal


def _seed_ledger(owner: DatabaseSettings, shop_a: UUID) -> None:
    store = R5LedgerStore(owner)
    settlement = preview_settlement(
        support.settlement("shop-a-2026-10.csv"),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )
    cost = preview_sku_cost(
        support.cost_import(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.COST_MAPPING,
        index=support.index(),
    )
    freight = preview_freight_batch(
        support.freight_import(),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.FREIGHT_MAPPING,
        index=support.index(),
    )
    for preview in (settlement, cost, freight):
        assert preview.state == "READY"
        job = store.save_preview(shop_a, preview, request_key=uuid4())
        store.confirm(
            dto.ConfirmLedgerImport(
                shop_id=shop_a,
                request_key=uuid4(),
                job_id=job.job_id,
                expected_job_digest=preview.job_digest,
            )
        )


def _settlement_bytes(rows: list[tuple[str, str, str, int, str, str, str]]) -> bytes:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(
        ("transaction_id", "sku", "fee_code", "quantity", "amount", "currency", "occurred_at")
    )
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def _commit_settlement(
    store: R5LedgerStore, shop_a: UUID, data: bytes, index: IdentityIndex
) -> None:
    preview = preview_settlement(
        data,
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=index,
    )
    assert preview.state == "READY", preview.issues
    job = store.save_preview(shop_a, preview, request_key=uuid4())
    store.confirm(
        dto.ConfirmLedgerImport(
            shop_id=shop_a,
            request_key=uuid4(),
            job_id=job.job_id,
            expected_job_digest=preview.job_digest,
        )
    )


def _count(owner: DatabaseSettings, table: str) -> int:
    with connect(owner) as db:
        row = db.execute(
            sql.SQL("SELECT count(*) AS n FROM business.{}").format(sql.Identifier(table))
        ).fetchone()
    assert row is not None
    return int(row["n"])


def _client(fixture: Fixture) -> TestClient:
    return TestClient(
        create_app(web_config=fixture.config, r5_actions_enabled=True), base_url=ORIGIN
    )


def _get(client: TestClient, token: str | None, params: dict[str, str] | None = None) -> Any:
    if token:
        client.cookies.set(SESSION, token)
    return client.get(PATH, params=PARAMS if params is None else params, headers={"Origin": ORIGIN})


def test_reconciliation_reads_committed_ledger(fixture: Fixture) -> None:
    response = _get(_client(fixture), fixture.token)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"schema_version", "server_time", "trace_id", "reconciliation"}
    assert body["schema_version"] == "r5-action-v1"
    assert body["server_time"] is not None
    report = body["reconciliation"]
    assert report["state"] == "PARTIAL"
    assert report["rules_version"] == "r5-recon-1"
    assert report["unexplained"] == ["cogs:shop-a/sku-a3"]
    assert report["contribution"]["known_subtotal"] == "3500"
    assert report["contribution"]["completeness"] == "PARTIAL"
    rows = {row["sku_key"]: row for row in report["rows"]}
    assert set(rows) == {"shop-a/sku-a1", "shop-a/sku-a2", "shop-a/sku-a3"}
    assert rows["shop-a/sku-a1"]["state"] == "COMPLETE"
    assert rows["shop-a/sku-a1"]["contribution"] == "327.5"
    assert rows["shop-a/sku-a3"]["cogs"] is None
    locators = {source["locator"] for source in rows["shop-a/sku-a1"]["sources"]}
    assert any(locator.startswith("cost:imported_synthetic:") for locator in locators)
    assert "freight:SHIP-100:shop-a/sku-a1" in locators
    assert report["unallocated"] == []
    assert _count(fixture.owner, "r5_import_receipts") == 3


def test_invalid_period_is_422(fixture: Fixture) -> None:
    response = _get(
        _client(fixture),
        fixture.token,
        {"shop_key": "shop-a", "period_from": "2026-10-31", "period_to": "2026-10-01"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_REQUEST"
    missing = _get(_client(fixture), fixture.token, {"shop_key": "shop-a"})
    assert missing.status_code == 422
    assert missing.json()["error"]["code"] == "INVALID_REQUEST"


def test_shop_not_granted_is_403_and_unknown_is_404(fixture: Fixture) -> None:
    denied = _get(_client(fixture), fixture.token, {**PARAMS, "shop_key": "shop-b"})
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "ACCESS_DENIED"
    missing = _get(_client(fixture), fixture.token, {**PARAMS, "shop_key": "shop-z"})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "RESOURCE_NOT_FOUND"


def test_missing_session_is_401(fixture: Fixture) -> None:
    response = _get(_client(fixture), None)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_INVALID"


def test_report_too_large_from_accumulated_fee_refs_is_422(fixture: Fixture) -> None:
    store = R5LedgerStore(fixture.owner)
    rows = [
        (f"TXN-OVR-{position:05d}", "SKU-A1", "commission", 0, "-1", "TWD", "2026-10-05T02:00:00Z")
        for position in range(1001)
    ]
    for start in range(0, len(rows), 500):
        _commit_settlement(
            store, fixture.shop_a, _settlement_bytes(rows[start : start + 500]), support.index()
        )
    response = _get(_client(fixture), fixture.token)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "REPORT_TOO_LARGE"


def test_report_too_large_from_no_cost_skus_is_422(fixture: Fixture) -> None:
    store = R5LedgerStore(fixture.owner)
    extra = tuple(
        dto.ListingRecord(
            shop_key="shop-a",
            listing_id=f"L-N{position:04d}",
            sku=f"SKU-N{position:04d}",
            title="R5 overflow",
            currency="TWD",
        )
        for position in range(501)
    )
    index = IdentityIndex(support.listing_records() + extra)
    rows = [
        (
            f"TXN-N{position:05d}",
            f"SKU-N{position:04d}",
            "sale",
            1,
            "10",
            "TWD",
            "2026-10-10T02:00:00Z",
        )
        for position in range(501)
    ]
    for start in range(0, len(rows), 500):
        _commit_settlement(
            store, fixture.shop_a, _settlement_bytes(rows[start : start + 500]), index
        )
    response = _get(_client(fixture), fixture.token)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "REPORT_TOO_LARGE"
