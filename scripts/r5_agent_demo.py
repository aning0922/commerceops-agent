"""R5 A3 离线演示入口：确定性 stub 跑单轮多步；live 在 U-01 生效前显式拒绝。"""

import argparse
import asyncio
import json
import sys
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from commerceops.application.commerce.readonly_inquiry_contracts import ReadResult
from commerceops.application.r5.agent.contracts import AgentResult, ProfitResult
from commerceops.application.r5.agent.loop import CONTRACT_LIMITS, run_turn
from commerceops.application.r5.agent.stub import OfflineStubChooser

from tests.r5.agent import support

SCENARIOS = ("cross-domain", "profit")


def _trajectory(result: AgentResult) -> list[dict[str, Any]]:
    return [
        {
            "tool_call_id": trace.tool_call_id,
            "name": trace.name,
            "domain": trace.domain,
            "based_on": list(trace.based_on),
            "args_hash": trace.args_hash,
            "result_ref": trace.result_ref,
        }
        for trace in result.traces
    ]


def _facts(result: AgentResult) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for entry in result.results:
        if not isinstance(entry, ReadResult):
            continue
        for read_fact in entry.facts:
            rows.append(
                {
                    "tool_call_id": entry.tool_call_id,
                    "metric": read_fact.metric,
                    "sku_key": read_fact.sku_key,
                    "value": read_fact.value,
                    "unit": read_fact.unit,
                    "currency": read_fact.currency,
                }
            )
    for profit in result.profit_results:
        if not isinstance(profit, ProfitResult):
            continue
        for profit_fact in profit.facts:
            rows.append(
                {
                    "tool_call_id": profit.tool_call_id,
                    "metric": profit_fact.metric,
                    "sku_key": None,
                    "value": profit_fact.value,
                    "unit": profit_fact.unit,
                    "currency": profit_fact.currency,
                }
            )
    return rows


def run(scenario: str) -> dict[str, Any]:
    if scenario == "profit":
        chooser = OfflineStubChooser("profit")
        registry = support.single_tool("shop-b", 2)
        agent_context = support.context(shop_key="shop-b", initial_skus=())
    else:
        chooser = OfflineStubChooser("cross_domain")
        registry = support.default_tools()
        agent_context = support.context()
    outcome = asyncio.run(
        run_turn(
            agent_context,
            chooser,
            support.AllowIdentity(),
            registry,
            run_id=uuid5(NAMESPACE_URL, f"r5-agent-demo/{scenario}"),
            limits=CONTRACT_LIMITS,
        )
    )
    result = AgentResult.from_agent_outcome(outcome)
    return {
        "scenario": scenario,
        "status": result.status,
        "workflow_version": result.workflow_version,
        "evidence_mode": result.evidence_mode,
        "model_calls": result.model_calls,
        "tool_calls": result.tool_calls,
        "scanned_rows": result.scanned_rows,
        "domains": sorted({trace.domain for trace in result.traces}),
        "trajectory": _trajectory(result),
        "evidence_refs": list(result.evidence_refs),
        "claims": [claim.model_dump(mode="json") for claim in result.claims],
        "provenance_summary": [
            entry.model_dump(mode="json") for entry in result.provenance_summary
        ],
        "budget": result.budget.model_dump(mode="json"),
        "facts": _facts(result),
    }


def _live() -> int:
    # 真实模型调用受 U-01 管：窗口未签时不得构造 live 端口，也不读取任何 key。
    print(
        json.dumps(
            {
                "status": "NOT_RUN",
                "reason": "U01_NOT_EFFECTIVE",
                "detail": "真实模型窗口未签；离线 stub 不受此限",
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R5 A3 Agent 离线演示（无网络/无真实模型）")
    parser.add_argument("--scenario", choices=SCENARIOS, default="cross-domain")
    parser.add_argument("--live", action="store_true", help="真实模型入口（U-01 未生效时拒绝）")
    args = parser.parse_args(argv)
    if args.live:
        return _live()
    report = run(args.scenario)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    sys.exit(main())
