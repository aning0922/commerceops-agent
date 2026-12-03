"""A4-Gate0 real PG: R5 HTTP boundary reuses session/Origin/CSRF/principal/shop (401/403)."""

import secrets
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import psycopg
import pytest
from commerceops.application.replenishment.security import password_hash
from commerceops.entrypoints.api import create_app
from commerceops.entrypoints.database import migrate
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import SessionStore
from fastapi.testclient import TestClient
from psycopg import sql

pytestmark = pytest.mark.integration

ORIGIN = "http://127.0.0.1"
PATH = "/api/v5/r5/actions/context"
SESSION = "commerceops_session"


@dataclass
class Fixture:
    owner: DatabaseSettings
    organization: UUID
    shop: UUID
    config: WebConfig
    login: str
    password: str
    token: str
    csrf: str


@pytest.fixture
def fixture() -> Iterator[Fixture]:
    base = DatabaseSettings()
    name = "r5_http_" + uuid4().hex
    owner = base.model_copy(update={"name": name})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            migrate(owner)
            organization, shop = uuid4(), uuid4()
            app_id, tenant = str(uuid4()), str(uuid4())
            login = "r5-" + uuid4().hex[:12]
            password = secrets.token_urlsafe(24)
            with connect(owner) as db:
                db.execute(
                    """INSERT INTO business.organizations
                    (id,name,feishu_app_id,feishu_tenant_key) VALUES (%s,%s,%s,%s)""",
                    (organization, "R5 A4 HTTP fixture", app_id, tenant),
                )
                db.execute(
                    """INSERT INTO business.shops
                    (id,organization_id,adapter_kind,external_shop_key,timezone,
                     currency,config_ref,environment)
                    VALUES (%s,%s,'mock',%s,'Asia/Taipei','TWD','r5_fixture','test')""",
                    (shop, organization, str(uuid4())),
                )
                _principal(db, organization, shop, app_id, tenant, login, password, ["operator"])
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
            token, data = sessions.login(bootstrap, login, password, "127.0.0.1")
            yield Fixture(
                owner, organization, shop, config, login, password, token, data["csrf_token"]
            )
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
    roles: list[str],
) -> UUID:
    principal = uuid4()
    identity = uuid4()
    db.execute(
        """INSERT INTO business.principals
        (id,organization_id,display_name,roles) VALUES (%s,%s,'R5 user',%s)""",
        (principal, organization, roles),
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
    return principal


def _client(fixture: Fixture) -> TestClient:
    return TestClient(
        create_app(web_config=fixture.config, r5_actions_enabled=True), base_url=ORIGIN
    )


def _get(client: TestClient, token: str | None, origin: str = ORIGIN) -> Any:
    if token:
        client.cookies.set(SESSION, token)
    return client.get(PATH, headers={"Origin": origin})


def test_missing_session_is_401(fixture: Fixture) -> None:
    response = _get(_client(fixture), None)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_INVALID"


def test_untrusted_origin_is_403(fixture: Fixture) -> None:
    response = _get(_client(fixture), fixture.token, origin="https://evil.example")

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ORIGIN_DENIED"


def test_context_returns_current_principal_and_shops(fixture: Fixture) -> None:
    response = _get(_client(fixture), fixture.token)

    assert response.status_code == 200
    body = response.json()
    assert body["schema_version"] == "r5-action-v1"
    assert body["principal"]["organization_id"] == str(fixture.organization)
    assert body["shops"] == [
        {
            "shop_id": str(fixture.shop),
            "role": "operator",
            "timezone": "Asia/Taipei",
            "currency": "TWD",
        }
    ]


def test_post_requires_csrf(fixture: Fixture) -> None:
    client = _client(fixture)
    client.cookies.set(SESSION, fixture.token)
    response = client.post(PATH, headers={"Origin": ORIGIN})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "CSRF_INVALID"


def test_post_requires_trusted_origin(fixture: Fixture) -> None:
    client = _client(fixture)
    client.cookies.set(SESSION, fixture.token)
    response = client.post(
        PATH,
        headers={"Origin": "https://evil.example", "X-CSRF-Token": fixture.csrf},
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ORIGIN_DENIED"


def test_role_without_operator_or_approver_is_403(fixture: Fixture) -> None:
    login = "admin-" + uuid4().hex[:10]
    password = secrets.token_urlsafe(24)
    with connect(fixture.owner) as db:
        organization = db.execute(
            "SELECT feishu_app_id,feishu_tenant_key FROM business.organizations WHERE id=%s",
            (fixture.organization,),
        ).fetchone()
        assert organization is not None
        _principal(
            db,
            fixture.organization,
            fixture.shop,
            organization["feishu_app_id"],
            organization["feishu_tenant_key"],
            login,
            password,
            ["admin"],
        )
    sessions = SessionStore(fixture.config)
    bootstrap, _ = sessions.bootstrap(None)
    assert bootstrap is not None
    token, _ = sessions.login(bootstrap, login, password, "127.0.0.1")

    response = _get(_client(fixture), token)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "ACCESS_DENIED"


def test_revoked_session_is_401(fixture: Fixture) -> None:
    with connect(fixture.owner) as db:
        db.execute(
            "UPDATE business.web_sessions SET revoked_at=clock_timestamp() WHERE token_hash="
            "(SELECT token_hash FROM business.web_sessions ORDER BY created_at DESC LIMIT 1)"
        )
    response = _get(_client(fixture), fixture.token)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "SESSION_INVALID"
