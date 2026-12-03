"""A3 安全边界：服务端逐次复核权限；依据引用不合法即停。"""

import asyncio
import json
from datetime import date
from typing import Literal

import pytest
from commerceops.application.r5.agent.contracts import (
    AgentCall,
    AgentChoicePort,
    AgentContext,
    AgentIdentityPort,
    AgentOutcome,
    ToolSummary,
)
from commerceops.application.r5.agent.loop import run_turn
from commerceops.application.r5.agent.stub import OfflineStubChooser

from tests.r5.agent import support

pytestmark = pytest.mark.offline


def run_with(chooser: AgentChoicePort, identity: AgentIdentityPort) -> AgentOutcome:
    return asyncio.run(
        run_turn(
            support.context(),
            chooser,
            identity,
            support.single_tool("shop-b", 1),
            run_id=support.RUN_ID,
        )
    )


class CountingIdentity:
    """前 allow 次调用放行、之后拒绝；用于验证逐次复核而非一次登录。"""

    def __init__(self, allow: int) -> None:
        self.allow = allow
        self.seen = 0

    async def authorize(self, context: AgentContext, call: AgentCall | None) -> bool:
        self.seen += 1
        return self.seen <= self.allow

    async def permits(self, context: AgentContext, permission: str) -> bool:
        return True


class OffScriptChooser:
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

    def __init__(self, raw: str) -> None:
        self.raw = raw

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        return self.raw


def test_tool_level_denial_stops_before_execution() -> None:
    identity = support.AllowIdentity(deny=frozenset({"c2"}))
    outcome = support.run(OfflineStubChooser("cross_domain"), identity=identity)

    assert outcome.status == "access_denied"
    assert outcome.tool_calls == 1
    assert "c2" in identity.calls


def test_revocation_after_read_is_rechecked_before_next_turn() -> None:
    # 登录与预执行放行（2 次），读取后的复核被拒：结果不得进入下一轮。
    identity = CountingIdentity(allow=2)
    outcome = support.run(OfflineStubChooser("cross_domain"), identity=identity)

    assert outcome.status == "access_denied"
    assert outcome.tool_calls == 0
    assert outcome.results == ()
    assert identity.seen == 3


def test_unknown_based_on_reference_is_rejected() -> None:
    raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": ["missing"],
            "call": {
                "tool_call_id": "x1",
                "name": "commerce.read_inventory",
                "args": {"skus": list(support.COMMERCE_SKUS)},
            },
        }
    )
    outcome = support.run(OffScriptChooser(raw))

    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0


def test_unknown_tool_name_is_denied() -> None:
    raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {"tool_call_id": "x1", "name": "tasks.confirm", "args": {}},
        }
    )
    outcome = support.run(OffScriptChooser(raw))

    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0


def test_profit_period_outside_context_is_rejected() -> None:
    """P1-02：模型请求超出上下文期间 → 停止，不得 complete。"""

    raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "x1",
                "name": "r5.read_profit",
                "args": {
                    "shop_key": "shop-a",
                    "period_from": "2020-01-01",
                    "period_to": "2026-12-31",
                    "skus": [],
                },
            },
        }
    )
    outcome = support.run(
        OffScriptChooser(raw),
        registry=support.profit_registry(support.profit_source("shop-a"), 2),
    )

    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0
    assert outcome.results == ()


def test_profit_period_span_over_30_days_is_rejected() -> None:
    raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "x1",
                "name": "r5.read_profit",
                "args": {
                    "shop_key": "shop-a",
                    "period_from": "2026-01-01",
                    "period_to": "2026-03-31",
                    "skus": [],
                },
            },
        }
    )
    wide = support.context().model_copy(
        update={"period_from": date(2026, 1, 1), "period_to": date(2026, 3, 31)}
    )
    outcome = support.run(
        OffScriptChooser(raw),
        registry=support.profit_registry(support.profit_source("shop-a"), 2),
        agent_context=wide,
    )

    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0


def test_internal_only_tool_is_not_model_visible() -> None:
    # reports.read 仅内部保留：模型输出该名 → 严格解析失败，不执行。
    raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {"tool_call_id": "x1", "name": "reports.read", "args": {"report_id": "r-1"}},
        }
    )
    outcome = run_with(OffScriptChooser(raw), support.AllowIdentity())

    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0


def test_visible_tool_missing_from_registry_is_denied() -> None:
    # 可见名合法但注册表未绑定该工具（仅利润）：tool_denied，不执行。
    raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "x1",
                "name": "get_inventory_position",
                "args": {"skus": list(support.COMMERCE_SKUS)},
            },
        }
    )
    outcome = run_with(OffScriptChooser(raw), support.AllowIdentity())

    assert outcome.status == "tool_denied"
    assert outcome.tool_calls == 0
