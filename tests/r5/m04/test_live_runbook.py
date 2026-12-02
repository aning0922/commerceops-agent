"""M-04L 运行器：部署/窗口判定纯函数、证据形状、owned PG 全链与 uvicorn 负例。"""

import argparse
import hashlib
import json
import socket
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from commerceops.adapters.model_explanation.tool_ledger import U01_WINDOW_START
from commerceops.infrastructure.database import DatabaseSettings
from commerceops.infrastructure.r5_agent_config import R5AgentConfig
from fastapi.testclient import TestClient

from scripts import r5_m04_live_runbook as runbook
from tests.r5.m04 import support

FIXTURE_ARGS = {
    "fixture": runbook.FIXTURE,
    "golden": runbook.GOLDEN,
}


def _namespace(**overrides: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "mode": "offline_stub",
        "port": _free_port(),
        "runtime_dir": None,
        "evidence_dir": None,
        "start_pg": False,
        "keep_db": False,
        "keep_pg": False,
        "live_execute": False,
        "grant": None,
        "key_file": None,
        "pricing": None,
        "ledger": None,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _signed_grant(tmp_path: Path) -> Path:
    return support.signed_window_grant(tmp_path)


@pytest.mark.offline
def test_deployment_shape_for_stub_and_live(tmp_path: Path) -> None:
    stub = runbook.build_agent_deployment(model_mode="offline_stub", **FIXTURE_ARGS)
    assert stub["schema_version"] == "r5-agent-deployment-v1"
    assert stub["model_mode"] == "offline_stub"
    assert stub.get("grant") is None
    grant = _signed_grant(tmp_path)
    live = runbook.build_agent_deployment(
        model_mode="live",
        grant=grant,
        key_file=tmp_path / "key",
        pricing=tmp_path / "pricing.json",
        ledger=tmp_path / "ledger.json",
        **FIXTURE_ARGS,
    )
    assert live["model_mode"] == "live"
    assert live["grant"] == str(grant)
    with pytest.raises(runbook.RunbookError):
        runbook.build_agent_deployment(
            model_mode="live", grant=Path("relative.json"), **FIXTURE_ARGS
        )


@pytest.mark.offline
def test_live_decision_matrix(tmp_path: Path) -> None:
    grant = runbook.load_grant_or_none(_signed_grant(tmp_path))
    assert grant is not None
    before = U01_WINDOW_START - timedelta(hours=1)
    during = U01_WINDOW_START + timedelta(minutes=30)
    assert (
        runbook.live_decision(
            model_mode="offline_stub", grant=grant, now=during, live_execute=False
        )
        == "send"
    )
    assert (
        runbook.live_decision(model_mode="live", grant=None, now=during, live_execute=False)
        == "send"
    )
    assert (
        runbook.live_decision(model_mode="live", grant=grant, now=before, live_execute=False)
        == "send"
    )
    assert (
        runbook.live_decision(model_mode="live", grant=grant, now=during, live_execute=False)
        == "refused_active_window"
    )
    assert (
        runbook.live_decision(model_mode="live", grant=grant, now=during, live_execute=True)
        == "send"
    )


def _agent_body() -> dict[str, Any]:
    return {
        "status": "complete",
        "evidence_mode": "offline_stub",
        "traces": [
            {"domain": "inventory", "tool_call_id": "c1"},
            {"domain": "orders", "tool_call_id": "c2"},
        ],
        "claims": [{"kind": "fact", "refs": ["a" * 64]}, {"kind": "fact", "refs": ["b" * 64]}],
        "evidence_refs": ["a" * 64, "b" * 64],
    }


@pytest.mark.offline
def test_agent_assertions_cover_gate_shape() -> None:
    assert all(runbook.agent_assertions(_agent_body()).values())
    failed = runbook.agent_assertions({"status": "tool_denied", "traces": [], "claims": []})
    assert failed["complete"] is False
    assert failed["two_tools"] is False
    assert failed["two_domains"] is False
    assert failed["claims_with_refs"] is False


@pytest.mark.offline
def test_agent_assertions_two_domains_accepts_any_pair_but_not_one() -> None:
    def body(*domains: str) -> dict[str, Any]:
        return {
            "status": "complete",
            "evidence_mode": "offline_stub",
            "traces": [{"domain": domain} for domain in domains],
            "claims": [{"kind": "fact", "refs": ["a" * 64]}],
            "evidence_refs": ["a" * 64],
        }

    assert runbook.agent_assertions(body("inventory", "orders"))["two_domains"] is True
    assert runbook.agent_assertions(body("profit", "inventory"))["two_domains"] is True
    assert runbook.agent_assertions(body("inventory"))["two_domains"] is False
    assert runbook.agent_assertions(body())["two_domains"] is False
    assert runbook.agent_assertions(body("inventory", "inventory"))["two_domains"] is False


@pytest.mark.offline
def test_evidence_payload_is_bounded_and_secret_free(tmp_path: Path) -> None:
    body = _agent_body() | {
        "run_id": "r",
        "model_calls": 3,
        "tool_calls": 2,
        "scanned_rows": 4,
        "budget": {"model_calls_limit": 3, "tool_calls_limit": 4, "elapsed_ms": 5},
        "stop_reason": None,
        "observer_error": None,
    }
    evidence = runbook.evidence_payload(
        mode="offline_stub",
        decision="send",
        http_status=200,
        body=body,
        request_body={
            "shop_key": runbook.SHOP_KEY,
            "question": runbook.QUESTION,
            "period_from": runbook.PERIOD_FROM,
            "period_to": runbook.PERIOD_TO,
        },
        window_status=None,
        provider=runbook.provider_evidence(
            mode="offline_stub",
            decision="send",
            window_status=None,
            http_status=200,
            body=body,
            ledger_before=None,
            ledger_after=None,
        ),
        started_at=datetime.now(UTC).isoformat(),
        finished_at=datetime.now(UTC).isoformat(),
    )
    assert evidence["schema_version"] == runbook.EVIDENCE_SCHEMA
    assert evidence["assertions"] and all(evidence["assertions"].values())
    assert evidence["provider"] == {
        "actual_provider_requests": 0,
        "actual_provider_requests_source": "offline_stub",
        "key_read": False,
        "read_flag_source": "offline_stub",
        "not_captured": [],
    }
    text = json.dumps(evidence)
    assert runbook.QUESTION not in text
    assert "X-CSRF-Token" not in text
    assert evidence["request"]["question_sha256"] == (
        hashlib.sha256(runbook.QUESTION.encode()).hexdigest()
    )


def _fake_ledger(tmp_path: Path, calls: int) -> Path:
    path = tmp_path / f"ledger-{calls}.json"
    path.write_text(json.dumps({"calls": [{"index": i} for i in range(calls)]}))
    return path


@pytest.mark.offline
def test_ledger_calls_snapshot_is_read_only_and_tolerant(tmp_path: Path) -> None:
    assert runbook.ledger_calls(None) is None
    assert runbook.ledger_calls(tmp_path / "missing.json") is None
    broken = tmp_path / "broken.json"
    broken.write_text("{}")
    assert runbook.ledger_calls(broken) is None
    assert runbook.ledger_calls(_fake_ledger(tmp_path, 3)) == 3


@pytest.mark.offline
def test_provider_evidence_offline_and_no_request_are_zero_false() -> None:
    offline = runbook.provider_evidence(
        mode="offline_stub",
        decision="send",
        window_status=None,
        http_status=200,
        body=_agent_body(),
        ledger_before=None,
        ledger_after=None,
    )
    assert offline["actual_provider_requests"] == 0
    assert offline["key_read"] is False
    assert offline["not_captured"] == []
    refused = runbook.provider_evidence(
        mode="live",
        decision="refused_active_window",
        window_status="ACTIVE",
        http_status=0,
        body={},
        ledger_before=None,
        ledger_after=None,
    )
    assert refused["actual_provider_requests"] == 0
    assert refused["key_read"] is False
    inactive = runbook.provider_evidence(
        mode="live",
        decision="send",
        window_status="EXPIRED",
        http_status=503,
        body={"error": {"code": "MODEL_NOT_ENABLED"}},
        ledger_before=None,
        ledger_after=None,
    )
    assert inactive["actual_provider_requests"] == 0
    assert inactive["key_read"] is False


@pytest.mark.offline
def test_provider_evidence_live_active_complete_uses_ledger_delta() -> None:
    body = _agent_body() | {"evidence_mode": "actual_provider", "model_calls": 2}
    provider = runbook.provider_evidence(
        mode="live",
        decision="send",
        window_status="ACTIVE",
        http_status=200,
        body=body,
        ledger_before=1,
        ledger_after=3,
    )
    assert provider["actual_provider_requests"] == 2
    assert provider["actual_provider_requests_source"] == "ledger_calls_delta"
    assert provider["key_read"] is True
    assert provider["not_captured"] == []


@pytest.mark.offline
def test_provider_evidence_live_active_mismatch_is_not_captured() -> None:
    body = _agent_body() | {"evidence_mode": "actual_provider", "model_calls": 3}
    provider = runbook.provider_evidence(
        mode="live",
        decision="send",
        window_status="ACTIVE",
        http_status=200,
        body=body,
        ledger_before=1,
        ledger_after=3,
    )
    assert provider["actual_provider_requests"] is None
    assert provider["actual_provider_requests_source"] == "ledger_vs_model_calls_mismatch"
    assert "actual_provider_requests" in provider["not_captured"]
    assert provider["key_read"] is True


@pytest.mark.offline
def test_provider_evidence_live_active_model_not_enabled_keeps_key_unknown() -> None:
    provider = runbook.provider_evidence(
        mode="live",
        decision="send",
        window_status="ACTIVE",
        http_status=503,
        body={"error": {"code": "MODEL_NOT_ENABLED"}},
        ledger_before=4,
        ledger_after=4,
    )
    assert provider["actual_provider_requests"] == 0
    assert provider["key_read"] is None
    assert provider["not_captured"] == ["key_read"]


@pytest.mark.offline
def test_provider_evidence_live_active_without_ledger_falls_back_honestly() -> None:
    complete = _agent_body() | {"evidence_mode": "actual_provider", "model_calls": 1}
    provider = runbook.provider_evidence(
        mode="live",
        decision="send",
        window_status="ACTIVE",
        http_status=200,
        body=complete,
        ledger_before=None,
        ledger_after=None,
    )
    assert provider["actual_provider_requests"] == 1
    assert provider["actual_provider_requests_source"] == "response.model_calls"
    failed = _agent_body() | {"evidence_mode": "actual_provider", "status": "timeout"}
    provider = runbook.provider_evidence(
        mode="live",
        decision="send",
        window_status="ACTIVE",
        http_status=200,
        body=failed,
        ledger_before=None,
        ledger_after=None,
    )
    assert provider["actual_provider_requests"] is None
    assert "actual_provider_requests" in provider["not_captured"]


@pytest.mark.offline
def test_uvicorn_env_clears_unrelated_configs(tmp_path: Path) -> None:
    settings = DatabaseSettings(
        host="127.0.0.1",
        name="db",
        user="u",
        password_file=tmp_path / "pass",
    )
    env = runbook.uvicorn_env(
        web_path=tmp_path / "web.json",
        agent_path=tmp_path / "agent.json",
        settings=settings,
        port=34211,
    )
    assert env["COMMERCEOPS_R5_ACTIONS_ENABLED"] == "true"
    assert env["COMMERCEOPS_R5_AGENT_CONFIG_FILE"].endswith("agent.json")
    assert "COMMERCEOPS_M3_INQUIRY_CONFIG_FILE" not in env


@pytest.mark.integration
def test_owned_pg_full_chain_via_testclient(tmp_path: Path) -> None:
    base = DatabaseSettings()
    origin = "http://127.0.0.1:34211"
    harness = runbook.prepare_harness(base, tmp_path, origin)
    try:
        app = runbook_uuid_app(harness)
        client = TestClient(app, base_url=origin)
        client.cookies.set(runbook.SESSION_COOKIE, harness.token)
        response = client.post(
            runbook.TURNS_PATH,
            json={
                "shop_key": runbook.SHOP_KEY,
                "question": runbook.QUESTION,
                "period_from": runbook.PERIOD_FROM,
                "period_to": runbook.PERIOD_TO,
            },
            headers={"Origin": origin, "X-CSRF-Token": harness.csrf},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert all(runbook.agent_assertions(body).values())
        evidence = runbook.evidence_payload(
            mode="offline_stub",
            decision="send",
            http_status=200,
            body=body,
            request_body={
                "shop_key": runbook.SHOP_KEY,
                "question": runbook.QUESTION,
                "period_from": runbook.PERIOD_FROM,
                "period_to": runbook.PERIOD_TO,
            },
            window_status=None,
            provider=runbook.provider_evidence(
                mode="offline_stub",
                decision="send",
                window_status=None,
                http_status=200,
                body=body,
                ledger_before=None,
                ledger_after=None,
            ),
            started_at=datetime.now(UTC).isoformat(),
            finished_at=datetime.now(UTC).isoformat(),
        )
        assert all(evidence["assertions"].values())
    finally:
        runbook.drop_database(base, harness.owner)


def runbook_uuid_app(harness: runbook.Harness) -> Any:
    from commerceops.entrypoints.api import create_app

    return create_app(
        web_config=harness.config,
        r5_actions_enabled=True,
        r5_agent_config=R5AgentConfig(
            enabled=True,
            fixture_directory=runbook.FIXTURE,
            golden_directory=runbook.GOLDEN,
        ),
    )


@pytest.mark.integration
def test_runner_end_to_end_stub_then_live_negative(tmp_path: Path) -> None:
    stub_args = _namespace(runtime_dir=str(tmp_path / "rt"), evidence_dir=str(tmp_path / "ev"))
    assert runbook.run(stub_args) == 0
    files = sorted((tmp_path / "ev").glob("m04l-*-offline_stub.json"))
    assert len(files) == 1
    evidence = json.loads(files[0].read_text())
    assert evidence["http"]["status"] == 200
    assert all(evidence["assertions"].values())
    live_args = _namespace(
        mode="live",
        runtime_dir=str(tmp_path / "rt"),
        evidence_dir=str(tmp_path / "ev"),
    )
    assert runbook.run(live_args) == 0
    live_files = sorted((tmp_path / "ev").glob("m04l-*-live.json"))
    assert len(live_files) == 1
    live = json.loads(live_files[0].read_text())
    assert live["http"]["status"] == 503
    assert live["error"]["code"] == "MODEL_NOT_ENABLED"
    assert live["provider"]["actual_provider_requests"] == 0
