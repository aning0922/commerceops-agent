"""批次4：有界解析容忍（纯 JSON / 单层 json 围栏）与解析失败诊断。"""

import asyncio
import json
from collections.abc import Callable
from typing import Any, Literal

import pytest
from commerceops.application.r5.agent.contracts import (
    ParseFailure,
    ToolRequest,
    parse_agent_choice,
)
from commerceops.application.r5.agent.loop import CONTRACT_LIMITS, run_turn
from commerceops.application.r5.agent.stub import OfflineStubChooser

from scripts import r5_agent_demo
from tests.r5.agent import support

pytestmark = pytest.mark.offline
PAYLOAD = json.dumps(
    {
        "kind": "call_tool",
        "intent": "readonly_inquiry",
        "based_on": [],
        "call": {
            "tool_call_id": "c1",
            "name": "get_inventory_position",
            "args": {"skus": ["sku/shop-a/100/p"]},
        },
    },
    separators=(",", ":"),
)
FENCED = "```json\n" + PAYLOAD + "\n```"


class _Scripted:
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

    def __init__(self, payload: str) -> None:
        self.payload = payload

    async def choose(self, context: Any, results: Any) -> str:
        return self.payload


def _run(
    chooser: Any,
    *,
    diagnostics: Callable[[ParseFailure], None] | None = None,
) -> Any:
    return asyncio.run(
        run_turn(
            support.context(),
            chooser,
            support.AllowIdentity(),
            support.default_tools(),
            run_id=support.RUN_ID,
            limits=CONTRACT_LIMITS,
            diagnostics=diagnostics,
        )
    )


@pytest.mark.parametrize(
    ("raw", "accepted"),
    [
        (PAYLOAD, True),
        ("  \n" + PAYLOAD + "\n  ", True),
        (FENCED, True),
        ("说明：\n```json\n" + PAYLOAD + "\n```", False),
        ("```json\n" + PAYLOAD + "\n```\n```json\n" + PAYLOAD + "\n```", False),
        ("```python\n" + PAYLOAD + "\n```", False),
        ("```json\n" + PAYLOAD, False),
        (PAYLOAD + "\n```", False),
    ],
)
def test_parse_matrix(raw: str, accepted: bool) -> None:
    if accepted:
        choice = parse_agent_choice(raw)
        assert isinstance(choice, ToolRequest)
        assert choice.call.name == "get_inventory_position"
    else:
        with pytest.raises(ValueError):
            parse_agent_choice(raw)


def test_fenced_duplicate_keys_still_rejected() -> None:
    duplicate = (
        '{"kind":"final","kind":"final","intent":"unsupported","evidence_refs":[],"claims":[]}'
    )
    with pytest.raises(ValueError, match="DUPLICATE_JSON_KEY"):
        parse_agent_choice("```json\n" + duplicate + "\n```")


def test_diagnostics_receive_bounded_excerpt_and_error() -> None:
    failures: list[ParseFailure] = []
    outcome = _run(_Scripted("not a json at all"), diagnostics=failures.append)

    assert outcome.status == "invalid_response"
    assert outcome.stop_reason == "invalid_response.parse"
    assert len(failures) == 1
    assert failures[0].excerpt == "not a json at all"
    assert "JSONDecodeError" in failures[0].error

    long_raw = "x" * 3000
    failures.clear()
    outcome = _run(_Scripted(long_raw), diagnostics=failures.append)
    assert outcome.stop_reason == "invalid_response.parse"
    assert len(failures[0].excerpt) == 2048


def test_diagnostics_not_called_on_success() -> None:
    seen: list[ParseFailure] = []
    outcome = _run(OfflineStubChooser("cross_domain"), diagnostics=seen.append)

    assert outcome.status == "complete"
    assert seen == []


def test_diagnostics_error_is_isolated() -> None:
    def boom(failure: ParseFailure) -> None:
        raise RuntimeError("diagnostics boom")

    outcome = _run(_Scripted("not json"), diagnostics=boom)

    assert outcome.status == "invalid_response"
    assert outcome.stop_reason == "invalid_response.parse"
    assert outcome.observer_error == "CALLBACK_ERROR"


def test_demo_outputs_parse_failure_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert r5_agent_demo.main(["--scenario", "cross-domain"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["parse_failure"] is None


def test_failure_payload_mapping() -> None:
    payload = r5_agent_demo._failure_payload(ParseFailure(excerpt="ex", error="err"))
    assert payload == {"excerpt": "ex", "error": "err"}
