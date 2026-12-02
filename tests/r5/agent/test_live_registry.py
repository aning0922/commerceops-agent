"""批 7：live 演示注册表使用 COMPLETE 利润源 + M3↔R5 SKU 别名；默认路径不变。"""

import asyncio
import json
from time import monotonic

import pytest
from commerceops.application.r5.agent.contracts import ProfitArgs, ProfitCall, ProfitResult

from scripts import r5_agent_demo
from tests.r5.agent import support

pytestmark = pytest.mark.offline
WINDOW6_ARGS = ProfitArgs(
    shop_key="shop-a",
    period_from=support.PERIOD_FROM,
    period_to=support.PERIOD_TO,
    skus=("sku/shop-a/100/p", "sku/shop-a/101/p"),
)


def _read(registry: object, args: ProfitArgs) -> ProfitResult:
    binding = registry.get("r5.read_profit")  # type: ignore[attr-defined]
    assert binding is not None
    result = asyncio.run(
        binding.port.read(
            support.context(),
            ProfitCall(tool_call_id="t1", name="r5.read_profit", args=args),
            deadline=monotonic() + 5,
            rows_remaining=10_000,
        )
    )
    assert isinstance(result, ProfitResult)
    return result


def test_live_registry_profit_is_complete_for_window6_args() -> None:
    """窗口 6 的实际参数（shop-a/10 月/两个夹具 SKU）在 live 注册表返回 COMPLETE。"""

    profit = _read(support.live_tools(), WINDOW6_ARGS)

    assert profit.complete
    assert profit.quality_flags == ()
    assert profit.sku_keys == ("sku/shop-a/100/p", "sku/shop-a/101/p")
    assert profit.sku_labels == {
        "sku/shop-a/100/p": "SKU-A1",
        "sku/shop-a/101/p": "SKU-A2",
    }
    values = {fact.metric: fact.value for fact in profit.facts}
    assert values["net_sales"] == "3750"
    assert values["cogs"] == "3130"
    assert values["marketplace_fees"] == "150"
    assert values["inbound_freight_allocated"] == "420"
    assert values["contribution"] == "50"
    assert values["completeness"] == "COMPLETE"


def test_default_registry_keeps_partial_semantics() -> None:
    """默认注册表（非 live）不变：同参数仍 SKU_NOT_FOUND；无 SKU 查询仍 PARTIAL。"""

    unknown = _read(support.default_tools(), WINDOW6_ARGS)
    assert not unknown.complete
    assert unknown.quality_flags == ("SKU_NOT_FOUND",)

    partial = _read(
        support.default_tools(),
        ProfitArgs(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
        ),
    )
    assert partial.complete
    assert partial.quality_flags == ("PARTIAL_CONTRIBUTION",)
    assert partial.contribution is not None
    assert partial.contribution.completeness == "PARTIAL"


def test_offline_cross_domain_report_is_unchanged(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """离线 --scenario cross-domain 结果与批 7 之前逐字段一致。"""

    assert r5_agent_demo.main(["--scenario", "cross-domain"]) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["status"] == "complete"
    assert report["model_calls"] == 3
    assert report["tool_calls"] == 2
    assert report["scanned_rows"] == 8
    assert report["domains"] == ["inventory", "orders"]
    assert [step["based_on"] for step in report["trajectory"]] == [[], ["c1"]]
    assert [step["name"] for step in report["trajectory"]] == [
        "commerce.read_inventory",
        "commerce.read_orders",
    ]
    assert report["provenance_summary"] == [{"kind": "synthetic", "count": 10}]
    assert report["budget"] == {
        "model_calls_limit": 3,
        "tool_calls_limit": 4,
        "elapsed_ms": report["budget"]["elapsed_ms"],
    }
    assert report["parse_failure"] is None
    assert report["evidence_mode"] == "offline_stub"
