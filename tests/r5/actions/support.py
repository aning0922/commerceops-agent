"""A4 自有 PG/会话夹具：组织、双店、创建人/审批人、demo 租户与登录会话。"""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import psycopg
from commerceops.application.r5 import actions as dto
from commerceops.application.replenishment.contracts import WebActor
from commerceops.application.replenishment.security import password_hash
from commerceops.entrypoints.api import create_app
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.r5_actions import R5ActionsStore
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import SessionStore
from fastapi.testclient import TestClient
from psycopg import sql

ORIGIN = "http://127.0.0.1"
SESSION = "commerceops_session"
FACTS = "f" * 64


@dataclass
class User:
    login: str
    password: str
    token: str
    csrf: str
    actor: WebActor
    principal: UUID


@dataclass
class Owned:
    owner: DatabaseSettings
    organization: UUID
    shop_a: UUID
    shop_b: UUID
    demo_organization: UUID
    demo_shop: UUID
    config: WebConfig
    users: dict[str, User]

    def store(self) -> R5ActionsStore:
        return R5ActionsStore(self.owner)

    def client(self) -> TestClient:
        return TestClient(
            create_app(web_config=self.config, r5_actions_enabled=True), base_url=ORIGIN
        )

    def draft(
        self,
        user: str = "creator",
        *,
        shop: UUID | None = None,
        stock_pool: str | None = None,
        **overrides: Any,
    ) -> dto.CreateDraftRequest:
        values: dict[str, Any] = {
            "shop_id": shop or self.shop_a,
            "title": "补货内部任务",
            "reason": "上月销量上升且库存偏低",
            "facts_hash": FACTS,
            "plan_version": 1,
            "payload": dto.ActionPayload(
                item=dto.DraftItem(
                    sku_key="shop-a/sku-a1",
                    stock_pool_key=stock_pool or "pool-" + uuid4().hex[:12],
                    quantity=12,
                )
            ),
            "source_refs": (dto.DraftSourceRef(kind="profit", ref="r5-golden-1/shop-a/2026-10"),),
        }
        values.update(overrides)
        return dto.CreateDraftRequest.model_validate(values)

    def confirm(
        self,
        draft: dto.DraftView,
        *,
        decision: str = "confirm",
        request_key: UUID | None = None,
        **overrides: Any,
    ) -> dto.ConfirmRequest:
        values: dict[str, Any] = {
            "draft_id": draft.draft_id,
            "request_key": request_key or uuid4(),
            "expected_facts_hash": draft.facts_hash,
            "expected_version": draft.plan_version,
            "decision": decision,
            "reason": "批准执行" if decision == "confirm" else "暂不执行",
        }
        values.update(overrides)
        return dto.ConfirmRequest.model_validate(values)

    def count(self, table: str, where: str = "", params: tuple[Any, ...] = ()) -> int:
        with connect(self.owner) as db:
            row = db.execute(
                sql.SQL("SELECT count(*) AS n FROM business.{} ").format(sql.Identifier(table))
                + sql.SQL(where),
                params,
            ).fetchone()
        assert row is not None
        return int(row["n"])


def _user(
    db: psycopg.Connection[dict[str, Any]],
    organization: UUID,
    shop: UUID,
    app_id: str,
    tenant: str,
    name: str,
    roles: list[str],
) -> tuple[str, str, UUID]:
    login = f"r5-{name}-{uuid4().hex[:10]}"
    password = secrets.token_urlsafe(24)
    principal, identity = uuid4(), uuid4()
    db.execute(
        """INSERT INTO business.principals
        (id,organization_id,display_name,roles) VALUES (%s,%s,%s,%s)""",
        (principal, organization, f"R5 {name}", roles),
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
    for role in roles:
        db.execute(
            "INSERT INTO business.principal_role_shop_grants VALUES (%s,%s,%s,%s,true)",
            (organization, shop, principal, role),
        )
    return login, password, principal


def _organization(db: psycopg.Connection[dict[str, Any]], name: str) -> tuple[UUID, str, str, UUID]:
    organization, app_id, tenant = uuid4(), str(uuid4()), str(uuid4())
    shop = uuid4()
    db.execute(
        """INSERT INTO business.organizations
        (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
        (organization, name, app_id, tenant),
    )
    db.execute(
        """INSERT INTO business.shops
        (id,organization_id,adapter_kind,external_shop_key,timezone,currency,
         config_ref,environment)
        VALUES (%s,%s,'mock',%s,'Asia/Taipei','TWD','r5_fixture','test')""",
        (shop, organization, str(uuid4())),
    )
    return organization, app_id, tenant, shop


def _demo_tenant(organization: UUID, owner: DatabaseSettings) -> None:
    # 仅测试夹具：跳过 V4 完整绑定（sessions/personas/两张 demo 店），只保留
    # v4_demo_tenants 行供 R5 demo 标记识别；真实 demo 绑定仍由 v4_demo_provision 维护。
    version = "v4-demo-seed-1"
    digest = "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a"
    with connect(owner) as control:
        control.execute("ALTER TABLE business.v4_demo_tenants DISABLE TRIGGER v4_demo_commit")
    try:
        with connect(owner) as db:
            db.execute(
                """INSERT INTO business.v4_demo_fixture_versions
                (version,generator_version,canonical_content,content,content_hash,
                 snapshot_at)
                VALUES (%s,'v4-seed-generator-1','{}','{}'::jsonb,%s,clock_timestamp())
                ON CONFLICT (version) DO NOTHING""",
                (version, digest),
            )
            tenant = uuid4()
            db.execute(
                """INSERT INTO business.v4_demo_tenants
                (id,organization_id,fixture_version,fixture_digest,created_at,expires_at,
                 retain_until)
                SELECT %s,%s,%s,%s,now,now+interval '30 minutes',
                 now+interval '24 hours 30 minutes'
                FROM (SELECT clock_timestamp() AS now) clock""",
                (tenant, organization, version, digest),
            )
    finally:
        with connect(owner) as control:
            control.execute("ALTER TABLE business.v4_demo_tenants ENABLE TRIGGER v4_demo_commit")


def _login(config: WebConfig, login: str, password: str) -> tuple[str, str, WebActor]:
    sessions = SessionStore(config)
    bootstrap, _ = sessions.bootstrap(None)
    assert bootstrap is not None
    token, data = sessions.login(bootstrap, login, password, "127.0.0.1")
    actor = sessions.authenticate(token)
    return token, data["csrf_token"], actor


@contextmanager
def owned_database() -> Iterator[Owned]:
    base = DatabaseSettings()
    name = "r5_a4_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            secrets_material = (secrets.token_bytes(32), secrets.token_bytes(32))
            config = WebConfig(
                owner,
                secrets_material[0],
                secrets_material[1],
                (ORIGIN,),
                transport_mode="local_http",
            )
            with connect(owner) as db:
                organization, app_id, tenant, shop_a = _organization(db, "R5 A4")
                shop_b = uuid4()
                db.execute(
                    """INSERT INTO business.shops
                    (id,organization_id,adapter_kind,external_shop_key,timezone,currency,
                     config_ref,environment)
                    VALUES (%s,%s,'mock',%s,'Asia/Taipei','TWD','r5_fixture','test')""",
                    (shop_b, organization, str(uuid4())),
                )
                creator = _user(db, organization, shop_a, app_id, tenant, "creator", ["operator"])
                peer = _user(db, organization, shop_a, app_id, tenant, "peer", ["operator"])
                approver = _user(db, organization, shop_a, app_id, tenant, "approver", ["approver"])
                other_shop = _user(db, organization, shop_b, app_id, tenant, "other", ["operator"])
                demo_organization, demo_app, demo_tenant_key, demo_shop = _organization(
                    db, "R5 A4 demo"
                )
                demo = _user(
                    db,
                    demo_organization,
                    demo_shop,
                    demo_app,
                    demo_tenant_key,
                    "demo",
                    ["operator"],
                )
            _demo_tenant(demo_organization, owner)
            users: dict[str, User] = {}
            for key, (login, password, principal) in {
                "creator": creator,
                "peer": peer,
                "approver": approver,
                "other": other_shop,
                "demo": demo,
            }.items():
                token, csrf, actor = _login(config, login, password)
                users[key] = User(login, password, token, csrf, actor, principal)
            yield Owned(
                owner,
                organization,
                shop_a,
                shop_b,
                demo_organization,
                demo_shop,
                config,
                users,
            )
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
