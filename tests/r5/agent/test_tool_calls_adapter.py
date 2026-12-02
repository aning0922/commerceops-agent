"""A3 模型端口：离线 MockTransport 解析路径；live 仅 U-01 窗口；不读 key、不触网。"""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from commerceops.adapters.model_explanation.tool_calls import (
    ToolCallModelAdapter,
    build_tool_messages,
)
from commerceops.adapters.model_explanation.tool_ledger import (
    TOOLS_PROMPT_VERSION,
    U01_BUDGET_USD,
    U01_MAX_CALLS,
    U01_STAGE_BUDGET_USD,
    U01_WINDOW_END,
    U01_WINDOW_START,
    U01Grant,
    U01NotEffective,
)
from commerceops.application.r5.agent.contracts import (
    MODEL_TOOL_NAMES,
    ModelPortError,
    ToolRequest,
    canonical_call,
    parse_agent_choice,
)
from pydantic import SecretStr

from tests.r5.agent import g5_support, support
from tests.test_model_explanation import PRICE, Counter, LedgerStub, envelope

pytestmark = pytest.mark.offline
CALL = json.dumps(
    {
        "kind": "call_tool",
        "intent": "readonly_inquiry",
        "based_on": [],
        "call": {
            "tool_call_id": "t1",
            "name": "get_profit_breakdown",
            "args": {
                "shop_key": "shop-b",
                "period_from": "2026-10-01",
                "period_to": "2026-10-31",
                "skus": [],
            },
        },
    },
    separators=(",", ":"),
)


def _handler(content: str, sink: list[dict[str, Any]]) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        sink.append(json.loads(request.content))
        return httpx.Response(200, json=envelope(content))

    return handle


def _adapter(
    handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any
) -> ToolCallModelAdapter:
    values: dict[str, Any] = {
        "api_key": SecretStr("test"),
        "catalog": support.default_tools().model_catalog(),
        "token_counter": Counter(),
        "admission": LedgerStub(),
        "pricing": PRICE,
        "offline_transport": httpx.MockTransport(handler),
    }
    values.update(kwargs)
    return ToolCallModelAdapter(**values)


def test_offline_probe_returns_strict_json_channel() -> None:
    bodies: list[dict[str, Any]] = []
    adapter = _adapter(_handler(CALL, bodies))
    raw = asyncio.run(adapter.choose(support.context(), ()))

    assert adapter.evidence_mode == "offline_stub"
    assert raw == CALL
    choice = parse_agent_choice(raw)
    assert isinstance(choice, ToolRequest)
    assert choice.call.name == "get_profit_breakdown"
    assert canonical_call(choice.call).name == "r5.read_profit"
    assert choice.based_on == ()
    assert bodies == [
        {
            "model": "deepseek-flash",
            "messages": [
                {"role": "system", "content": bodies[0]["messages"][0]["content"]},
                {
                    "role": "user",
                    "content": bodies[0]["messages"][1]["content"],
                },
            ],
            "thinking": {"type": "disabled"},
            "stream": False,
            "response_format": {"type": "json_object"},
            "max_tokens": 2048,
        }
    ]
    user = json.loads(bodies[0]["messages"][1]["content"])
    assert user["context"]["shop_key"] == "shop-a"
    assert tuple(tool["name"] for tool in user["tools"]) == MODEL_TOOL_NAMES
    assert "reports.read" not in {tool["name"] for tool in user["tools"]}
    assert "get_source_health" not in {tool["name"] for tool in user["tools"]}
    assert user["results"] == []
    # 目录里的工具效果只允许只读类。
    assert {tool["effect"] for tool in user["tools"]} == {"read"}


def _grant() -> U01Grant:
    return U01Grant(
        window_id="u01-g5-test",
        starts_at=U01_WINDOW_START,
        ends_at=U01_WINDOW_END,
        max_calls=U01_MAX_CALLS,
        budget_usd=U01_BUDGET_USD,
        stage_budget_usd=U01_STAGE_BUDGET_USD,
        tools=MODEL_TOOL_NAMES,
        prompt_version=TOOLS_PROMPT_VERSION,
    )


def test_live_construction_requires_effective_u01_window() -> None:
    with pytest.raises(U01NotEffective):
        _adapter(_handler(CALL, []), offline_transport=None)
    # 签单窗口之外的 grant（时钟在窗口前/后）在构造时即拒绝，与真实日期无关。
    outside = lambda: datetime(2026, 12, 2, 15, 45, tzinfo=UTC)  # noqa: E731
    with pytest.raises(U01NotEffective):
        _adapter(_handler(CALL, []), offline_transport=None, grant=_grant(), clock=outside)


def test_live_grant_expiry_mid_run_is_refused_before_network(tmp_path: Path) -> None:
    moments = [datetime(2026, 12, 2, 14, 30, tzinfo=UTC)]
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    adapter = _adapter(
        _handler(CALL, []),
        offline_transport=None,
        grant=_grant(),
        admission=ledger,
        ledger=ledger,
        clock=lambda: moments[0],
    )
    assert adapter.evidence_mode == "actual_provider"
    moments[0] = datetime(2026, 12, 2, 15, 30, tzinfo=UTC)
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "U01_NOT_EFFECTIVE"


def test_budget_denied_maps_to_model_budget_denied() -> None:
    adapter = _adapter(_handler(CALL, []), admission=LedgerStub(allow=False))
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "MODEL_BUDGET_DENIED"


def test_live_requires_g5_ledger_as_admission(tmp_path: Path) -> None:
    inside = lambda: datetime(2026, 12, 2, 14, 30, tzinfo=UTC)  # noqa: E731
    with pytest.raises(ValueError, match="LEDGER_REQUIRED"):
        _adapter(
            _handler(CALL, []),
            offline_transport=None,
            grant=_grant(),
            admission=LedgerStub(),
            ledger=None,
            clock=inside,
        )
    ledger = g5_support.ledger(tmp_path / "ledger.json")
    with pytest.raises(ValueError, match="LEDGER_REQUIRED"):
        _adapter(
            _handler(CALL, []),
            offline_transport=None,
            grant=_grant(),
            admission=LedgerStub(),
            ledger=ledger,
            clock=inside,
        )
    adapter = _adapter(
        _handler(CALL, []),
        offline_transport=None,
        grant=_grant(),
        admission=ledger,
        ledger=ledger,
        clock=inside,
    )
    assert adapter.evidence_mode == "actual_provider"


def test_output_limit_is_inclusive_at_2048() -> None:
    """A3-O1：2048 输出可接受；2049 仍按 OUTPUT_BUDGET 拒绝为 MODEL_INVALID。"""

    at_limit = envelope(CALL)
    at_limit["usage"] = {"prompt_tokens": 100, "completion_tokens": 2048, "total_tokens": 2148}
    adapter = _adapter(lambda request: httpx.Response(200, json=at_limit))
    assert asyncio.run(adapter.choose(support.context(), ())) == CALL

    over = envelope(CALL)
    over["usage"] = {"prompt_tokens": 100, "completion_tokens": 2049, "total_tokens": 2149}
    adapter = _adapter(lambda request: httpx.Response(200, json=over))
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "MODEL_INVALID"


def test_provider_native_tool_calls_are_refused() -> None:
    body = envelope("x")
    body["choices"][0]["message"]["tool_calls"] = [{"id": "1"}]
    adapter = _adapter(lambda request: httpx.Response(200, json=body))
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "MODEL_INVALID"


def test_prompt_builder_is_deterministic_and_bounded() -> None:
    catalog = support.default_tools().catalog()
    first = build_tool_messages(support.context(), (), catalog)
    second = build_tool_messages(support.context(), (), catalog)
    assert first == second
    assert first[0].role == "system" and first[1].role == "user"
    assert len(first[1].content.encode()) <= 48_000


def test_duplicate_json_keys_are_rejected_by_loop_parser() -> None:
    raw = '{"kind":"final","kind":"final","intent":"unsupported","evidence_refs":[],"claims":[]}'
    with pytest.raises(ValueError, match="DUPLICATE_JSON_KEY"):
        parse_agent_choice(raw)
