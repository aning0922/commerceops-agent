"""P2-R4：U-01 §2/§3 模型可见工具集与 prompt 版本。"""

import asyncio
import json

import pytest
from commerceops.adapters.model_explanation.tool_ledger import TOOLS_PROMPT_VERSION
from commerceops.application.r5.agent.contracts import (
    MODEL_TOOL_MAP,
    MODEL_TOOL_NAMES,
    ProfitArgs,
    ProfitCall,
    ProfitResult,
    ToolRequest,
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
    assert TOOLS_PROMPT_VERSION == "r5-agent-tool-v1"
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
    second = parse_agent_choice(
        asyncio.run(
            chooser.choose(support.context(), (summarize(profit, "r5.read_profit", "profit"),))
        )
    )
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
