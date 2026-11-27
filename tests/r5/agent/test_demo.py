"""A3 演示入口：离线确定性输出；live 在 U-01 生效前显式 NOT_RUN。"""

import json

import pytest

from scripts import r5_agent_demo

pytestmark = pytest.mark.offline


def test_cross_domain_demo_is_deterministic(capsys: pytest.CaptureFixture[str]) -> None:
    assert r5_agent_demo.main(["--scenario", "cross-domain"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert r5_agent_demo.main(["--scenario", "cross-domain"]) == 0
    second = json.loads(capsys.readouterr().out)

    # elapsed_ms 为真实测量值，不参与确定性比较。
    assert first["budget"].pop("elapsed_ms") >= 0
    assert second["budget"].pop("elapsed_ms") >= 0
    assert first == second
    assert first["status"] == "complete"
    assert first["domains"] == ["inventory", "orders"]
    assert first["model_calls"] == 3 and first["tool_calls"] == 2
    assert [step["based_on"] for step in first["trajectory"]] == [[], ["c1"]]
    assert first["budget"] == {"model_calls_limit": 3, "tool_calls_limit": 4}


def test_profit_demo_uses_r5_golden_facts(capsys: pytest.CaptureFixture[str]) -> None:
    assert r5_agent_demo.main(["--scenario", "profit"]) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["domains"] == ["profit"]
    assert report["status"] == "complete"
    values = {fact["metric"]: fact["value"] for fact in report["facts"]}
    assert values["contribution"] == "310"
    assert values["completeness"] == "COMPLETE"


def test_live_demo_refuses_without_u01(capsys: pytest.CaptureFixture[str]) -> None:
    assert r5_agent_demo.main(["--live"]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "NOT_RUN"
    assert report["reason"] == "U01_NOT_EFFECTIVE"
