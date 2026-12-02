"""P2-R4：U-01 §2/§3 模型可见工具集与 prompt 版本。"""

import asyncio
import json
from typing import Literal

import pytest
from commerceops.adapters.model_explanation.tool_calls import (
    SYSTEM_PROMPT,
    build_tool_messages,
)
from commerceops.adapters.model_explanation.tool_ledger import TOOLS_PROMPT_VERSION
from commerceops.application.r5.agent.contracts import (
    MODEL_TOOL_MAP,
    MODEL_TOOL_NAMES,
    AgentContext,
    ProfitArgs,
    ProfitCall,
    ProfitResult,
    ToolRequest,
    ToolSummary,
    canonical_call,
    parse_agent_choice,
    summarize,
)
from commerceops.application.r5.agent.stub import OfflineStubChooser
from commerceops.application.r5.tools import ProfitTool

from tests.r5.agent import support

pytestmark = pytest.mark.offline


def _payload(name: str, args: dict[str, object]) -> str:
    return json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {"tool_call_id": "t1", "name": name, "args": args},
        },
        separators=(",", ":"),
    )


def test_signed_tool_mapping_is_exact() -> None:
    assert TOOLS_PROMPT_VERSION == "r5-agent-tool-v7"
    assert MODEL_TOOL_MAP == {
        "get_product_identity": "commerce.read_products",
        "get_orders_summary": "commerce.read_orders",
        "get_inventory_position": "commerce.read_inventory",
        "get_profit_breakdown": "r5.read_profit",
    }
    assert MODEL_TOOL_NAMES == tuple(MODEL_TOOL_MAP)


def test_model_catalog_exposes_only_the_four_signed_tools() -> None:
    catalog = support.default_tools().model_catalog()
    assert tuple(entry.name for entry in catalog) == MODEL_TOOL_NAMES
    assert {entry.effect for entry in catalog} == {"read"}
    names = {entry.name for entry in catalog}
    assert "reports.read" not in names
    assert "get_source_health" not in names


@pytest.mark.parametrize(
    "name",
    ["commerce.read_products", "reports.read", "get_source_health", "tasks.confirm"],
)
def test_model_cannot_request_internal_or_unlisted_tools(name: str) -> None:
    with pytest.raises(ValueError):
        parse_agent_choice(_payload(name, {"query": "x"}))


def test_model_names_map_to_internal_execution_identity() -> None:
    raw = _payload(
        "get_profit_breakdown",
        {
            "shop_key": "shop-a",
            "period_from": "2026-10-01",
            "period_to": "2026-10-31",
            "skus": [],
        },
    )
    choice = parse_agent_choice(raw)
    assert isinstance(choice, ToolRequest)
    canonical = canonical_call(choice.call)
    assert canonical.name == "r5.read_profit"
    assert canonical.args.model_dump() == choice.call.args.model_dump()


def test_offline_stub_speaks_only_model_visible_names() -> None:
    chooser = OfflineStubChooser("mixed")
    first = parse_agent_choice(asyncio.run(chooser.choose(support.context(), ())))
    assert isinstance(first, ToolRequest)
    assert first.call.name in MODEL_TOOL_NAMES
    assert canonical_call(first.call).name == "r5.read_profit"

    profit = asyncio.run(
        ProfitTool(support.profit_source("shop-a")).read(
            support.context(), _profit_call(), deadline=10**12, rows_remaining=10_000
        )
    )
    assert isinstance(profit, ProfitResult)
    summary = summarize(profit, "get_profit_breakdown", "profit")
    second = parse_agent_choice(asyncio.run(chooser.choose(support.context(), (summary,))))
    assert isinstance(second, ToolRequest)
    assert second.call.name == "get_inventory_position"
    assert canonical_call(second.call).name == "commerce.read_inventory"


def _profit_call() -> ProfitCall:
    return ProfitCall(
        tool_call_id="m1",
        name="r5.read_profit",
        args=ProfitArgs(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
        ),
    )


class _RecordingChooser:
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

    def __init__(self) -> None:
        self.inner = OfflineStubChooser("mixed")
        self.seen: list[tuple[ToolSummary, ...]] = []

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        self.seen.append(tuple(results))
        return await self.inner.choose(context, results)


INTERNAL_NAMES = (
    "commerce.read_products",
    "commerce.read_orders",
    "commerce.read_inventory",
    "reports.read",
    "r5.read_profit",
)


def test_model_prompt_receives_only_visible_tool_names() -> None:
    """P1-01：进入模型 prompt 的 results[*].name 必须是 4 个可见名。"""

    recorder = _RecordingChooser()
    outcome = support.run(recorder)

    assert outcome.status == "complete"
    assert len(recorder.seen) == 3  # 两次调用 + 最终
    summaries = recorder.seen[1]
    assert summaries and all(summary.name in MODEL_TOOL_NAMES for summary in summaries)
    flat = {summary.name for turn in recorder.seen for summary in turn}
    assert flat <= set(MODEL_TOOL_NAMES)
    assert flat.isdisjoint(INTERNAL_NAMES)

    messages = build_tool_messages(
        support.context(), summaries, support.default_tools().model_catalog()
    )
    payload = messages[1].content
    data = json.loads(payload)
    assert {row["name"] for row in data["results"]} <= set(MODEL_TOOL_NAMES)
    for name in INTERNAL_NAMES:
        assert name not in payload


def test_system_prompt_states_contract_bounds() -> None:
    """A3-D3：提示词显式声明边界，且不放宽任何合同上限。"""

    assert "订单窗口跨度不得超过 30 天" in SYSTEM_PROMPT
    assert "SKU 总数不得超过 100" in SYSTEM_PROMPT
    assert "单轮最多 3 次模型决策、4 次工具调用、10000 扫描行" in SYSTEM_PROMPT
    assert "利润期间必须在上下文期间内且跨度不超过 30 天" in SYSTEM_PROMPT
    assert "datetime 必须带时区偏移（如 +00:00）" in SYSTEM_PROMPT
    assert "订单窗口必须在上下文 " in SYSTEM_PROMPT
    assert "所有窗口合计跨度 ≤30 天" in SYSTEM_PROMPT
    assert "SKU 使用上下文 initial_skus" in SYSTEM_PROMPT
    assert (
        "若问题涉及多个业务域（例如利润与库存），必须对每个涉及的域分别调用工具后再输出 final"
        in SYSTEM_PROMPT
    )
    assert "final 的 claims 需覆盖问题的每一部分；仅覆盖部分域时不得输出 final" in SYSTEM_PROMPT
    assert "所有时间参数必须落在 context 的 period_from–period_to 内" in SYSTEM_PROMPT
    assert "不要把“上月/本月”等相对说法解释为期间外的月份" in SYSTEM_PROMPT
    assert "`fact` claim 必须恰好 1 个 ref" in SYSTEM_PROMPT
    assert "`compare` claim 必须恰好 2 个 refs（同一 SKU 与指标、两个不同期间）" in SYSTEM_PROMPT
    assert "写成多条 `fact` claim（每条 1 个 ref）" in SYSTEM_PROMPT
    assert "每条 claim 的 refs 最多 2 条" not in SYSTEM_PROMPT
    assert "所有 claim 的 refs 并集必须等于 evidence_refs" in SYSTEM_PROMPT
    from commerceops.adapters.model_explanation.tool_ledger import TOOLS_PROMPT_VERSION

    assert TOOLS_PROMPT_VERSION == "r5-agent-tool-v7"


def test_default_scenario_question_is_period_explicit() -> None:
    """批 12：默认问题必须显式锚定期间，不得使用“上月/本月”等相对说法。"""

    question = support.context().question
    assert question == "分析 2026-10 期间的利润与库存状况"
    assert "上月" not in question and "本月" not in question
    assert "2026-10" in question
