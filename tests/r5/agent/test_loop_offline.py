"""A3-G1：离线 stub 两次工具调用、跨两域，第二次依据第一次结果。"""

from datetime import timedelta

import pytest
from commerceops.application.commerce.readonly_inquiry_contracts import ReadResult, Window
from commerceops.application.r5.agent.contracts import AgentResult, ProfitResult
from commerceops.application.r5.agent.stub import OfflineStubChooser

from tests.r5.agent import support

pytestmark = pytest.mark.offline
THREE_DOMAINS = {"profit", "orders", "inventory"}


def test_cross_domain_inventory_then_orders_depends_on_first_result() -> None:
    outcome = support.run(OfflineStubChooser("cross_domain"))

    assert outcome.status == "complete"
    assert outcome.model_calls == 3
    assert outcome.tool_calls == 2
    assert outcome.scanned_rows == 8
    domains = [trace.domain for trace in outcome.traces]
    assert domains == ["inventory", "orders"]
    assert len(set(domains) & THREE_DOMAINS) >= 2
    first, second = outcome.traces
    assert first.tool_call_id == "c1" and first.based_on == ()
    assert second.tool_call_id == "c2" and second.based_on == ("c1",)
    assert len(first.args_hash) == len(second.args_hash) == 64

    inventory = outcome.results[0]
    orders = outcome.results[1]
    assert isinstance(inventory, ReadResult) and isinstance(orders, ReadResult)
    # 第二次调用的参数由第一次结果决定：SKU 与以 as_of 为终点的 7 天窗口。
    order_skus = orders.sku_keys
    inventory_skus = inventory.sku_keys
    expected_skus = support.COMMERCE_SKUS
    assert order_skus == inventory_skus == expected_skus
    observed = inventory.as_of
    windows = orders.windows
    assert windows == (Window(start=observed - timedelta(days=7), end=observed),)

    stock = {
        fact.sku_key: fact.value for fact in inventory.facts if fact.metric == "available_stock"
    }
    assert stock == {"sku/shop-a/100/p": "12", "sku/shop-a/101/p": "3"}
    sold = {fact.sku_key: fact.value for fact in orders.facts if fact.metric == "sold_units"}
    assert sold == {"sku/shop-a/100/p": "4", "sku/shop-a/101/p": "2"}

    assert len(outcome.evidence_refs) == 2
    assert {ref for claim in outcome.claims for ref in claim.refs} == set(outcome.evidence_refs)
    assert [(entry.kind, entry.count) for entry in outcome.provenance_summary] == [
        ("synthetic", 10)
    ]
    assert outcome.budget.model_calls_limit == 3
    assert outcome.budget.tool_calls_limit == 4
    assert outcome.budget.elapsed_ms >= 0


def test_cross_domain_result_serializes_as_agent_result() -> None:
    result = support.result(support.run(OfflineStubChooser("cross_domain")))

    assert isinstance(result, AgentResult)
    assert result.status == "complete"
    assert result.turn_id == 1
    assert result.workflow_version == "r5-agent-v1"
    assert result.evidence_mode == "offline_stub"
    assert result.run_id == support.RUN_ID
    assert len(result.traces) == result.tool_calls == 2
    assert {trace.tool_call_id for trace in result.results} == {"c1", "c2"}
    assert result.profit_results == ()
    restored = AgentResult.model_validate_json(result.model_dump_json())
    assert restored == result


def test_mixed_registries_profit_then_inventory_cross_domains() -> None:
    """P2-01：同一轮内跨 R5 利润与 M3 commerce 注册表。"""

    outcome = support.run(OfflineStubChooser("mixed"))

    assert outcome.status == "complete"
    assert outcome.model_calls == 3
    assert outcome.tool_calls == 2
    domains = [trace.domain for trace in outcome.traces]
    assert domains == ["profit", "inventory"]
    assert outcome.traces[0].based_on == ()
    assert outcome.traces[1].based_on == ("m1",)
    names = [trace.name for trace in outcome.traces]
    assert names == ["r5.read_profit", "commerce.read_inventory"]
    profit, inventory = outcome.results
    assert isinstance(profit, ProfitResult) and isinstance(inventory, ReadResult)
    assert profit.shop_key == "shop-a"
    assert {fact.metric: fact.value for fact in profit.facts}["known_subtotal"] == "3500"
    stock = {
        fact.sku_key: fact.value for fact in inventory.facts if fact.metric == "available_stock"
    }
    assert stock == {"sku/shop-a/100/p": "12", "sku/shop-a/101/p": "3"}
    assert len(outcome.evidence_refs) == 2
    assert [(entry.kind, entry.count) for entry in outcome.provenance_summary] == [
        ("derived", 13),
        ("imported_synthetic", 4),
        ("synthetic", 4),
    ]
    result = support.result(outcome)
    assert result.profit_results == (profit,)
    assert len(result.results) == 1


def test_profit_single_domain_uses_r5_golden_facts() -> None:
    outcome = support.run(
        OfflineStubChooser("profit"),
        registry=support.single_tool("shop-b", 2),
        agent_context=support.context(shop_key="shop-b", initial_skus=()),
    )

    assert outcome.status == "complete"
    assert outcome.model_calls == 2
    assert outcome.tool_calls == 1
    assert [trace.domain for trace in outcome.traces] == ["profit"]
    assert outcome.traces[0].based_on == ()
    (profit,) = outcome.results
    assert isinstance(profit, ProfitResult)
    assert profit.shop_key == "shop-b"
    assert profit.complete
    assert profit.contribution is not None and profit.contribution.completeness == "COMPLETE"
    values = {fact.metric: fact.value for fact in profit.facts}
    assert values == {
        "net_sales": "840",
        "cogs": "500",
        "marketplace_fees": "30",
        "inbound_freight_allocated": "0",
        "contribution": "310",
        "known_subtotal": "310",
        "completeness": "COMPLETE",
    }
    assert profit.sku_keys == ("shop-b/sku-b1", "shop-b/sku-shared")
    assert profit.sku_labels == {
        "shop-b/sku-b1": "SKU-B1",
        "shop-b/sku-shared": "SKU-SHARED",
    }
    assert [(entry.kind, entry.count) for entry in outcome.provenance_summary] == [
        ("derived", 7),
        ("imported_synthetic", 3),
    ]

    result = support.result(outcome)
    assert result.profit_results == (profit,)
    assert result.results == ()
    assert result.workflow_version == "r5-agent-v1"
