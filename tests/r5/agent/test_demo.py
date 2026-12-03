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


def test_first_choice_capture_is_sanitized() -> None:
    import json as jsonlib

    from commerceops.application.commerce.readonly_inquiry_contracts import Final
    from commerceops.application.r5.agent.contracts import ToolRequest, parse_agent_choice

    skus = [f"shop-a/sku-{index:03d}" for index in range(30)]
    raw = jsonlib.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "c1",
                "name": "get_inventory_position",
                "args": {"skus": skus},
            },
        },
        separators=(",", ":"),
    )
    choice = parse_agent_choice(raw)
    assert isinstance(choice, ToolRequest)
    first = r5_agent_demo._first_choice(choice)

    assert set(first) == {"kind", "tool", "args_sha256", "args_preview"}
    assert first["kind"] == "tool_request"
    assert first["tool"] == "get_inventory_position"
    assert len(first["args_sha256"]) == 64
    assert len(first["args_preview"]["skus"]) == 20
    rendered = jsonlib.dumps(first, ensure_ascii=False)
    assert "r5.read_profit" not in rendered and "commerce.read_" not in rendered
    assert raw not in rendered  # 原始模型文本不进入输出

    final = r5_agent_demo._first_choice(
        Final(kind="final", intent="unsupported", evidence_refs=(), claims=())
    )
    assert final == {"kind": "final"}
