"""P2-R5：U01Grant 绑定核验与 G5 原子预算台账。"""

import json
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from commerceops.adapters.model_explanation.tool_ledger import (
    G5Ledger,
    LedgerError,
    U01ConfigMismatch,
    load_grant,
)
from commerceops.application.model_explanation.contracts import Usage

from tests.r5.agent import g5_support

pytestmark = pytest.mark.offline
ENTRY_FIELDS = {
    "call_id",
    "timestamp_utc",
    "model",
    "prompt_version",
    "stage",
    "input_tokens",
    "output_tokens",
    "cost_estimate",
    "cumulative_calls",
    "cumulative_cost",
    "stop_required",
}


@pytest.mark.parametrize(
    "override",
    [
        {"max_calls": 59},
        {"budget_usd": Decimal("0.31")},
        {"stage_budget_usd": Decimal("0.11")},
        {"tools": ("get_product_identity",)},
        {"prompt_version": "r5-agent-tools-v1"},
    ],
)
def test_grant_rejects_unsiged_fields(override: dict[str, object]) -> None:
    with pytest.raises(U01ConfigMismatch):
        g5_support.grant(**override).validate()


def test_grant_rejects_shifted_window() -> None:
    with pytest.raises(U01ConfigMismatch):
        replace(
            g5_support.grant(), starts_at=g5_support.grant().starts_at + timedelta(minutes=1)
        ).validate()


def test_grant_json_round_trip_and_strict_fields(tmp_path: Path) -> None:
    path = g5_support.grant_json(tmp_path / "grant.json")
    grant = load_grant(path)
    assert grant.tools == g5_support.grant().tools
    assert grant.budget_usd == Decimal("0.30")

    bad = json.loads(path.read_text())
    bad["extra"] = True
    path.write_text(json.dumps(bad))
    with pytest.raises(U01ConfigMismatch, match="U01_GRANT_FIELDS"):
        load_grant(path)

    path.write_text(json.dumps({**{k: v for k, v in bad.items() if k != "extra"}}))
    data = json.loads(path.read_text())
    data["budget_usd"] = "0.31"
    path.write_text(json.dumps(data))
    with pytest.raises(U01ConfigMismatch, match="U01_BUDGET_MISMATCH"):
        load_grant(path)


def test_ledger_file_is_private_and_new(tmp_path: Path) -> None:
    path = tmp_path / "r5-g5-ledger.json"
    ledger = g5_support.ledger(path)
    assert ledger.state()["cumulative_calls"] == 0
    assert path.exists() and (path.stat().st_mode & 0o777) == 0o600


def test_reserve_and_settle_record_metadata_without_secrets(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    ledger = g5_support.ledger(path)
    request = g5_support.request()
    reservation = ledger.reserve_sync(request)
    assert reservation is not None and reservation.request_id == request.request_id

    state = ledger.state()
    (entry,) = state["calls"]
    assert set(entry) == ENTRY_FIELDS
    assert entry["call_id"] == request.request_id
    assert entry["model"] == "deepseek-flash"
    assert entry["prompt_version"] == "r5-agent-tool-v6"
    assert entry["input_tokens"] == 1000 and entry["output_tokens"] == 800
    assert entry["cost_estimate"] == "0.00336"
    assert entry["cumulative_calls"] == 1
    assert entry["stop_required"] is False

    ledger.settle(request.request_id, Usage(1000, 50, 1050), Decimal("0.0001"))
    state = ledger.state()
    (entry,) = state["calls"]
    assert entry["output_tokens"] == 50
    assert entry["cost_estimate"] == "0.0001"
    assert state["cumulative_cost"] == "0.0001"
    text = path.read_text()
    assert "Bearer" not in text and "test-key" not in text
    assert "只读电商分析代理" not in text


def test_call_limit_stops_at_sixty(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    for _ in range(60):
        assert ledger.reserve_sync(g5_support.request(cost="0.0001")) is not None
    state = ledger.state()
    assert len(state["calls"]) == 60
    assert state["stop_required"] is True
    assert ledger.reserve_sync(g5_support.request(cost="0.0001")) is None


def test_stage_budget_denies_and_stops(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    assert ledger.reserve_sync(g5_support.request(cost="0.11")) is None
    state = ledger.state()
    assert state["calls"] == [] and state["stop_required"] is True


def test_stage_budget_stops_at_ten_cents(tmp_path: Path) -> None:
    # 单 stage ≤0.10 先于总额 0.30 生效；达 0.10 即停止，不静默截断。
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    for _ in range(10):
        assert ledger.reserve_sync(g5_support.request(cost="0.01")) is not None
    state = ledger.state()
    assert Decimal(state["cumulative_cost"]) == Decimal("0.10")
    assert Decimal(state["cumulative_stage_cost"]) == Decimal("0.10")
    assert state["stop_required"] is True
    assert ledger.reserve_sync(g5_support.request(cost="0.01")) is None


def test_unknown_usage_records_null_and_stops(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    request = g5_support.request()
    assert ledger.reserve_sync(request) is not None
    ledger.settle(request.request_id, None, None)
    state = ledger.state()
    (entry,) = state["calls"]
    assert entry["output_tokens"] is None and entry["cost_estimate"] is None
    assert state["cumulative_cost"] is None
    assert state["stop_required"] is True
    assert ledger.reserve_sync(g5_support.request()) is None


def test_unknown_cost_request_records_null_and_stops(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    assert ledger.reserve_sync(g5_support.request(cost=None)) is None
    state = ledger.state()
    (entry,) = state["calls"]
    assert entry["cost_estimate"] is None and entry["stop_required"] is True
    assert state["stop_required"] is True


def test_settle_unknown_call_is_rejected(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    with pytest.raises(LedgerError, match="LEDGER_UNKNOWN_CALL"):
        ledger.settle("missing", None, None)


def test_tampered_ledger_fails_closed(tmp_path: Path) -> None:
    path = tmp_path / "ledger.json"
    ledger = g5_support.ledger(path)
    data = json.loads(path.read_text())
    data["window_id"] = "other-window"
    path.write_text(json.dumps(data))
    with pytest.raises(LedgerError, match="LEDGER_MISMATCH"):
        ledger.state()


def test_ledger_path_must_be_absolute() -> None:
    with pytest.raises(LedgerError, match="LEDGER_PATH_NOT_ABSOLUTE"):
        G5Ledger(Path("relative.json"), g5_support.grant())
