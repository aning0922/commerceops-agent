"""P2-R6：A3 专用预检与 live 入口闸门（不触网、不读 key）。"""

import json
import os
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from commerceops.adapters.model_explanation.tool_ledger import (
    PRICING_VERSION,
    TOOLS_PROMPT_VERSION,
    U01_BUDGET_USD,
    U01_MAX_CALLS,
    U01_STAGE_BUDGET_USD,
    PreflightReport,
    U01ConfigMismatch,
    load_grant,
    load_pricing,
    preflight,
)
from commerceops.application.r5.agent.contracts import MODEL_TOOL_NAMES

from scripts import r5_agent_demo
from tests.r5.agent import g5_support

pytestmark = pytest.mark.offline
BEFORE = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
INSIDE = datetime(2026, 12, 2, 15, 45, tzinfo=UTC)
AFTER = datetime(2026, 12, 2, 16, 45, tzinfo=UTC)


class _FakeDatetime:
    fixed: datetime = BEFORE

    @staticmethod
    def now(tz: object = None) -> datetime:
        if tz is None:
            return _FakeDatetime.fixed.replace(tzinfo=None)
        return _FakeDatetime.fixed.astimezone(tz)  # type: ignore[arg-type]


def _checks(report: PreflightReport) -> dict[str, tuple[bool, str]]:
    return {check.name: (check.ok, check.detail) for check in report.checks}


def test_preflight_ok_before_window(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json")
    report = preflight(g5_support.grant(), key, ledger, pricing, now=BEFORE)

    assert report.ok and report.window == "NOT_OPEN"
    checks = _checks(report)
    assert checks["grant"] == (True, "CONFIG")
    assert checks["tools"] == (True, "TOOL_SET")
    assert checks["prompt_version"] == (True, "PROMPT")
    assert checks["ledger"] == (True, "STATE")
    assert checks["key_permissions"] == (True, "MODE")


def test_preflight_window_status_bounds(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json")
    grant = g5_support.grant()
    assert preflight(grant, key, ledger, pricing, now=INSIDE).window == "ACTIVE"
    assert preflight(grant, key, ledger, pricing, now=AFTER).window == "EXPIRED"


def test_preflight_rejects_bad_key_mode_and_symlink(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json")
    loose = g5_support.key_file(tmp_path / "loose.key", mode=0o644)
    report = preflight(g5_support.grant(), loose, ledger, pricing, now=BEFORE)
    assert not report.ok and _checks(report)["key_permissions"] == (False, "MODE")

    target = g5_support.key_file(tmp_path / "target.key")
    link = tmp_path / "link.key"
    os.symlink(target, link)
    report = preflight(g5_support.grant(), link, ledger, pricing, now=BEFORE)
    assert not report.ok and _checks(report)["key_file"] == (False, "SYMLINK")


def test_preflight_rejects_exhausted_ledger(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    ledger.reserve_sync(g5_support.request(cost="0.11"))
    key = g5_support.key_file(tmp_path / "u01.key")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json")
    report = preflight(g5_support.grant(), key, ledger, pricing, now=BEFORE)
    assert not report.ok and _checks(report)["ledger"] == (False, "STATE")


def test_preflight_flags_wrong_grant_configuration(tmp_path: Path) -> None:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json")
    wrong = replace(g5_support.grant(), tools=("get_product_identity",))
    report = preflight(wrong, key, ledger, pricing, now=BEFORE)
    assert not report.ok and _checks(report)["tools"] == (False, "TOOL_SET")


def test_script_preflight_requires_grant_and_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert r5_agent_demo.main(["--preflight"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "NOT_RUN" and payload["reason"] == "U01_GRANT_REQUIRED"


def test_script_preflight_ready(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: Any
) -> None:
    monkeypatch.setattr(r5_agent_demo, "datetime", _FakeDatetime)
    grant = g5_support.grant_json(tmp_path / "grant.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json")
    ledger = tmp_path / "ledger.json"
    code = r5_agent_demo.main(
        [
            "--preflight",
            "--grant",
            str(grant),
            "--key-file",
            str(key),
            "--pricing",
            str(pricing),
            "--ledger",
            str(ledger),
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "READY" and payload["window"] == "NOT_OPEN"
    assert payload["key_read"] is False and payload["actual_provider_requests"] == 0
    checks = {row["name"]: row["ok"] for row in payload["checks"]}
    assert checks["pricing_file"] and checks["pricing_schema"] and checks["pricing_permissions"]


def test_script_preflight_requires_pricing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: Any
) -> None:
    monkeypatch.setattr(r5_agent_demo, "datetime", _FakeDatetime)
    grant = g5_support.grant_json(tmp_path / "grant.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    code = r5_agent_demo.main(
        [
            "--preflight",
            "--grant",
            str(grant),
            "--key-file",
            str(key),
            "--ledger",
            str(tmp_path / "ledger.json"),
        ]
    )
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "NOT_RUN" and payload["reason"] == "U01_PRICING_REQUIRED"


def test_script_preflight_invalid_pricing_is_not_ready(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: Any
) -> None:
    monkeypatch.setattr(r5_agent_demo, "datetime", _FakeDatetime)
    grant = g5_support.grant_json(tmp_path / "grant.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    pricing = g5_support.pricing_json(tmp_path / "pricing.json", version="other-version")
    code = r5_agent_demo.main(
        [
            "--preflight",
            "--grant",
            str(grant),
            "--key-file",
            str(key),
            "--pricing",
            str(pricing),
            "--ledger",
            str(tmp_path / "ledger.json"),
        ]
    )
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "NOT_READY"
    checks = {row["name"]: row["ok"] for row in payload["checks"]}
    assert checks["pricing_schema"] is False


def test_script_live_without_grant_is_not_run(capsys: pytest.CaptureFixture[str]) -> None:
    assert r5_agent_demo.main(["--live"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "NOT_RUN" and payload["reason"] == "U01_NOT_EFFECTIVE"


def test_script_live_before_window_reads_no_key_or_ledger(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: Any
) -> None:
    monkeypatch.setattr(r5_agent_demo, "datetime", _FakeDatetime)
    monkeypatch.setattr(_FakeDatetime, "fixed", BEFORE, raising=False)
    grant = g5_support.grant_json(tmp_path / "grant.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    ledger = tmp_path / "ledger.json"
    code = r5_agent_demo.main(
        ["--live", "--grant", str(grant), "--key-file", str(key), "--ledger", str(ledger)]
    )
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["reason"] == "U01_WINDOW_NOT_OPEN"
    assert not ledger.exists()


@pytest.mark.parametrize("variant", ["no_pricing", "bad_key_mode"])
def test_script_live_inside_window_stops_before_provider(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: Any,
    variant: str,
) -> None:
    monkeypatch.setattr(r5_agent_demo, "datetime", _FakeDatetime)
    monkeypatch.setattr(_FakeDatetime, "fixed", INSIDE, raising=False)
    grant = g5_support.grant_json(tmp_path / "grant.json")
    mode = 0o600 if variant == "no_pricing" else 0o644
    key = g5_support.key_file(tmp_path / "u01.key", mode=mode)
    ledger = tmp_path / "ledger.json"
    arguments = ["--live", "--grant", str(grant), "--key-file", str(key), "--ledger", str(ledger)]
    if variant == "bad_key_mode":
        pricing = g5_support.pricing_json(tmp_path / "pricing.json")
        arguments += ["--pricing", str(pricing)]
    code = r5_agent_demo.main(arguments)
    assert code == 2
    payload = json.loads(capsys.readouterr().out)
    if variant == "no_pricing":
        assert payload["reason"] == "PRICING_REQUIRED"
    else:
        # key 权限不符 → 预检失败；绝不构造适配器或发请求。
        assert payload["reason"] == "PREFLIGHT_FAILED"
        assert payload["detail"] == "预检未通过；未读取 key、未发起请求"


def test_grant_script_json_matches_signed_constants(tmp_path: Path) -> None:
    path = g5_support.grant_json(tmp_path / "grant.json")
    loaded = json.loads(path.read_text())
    assert loaded["max_calls"] == U01_MAX_CALLS
    assert loaded["budget_usd"] == str(U01_BUDGET_USD)
    assert loaded["stage_budget_usd"] == str(U01_STAGE_BUDGET_USD)
    assert tuple(loaded["tools"]) == MODEL_TOOL_NAMES
    assert loaded["prompt_version"] == TOOLS_PROMPT_VERSION
    grant = load_grant(path)
    assert grant.tools == MODEL_TOOL_NAMES and grant.prompt_version == TOOLS_PROMPT_VERSION


PRICING_DEFAULTS = {
    "version": PRICING_VERSION,
    "input_per_million": "0.30",
    "output_per_million": "1.20",
}


def _preflight_with_pricing(tmp_path: Path, pricing: Path) -> PreflightReport:
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    key = g5_support.key_file(tmp_path / "u01.key")
    return preflight(g5_support.grant(), key, ledger, pricing, now=BEFORE)


def test_preflight_missing_pricing_is_not_ready(tmp_path: Path) -> None:
    report = _preflight_with_pricing(tmp_path, tmp_path / "absent.json")
    assert not report.ok and _checks(report)["pricing_file"] == (False, "MISSING")


def test_preflight_pricing_symlink_and_mode(tmp_path: Path) -> None:
    target = g5_support.pricing_json(tmp_path / "target.json")
    link = tmp_path / "link.json"
    os.symlink(target, link)
    assert _checks(_preflight_with_pricing(tmp_path, link))["pricing_file"] == (
        False,
        "SYMLINK",
    )

    loose = tmp_path / "loose.json"
    loose.write_text(json.dumps(PRICING_DEFAULTS))
    os.chmod(loose, 0o644)
    report = _preflight_with_pricing(tmp_path, loose)
    assert not report.ok
    assert _checks(report)["pricing_permissions"] == (False, "MODE")


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"extra": 1}, "PRICING_FIELDS"),
        ({"version": "ds-v41-peak-20261009"}, "PRICING_VERSION_MISMATCH"),
        ({"input_per_million": "-0.30"}, "PRICING_AMOUNT"),
        ({"output_per_million": "0"}, "PRICING_AMOUNT"),
        ({"input_per_million": "NaN"}, "PRICING_AMOUNT"),
        ({"output_per_million": "Infinity"}, "PRICING_AMOUNT"),
    ],
)
def test_load_pricing_rejects_invalid_files(
    tmp_path: Path, overrides: dict[str, object], code: str
) -> None:
    path = tmp_path / "pricing.json"
    values = {**PRICING_DEFAULTS, **overrides}
    path.write_text(json.dumps(values))
    os.chmod(path, 0o600)
    with pytest.raises(U01ConfigMismatch, match=code):
        load_pricing(path)

    report = _preflight_with_pricing(tmp_path, path)
    assert not report.ok
    assert _checks(report)["pricing_schema"] == (False, code)
