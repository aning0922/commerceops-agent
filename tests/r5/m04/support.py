"""M-04 测试支持：离线 stub 身份桩与自有 PG/会话夹具（不触真实模型/平台）。"""

import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import psycopg
from commerceops.adapters.model_explanation.tool_ledger import (
    TOOLS_PROMPT_VERSION,
    U01_BUDGET_USD,
    U01_MAX_CALLS,
    U01_STAGE_BUDGET_USD,
    U01_WINDOW_END,
    U01_WINDOW_START,
)
from commerceops.application.r5.agent.contracts import (
    MODEL_TOOL_NAMES,
    AgentCall,
    AgentContext,
)
from commerceops.application.replenishment.contracts import WebActor
from commerceops.application.replenishment.security import password_hash
from commerceops.entrypoints.api import create_app
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.r5_agent_config import R5AgentConfig
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import SessionStore
from fastapi.testclient import TestClient
from psycopg import sql

ORIGIN = "http://127.0.0.1"
SESSION = "commerceops_session"
ROOT = Path(__file__).resolve().parents[3]
COMMERCE = ROOT / "tests/fixtures/r5/agent/commerce-v1"
GOLDEN = ROOT / "tests/fixtures/r5"
PATH = "/api/v5/r5/agent/turns"
SHOP_KEY = "shop-a"


class AllowIdentity:
    async def authorize(self, context: AgentContext, call: AgentCall | None) -> bool:
        return True

    async def permits(self, context: AgentContext, permission: str) -> bool:
        return True


def agent_config(**overrides: Any) -> R5AgentConfig:
    values: dict[str, Any] = {
        "enabled": True,
        "fixture_directory": COMMERCE,
        "golden_directory": GOLDEN,
    }
    values.update(overrides)
    return R5AgentConfig(**values)


def turn(**overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "shop_key": SHOP_KEY,
        "question": "分析 2026-10 期间的利润与库存状况",
        "period_from": "2026-10-01",
        "period_to": "2026-10-31",
    }
    values.update(overrides)
    return values


def signed_window_grant(directory: Path) -> Path:
    """复用已签窗口常量构造授权文件，仅用于窗口门禁测试；不发起请求。"""

    path = directory / "grant.json"
    path.write_text(
        json.dumps(
            {
                "window_id": "g5-test-window",
                "starts_at": U01_WINDOW_START.isoformat(),
                "ends_at": U01_WINDOW_END.isoformat(),
                "max_calls": U01_MAX_CALLS,
                "budget_usd": str(U01_BUDGET_USD),
                "stage_budget_usd": str(U01_STAGE_BUDGET_USD),
                "tools": list(MODEL_TOOL_NAMES),
                "prompt_version": TOOLS_PROMPT_VERSION,
            }
        )
    )
    return path


def headers(user: "User | None") -> dict[str, str]:
    values = {"Origin": ORIGIN}
    if user is not None:
        values["X-CSRF-Token"] = user.csrf
    return values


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
    shop_main: UUID
    shop_other: UUID
    config: WebConfig
    users: dict[str, User] = field(default_factory=dict)

    def client(self, agent: R5AgentConfig | None = None) -> TestClient:
        return TestClient(
            create_app(
                web_config=self.config,
                r5_actions_enabled=True,
                r5_agent_config=agent or agent_config(),
            ),
            base_url=ORIGIN,
        )

    def signed_in(self, user: str = "operator", agent: R5AgentConfig | None = None) -> TestClient:
        client = self.client(agent)
        client.cookies.set(SESSION, self.users[user].token)
        return client

    def count(self, table: str) -> int:
        with connect(self.owner) as db:
            row = db.execute(
                sql.SQL("SELECT count(*) AS n FROM business.{}").format(sql.Identifier(table))
            ).fetchone()
        if row is None:
            raise RuntimeError("COUNT_UNAVAILABLE")
        return int(row["n"])

    def business_counts(self) -> dict[str, int]:
        return {
            table: self.count(table)
            for table in (
                "business_tasks",
                "approvals",
                "executions",
                "replenishment_items",
                "r5_action_drafts",
                "r5_action_confirmations",
            )
        }


def _user(
    db: psycopg.Connection[dict[str, Any]],
    organization: UUID,
    shop: UUID | None,
    app_id: str,
    tenant: str,
    name: str,
    roles: list[str],
) -> tuple[str, str, UUID]:
    login = f"r5-m04-{name}-{uuid4().hex[:10]}"
    password = secrets.token_urlsafe(24)
    principal, identity = uuid4(), uuid4()
    db.execute(
        """INSERT INTO business.principals
        (id,organization_id,display_name,roles) VALUES (%s,%s,%s,%s)""",
        (principal, organization, f"R5 M04 {name}", roles),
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
    if shop is not None:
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


def _login(config: WebConfig, login: str, password: str) -> tuple[str, str, WebActor]:
    sessions = SessionStore(config)
    bootstrap, _ = sessions.bootstrap(None)
    if bootstrap is None:
        raise RuntimeError("SESSION_BOOTSTRAP_UNAVAILABLE")
    token, data = sessions.login(bootstrap, login, password, "127.0.0.1")
    actor = sessions.authenticate(token)
    return token, str(data["csrf_token"]), actor


@contextmanager
def owned_database() -> Iterator[Owned]:
    base = DatabaseSettings()
    name = "r5_m04_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            config = WebConfig(
                owner,
                secrets.token_bytes(32),
                secrets.token_bytes(32),
                (ORIGIN,),
                transport_mode="local_http",
            )
            with connect(owner) as db:
                organization, app_id, tenant = uuid4(), str(uuid4()), str(uuid4())
                shop_main, shop_other = uuid4(), uuid4()
                db.execute(
                    """INSERT INTO business.organizations
                    (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
                    (organization, "R5 M04", app_id, tenant),
                )
                for shop, external in ((shop_main, SHOP_KEY), (shop_other, "shop-b")):
                    db.execute(
                        """INSERT INTO business.shops
                        (id,organization_id,adapter_kind,external_shop_key,timezone,currency,
                         config_ref,environment)
                        VALUES (%s,%s,'mock',%s,'Asia/Taipei','CNY','r5_agent_fixture','test')""",
                        (shop, organization, external),
                    )
                created = {
                    "operator": _user(
                        db, organization, shop_main, app_id, tenant, "operator", ["operator"]
                    ),
                    "approver": _user(
                        db, organization, shop_main, app_id, tenant, "approver", ["approver"]
                    ),
                    "other": _user(
                        db, organization, shop_other, app_id, tenant, "other", ["operator"]
                    ),
                    "stranger": _user(
                        db, organization, None, app_id, tenant, "stranger", ["operator"]
                    ),
                }
            owned = Owned(owner, organization, shop_main, shop_other, config)
            for key, (login, password, principal) in created.items():
                token, csrf, session_actor = _login(config, login, password)
                owned.users[key] = User(login, password, token, csrf, session_actor, principal)
            yield owned
        finally:
            with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
                admin.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
                )


__all__ = [
    "AllowIdentity",
    "GOLDEN",
    "COMMERCE",
    "ORIGIN",
    "Owned",
    "PATH",
    "SESSION",
    "SHOP_KEY",
    "User",
    "agent_config",
    "headers",
    "owned_database",
    "signed_window_grant",
    "turn",
]
