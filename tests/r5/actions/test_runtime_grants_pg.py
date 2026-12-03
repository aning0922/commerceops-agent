"""P1-01：fresh 初始化顺序与 commerceops_app 运行角色全链/HTTP 负例。"""

import asyncio
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from commerceops.application.r5 import actions as dto
from commerceops.entrypoints.api import create_app
from commerceops.entrypoints.database import grant_runtime, migrate, setup_checkpointer
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.r5_actions import R5ActionsStore
from commerceops.infrastructure.web_config import WebConfig
from commerceops.infrastructure.web_sessions import SessionStore
from fastapi.testclient import TestClient
from psycopg import sql

from tests.r5.actions import support

pytestmark = pytest.mark.integration


@dataclass
class Provisioned:
    owner: DatabaseSettings
    app: DatabaseSettings
    config: WebConfig
    organization: UUID
    shop: UUID
    creator: support.User
    peer: support.User
    bootstrap_token: str


@contextmanager
def provisioned(tmp_path: Path) -> Iterator[Provisioned]:
    base = DatabaseSettings()
    name = "r5_a4_grant_" + uuid4().hex
    runtime = tmp_path / "app-pass"
    runtime.write_text(secrets.token_urlsafe(32))
    runtime.chmod(0o600)
    owner = base.model_copy(update={"name": name, "runtime_password_file": runtime})
    with psycopg.connect(**base.kwargs(), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            # 文档化 fresh 顺序：migrate → setup-checkpointer → grant-runtime。
            migrate(owner)
            asyncio.run(setup_checkpointer(owner))
            grant_runtime(owner)
            app = owner.model_copy(update={"user": "commerceops_app", "password_file": runtime})
            with connect(owner) as db:
                organization, app_id, tenant, shop = support._organization(db, "R5 grant")
                creator = support._user(
                    db, organization, shop, app_id, tenant, "creator", ["operator"]
                )
                peer = support._user(db, organization, shop, app_id, tenant, "peer", ["operator"])
            config = WebConfig(
                app,
                secrets.token_bytes(32),
                secrets.token_bytes(32),
                (support.ORIGIN,),
                transport_mode="local_http",
            )
            sessions = SessionStore(config)
            bootstrap_token, _ = sessions.bootstrap(None)
            assert bootstrap_token is not None
            users: dict[str, support.User] = {}
            for key, (login, password, principal) in {
                "creator": creator,
                "peer": peer,
            }.items():
                token, csrf, actor = support._login(config, login, password)
                users[key] = support.User(login, password, token, csrf, actor, principal)
            yield Provisioned(
                owner,
                app,
                config,
                organization,
                shop,
                users["creator"],
                users["peer"],
                bootstrap_token,
            )
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


def _count(owner: DatabaseSettings, table: str) -> int:
    with connect(owner) as db:
        row = db.execute(
            sql.SQL("SELECT count(*) AS n FROM business.{}").format(sql.Identifier(table))
        ).fetchone()
    assert row is not None
    return int(row["n"])


def test_fresh_bootstrap_app_role_create_confirm_item(tmp_path: Path) -> None:
    with provisioned(tmp_path) as f:
        store = R5ActionsStore(f.app)
        draft = store.create_draft(
            f.creator.actor,
            dto.CreateDraftRequest(
                shop_id=f.shop,
                title="运行角色全链",
                reason="fresh bootstrap grant 验证",
                facts_hash=support.FACTS,
                plan_version=1,
                payload=dto.ActionPayload(
                    item=dto.DraftItem(
                        sku_key="shop-a/sku-a1", stock_pool_key="pool-grant", quantity=5
                    )
                ),
                source_refs=(),
            ),
        )
        receipt = store.confirm(
            f.creator.actor,
            dto.ConfirmRequest(
                draft_id=draft.draft_id,
                request_key=uuid4(),
                expected_facts_hash=support.FACTS,
                expected_version=1,
                decision="confirm",
                reason=None,
            ),
        )
        assert receipt.task_id and receipt.item_id and receipt.execution_id
        assert _count(f.owner, "replenishment_items") == 1
        assert _count(f.owner, "executions") == 1
        assert _count(f.owner, "r5_action_evidence") == 1
        assert _count(f.owner, "r5_action_confirmations") == 1


def _client(f: Provisioned) -> TestClient:
    return TestClient(
        create_app(web_config=f.config, r5_actions_enabled=True),
        base_url=support.ORIGIN,
    )


def _headers(user: support.User) -> dict[str, str]:
    return {"Origin": support.ORIGIN, "X-CSRF-Token": user.csrf}


def test_app_role_http_auth_negatives_and_cross_principal(tmp_path: Path) -> None:
    with provisioned(tmp_path) as f:
        client = _client(f)
        missing = client.get("/api/v5/r5/actions/context", headers={"Origin": support.ORIGIN})
        assert missing.status_code == 401
        client.cookies.set(support.SESSION, f.creator.token)
        ok = client.get("/api/v5/r5/actions/context", headers={"Origin": support.ORIGIN})
        assert ok.status_code == 200
        anonymous_client = _client(f)
        anonymous_client.cookies.set(support.SESSION, f.bootstrap_token)
        anonymous = anonymous_client.get(
            "/api/v5/r5/actions/context", headers={"Origin": support.ORIGIN}
        )
        assert anonymous.status_code == 401
        create = client.post(
            "/api/v5/r5/actions/drafts",
            json={
                "schema_version": "r5-action-draft-v1",
                "shop_id": str(f.shop),
                "title": "HTTP 负例",
                "reason": "app 角色负例",
                "facts_hash": support.FACTS,
                "plan_version": 1,
                "payload": {
                    "schema_version": "r5-action-draft-v1",
                    "item": {
                        "sku_key": "shop-a/sku-a1",
                        "stock_pool_key": "pool-http",
                        "quantity": 2,
                    },
                },
                "source_refs": [],
            },
            headers=_headers(f.creator),
        )
        assert create.status_code == 200, create.text
        draft_id = create.json()["draft"]["draft_id"]
        confirm_path = f"/api/v5/r5/actions/drafts/{draft_id}/confirm"
        body = {
            "schema_version": "r5-action-draft-v1",
            "draft_id": draft_id,
            "request_key": str(uuid4()),
            "expected_facts_hash": support.FACTS,
            "expected_version": 1,
            "decision": "confirm",
        }
        invalid_path = client.post(
            "/api/v5/r5/actions/drafts/not-a-uuid/confirm",
            json=body,
            headers=_headers(f.creator),
        )
        assert invalid_path.status_code == 404
        assert invalid_path.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
        wrong_csrf = client.post(
            confirm_path,
            json=body,
            headers={"Origin": support.ORIGIN, "X-CSRF-Token": "x" * 43},
        )
        assert wrong_csrf.status_code == 403
        assert wrong_csrf.json()["error"]["code"] == "CSRF_INVALID"
        no_origin = client.post(confirm_path, json=body, headers={"X-CSRF-Token": f.creator.csrf})
        assert no_origin.status_code == 403
        assert no_origin.json()["error"]["code"] == "ORIGIN_DENIED"
        peer_client = _client(f)
        peer_client.cookies.set(support.SESSION, f.peer.token)
        cross = peer_client.post(confirm_path, json=body, headers=_headers(f.peer))
        assert cross.status_code == 404
        assert cross.json()["error"]["code"] == "RESOURCE_NOT_FOUND"
        accepted = client.post(confirm_path, json=body, headers=_headers(f.creator))
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()["receipt"]["item_id"]
