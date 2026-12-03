"""P1/P2 回归：利润源空 SKU 全店口径、COMPLETE+头程、跨店与期间/时区/容量边界。"""

import asyncio
from dataclasses import replace
from datetime import date
from time import monotonic

import pytest
from commerceops.application.r5.agent.contracts import (
    AgentContext,
    ProfitArgs,
    ProfitCall,
    ProfitResult,
    summarize,
)
from commerceops.application.r5.agent.stub import OfflineStubChooser
from commerceops.application.r5.tools import ProfitTool, SyntheticProfitSource

from tests.r5.agent import support

pytestmark = pytest.mark.offline


def _read(
    source: SyntheticProfitSource, args: ProfitArgs, context: AgentContext | None = None
) -> ProfitResult:
    result = asyncio.run(
        ProfitTool(source).read(
            context or support.context(),
            ProfitCall(tool_call_id="t1", name="r5.read_profit", args=args),
            deadline=monotonic() + 5,
            rows_remaining=10_000,
        )
    )
    assert isinstance(result, ProfitResult)
    return result


def _args(shop_key: str = "shop-a", **overrides: object) -> ProfitArgs:
    values: dict[str, object] = {
        "shop_key": shop_key,
        "period_from": support.PERIOD_FROM,
        "period_to": support.PERIOD_TO,
        "skus": (),
    }
    values.update(overrides)
    return ProfitArgs(**values)  # type: ignore[arg-type]


def test_empty_skus_keeps_full_shop_freight_and_partial_totals() -> None:
    """P1-01/P2-02：空 SKU 集 = 全店口径，头程 600 不得被过滤为空。"""

    profit = _read(support.profit_source("shop-a"), _args())

    assert profit.complete
    assert profit.quality_flags == ("PARTIAL_CONTRIBUTION",)
    values = {fact.metric: fact.value for fact in profit.facts}
    assert values["net_sales"] == "4250"
    assert values["marketplace_fees"] == "150"
    assert values["inbound_freight_allocated"] == "600"
    assert values["known_subtotal"] == "3500"
    assert values["cogs"] is None and values["contribution"] is None
    assert values["completeness"] == "PARTIAL"
    assert profit.contribution is not None
    assert profit.contribution.unknown_components == ("cogs:shop-a/sku-a3",)
    assert {entry.kind: entry.count for entry in profit.contribution.provenance_summary} == {
        "allocated": 6,
        "imported_synthetic": 2,
        "settlement_row": 2,
    }
    assert [(entry.kind, entry.count) for entry in profit.provenance] == [
        ("derived", 13),
        ("imported_synthetic", 4),
    ]
    summary = summarize(profit, "get_profit_breakdown", "profit")
    assert summary.status == "partial"
    assert summary.quality_flags == ("PARTIAL_CONTRIBUTION",)


def test_complete_shop_with_freight_is_complete_and_ok() -> None:
    profit = _read(support.shop_a_complete_source(), _args())

    assert profit.complete
    assert profit.quality_flags == ()
    values = {fact.metric: fact.value for fact in profit.facts}
    assert values["cogs"] == "3630"
    assert values["inbound_freight_allocated"] == "600"
    assert values["contribution"] == "-130"
    assert values["known_subtotal"] == "-130"
    assert values["completeness"] == "COMPLETE"
    assert profit.contribution is not None and profit.contribution.completeness == "COMPLETE"
    assert summarize(profit, "get_profit_breakdown", "profit").status == "ok"


def test_skus_filter_still_restricts_lines_and_freight() -> None:
    profit = _read(support.shop_a_complete_source(), _args(skus=("shop-a/sku-a1", "shop-a/sku-a2")))

    assert profit.sku_keys == ("shop-a/sku-a1", "shop-a/sku-a2")
    values = {fact.metric: fact.value for fact in profit.facts}
    # 仅 a1/a2：净销售 3750、成本 3130、费用 150、头程 420（a3 分摊行进 residual）。
    assert values["net_sales"] == "3750"
    assert values["cogs"] == "3130"
    assert values["inbound_freight_allocated"] == "420"
    assert values["contribution"] == "50"


def test_cross_shop_call_is_rejected_before_reading() -> None:
    source = support.profit_source("shop-a")
    with pytest.raises(ValueError, match="SHOP_MISMATCH"):
        _read(source, _args(shop_key="shop-b"))

    outcome = support.run(
        OfflineStubChooser("profit"),
        registry=support.profit_registry(support.profit_source("shop-b"), 2),
        agent_context=support.context(),  # 上下文店 = shop-a
    )
    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0
    assert outcome.results == ()


def test_invalid_store_timezone_is_fixed_rejection() -> None:
    base = support.profit_source("shop-a").dataset
    with pytest.raises(ValueError, match="INVALID_TIMEZONE"):
        SyntheticProfitSource(replace(base, timezone="Not/AZone"))
    with pytest.raises(ValueError, match="LABEL_SHOP_MISMATCH"):
        SyntheticProfitSource(replace(base, labels={"shop-b/sku-b1": "SKU-B1"}))


def test_date_max_period_does_not_overflow() -> None:
    context = support.context().model_copy(update={"period_to": date.max})
    profit = _read(
        support.profit_source("shop-a"),
        _args(period_from=date(2026, 10, 1), period_to=date.max),
        context,
    )

    assert profit.complete
    assert profit.facts[0].period.end.year == 9999
