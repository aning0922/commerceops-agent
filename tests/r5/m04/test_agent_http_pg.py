"""M-04 ASGI 门禁：会话/CSRF/Origin/店铺授权、offline complete、模型端口 503、只读。

使用自有 PostgreSQL 与新会话；模型固定离线 stub，零真实 provider 请求。
"""

from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from commerceops.adapters.model_explanation.tool_ledger import U01_WINDOW_START
from commerceops.entrypoints.api import create_app
from commerceops.entrypoints.r5_http import install_r5
from commerceops.infrastructure.r5_agent_runtime import R5AgentRuntime
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.r5.m04 import support

pytestmark = pytest.mark.integration

CONTRACT_FIELDS = {
    "schema_version",
    "server_time",
    "trace_id",
    "status",
    "run_id",
    "model_calls",
    "tool_calls",
    "scanned_rows",
    "evidence_mode",
    "traces",
    "claims",
    "evidence_refs",
    "budget",
    "stop_reason",
    "observer_error",
}


def _post(client: TestClient, user: support.User | None, **overrides: object) -> Any:
    return client.post(support.PATH, json=support.turn(**overrides), headers=support.headers(user))


def test_m04_g1_offline_turn_complete_across_two_domains() -> None:
    with support.owned_database() as owned:
        user = owned.users["operator"]
        response = _post(owned.signed_in("operator"), user)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == CONTRACT_FIELDS
        assert body["status"] == "complete"
        assert body["evidence_mode"] == "offline_stub"
        assert body["tool_calls"] >= 2
        domains = {trace["domain"] for trace in body["traces"]}
        assert {"inventory", "orders"} <= domains
        assert body["claims"] and all(claim["refs"] for claim in body["claims"])
        refs = {ref for claim in body["claims"] for ref in claim["refs"]}
        assert refs == set(body["evidence_refs"])
        assert body["budget"]["model_calls_limit"] == 3
        assert body["budget"]["tool_calls_limit"] == 4
        assert set(body["budget"]) == {"model_calls_limit", "tool_calls_limit", "elapsed_ms"}
        assert body["stop_reason"] is None and body["observer_error"] is None
        assert body["server_time"] and body["run_id"] and body["trace_id"]


def test_m04_g1_explicit_skus_turn_complete() -> None:
    with support.owned_database() as owned:
        user = owned.users["operator"]
        response = _post(owned.signed_in("operator"), user, skus=["sku/shop-a/100/p"])
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["status"] == "complete"
        assert body["tool_calls"] >= 2
        assert body["claims"]


def test_m04_g2_session_origin_csrf_and_shop_authorization() -> None:
    with support.owned_database() as owned:
        operator = owned.users["operator"]
        anonymous = owned.client()
        missing = anonymous.post(support.PATH, json=support.turn(), headers=support.headers(None))
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "SESSION_INVALID"

        no_csrf = owned.signed_in().post(
            support.PATH, json=support.turn(), headers={"Origin": support.ORIGIN}
        )
        assert no_csrf.status_code == 403
        assert no_csrf.json()["error"]["code"] == "CSRF_INVALID"

        wrong_origin = owned.signed_in().post(
            support.PATH,
            json=support.turn(),
            headers={"Origin": "https://untrusted.invalid", "X-CSRF-Token": operator.csrf},
        )
        assert wrong_origin.status_code == 403
        assert wrong_origin.json()["error"]["code"] == "ORIGIN_DENIED"

        no_grant = _post(owned.signed_in("other"), owned.users["other"])
        assert no_grant.status_code == 403
        assert no_grant.json()["error"]["code"] == "ACCESS_DENIED"

        unknown_shop = _post(owned.signed_in("operator"), operator, shop_key="shop-c")
        assert unknown_shop.status_code == 404
        assert unknown_shop.json()["error"]["code"] == "RESOURCE_NOT_FOUND"

        boundary_denied = _post(owned.signed_in("stranger"), owned.users["stranger"])
        assert boundary_denied.status_code == 403
        assert boundary_denied.json()["error"]["code"] == "ACCESS_DENIED"


def test_m04_g2_invalid_request_is_422() -> None:
    with support.owned_database() as owned:
        user = owned.users["operator"]
        client = owned.signed_in("operator")
        extra = client.post(
            support.PATH,
            json={**support.turn(), "unexpected": True},
            headers=support.headers(user),
        )
        assert extra.status_code == 422
        assert extra.json()["error"]["code"] == "INVALID_REQUEST"
        bad_period = _post(client, user, period_from="2026-11-01", period_to="2026-10-01")
        assert bad_period.status_code == 422
        duplicate = _post(client, user, skus=["sku/shop-a/100/p", "sku/shop-a/100/p"])
        assert duplicate.status_code == 422


def test_m04_g3_route_without_runtime_config_is_model_not_enabled() -> None:
    with support.owned_database() as owned:
        app = create_app(web_config=owned.config, r5_actions_enabled=True)
        client = TestClient(app, base_url=support.ORIGIN)
        user = owned.users["operator"]
        client.cookies.set(support.SESSION, user.token)
        response = _post(client, user)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "MODEL_NOT_ENABLED"
        assert "status" not in response.json()


def test_m04_g3_live_not_configured_is_model_not_enabled() -> None:
    with support.owned_database() as owned:
        user = owned.users["operator"]
        client = owned.signed_in("operator", agent=support.agent_config(model_mode="live"))
        response = _post(client, user)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "MODEL_NOT_ENABLED"
        assert "status" not in response.json()


def test_m04_g3_live_window_not_active_is_model_not_enabled_without_key_read(
    tmp_path: Path,
) -> None:
    grant = support.signed_window_grant(tmp_path)
    key = tmp_path / "never-read-key"
    config = support.agent_config(
        model_mode="live",
        grant=grant,
        key_file=key,
        pricing=tmp_path / "pricing.json",
        ledger=tmp_path / "ledger.json",
    )
    with support.owned_database() as owned:
        app = FastAPI()
        install_r5(
            app,
            owned.config,
            agent=R5AgentRuntime(config, clock=lambda: U01_WINDOW_START - timedelta(hours=1)),
        )
        client = TestClient(app, base_url=support.ORIGIN)
        user = owned.users["operator"]
        client.cookies.set(support.SESSION, user.token)
        response = _post(client, user)
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "MODEL_NOT_ENABLED"
        assert "status" not in response.json()
        assert not key.exists()


def test_m04_g4_turn_does_not_write_business_tables() -> None:
    with support.owned_database() as owned:
        before = owned.business_counts()
        response = _post(owned.signed_in("operator"), owned.users["operator"])
        assert response.status_code == 200
        assert owned.business_counts() == before
