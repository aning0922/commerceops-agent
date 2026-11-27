"""A3 离线模型替身：确定性决策、无网络；与真实端口走同一严格 JSON 通道。"""

import json
from datetime import timedelta
from typing import Any, Literal

from commerceops.application.r5.agent.contracts import AgentContext, ToolSummary

StubMode = Literal["profit", "cross_domain", "mixed", "never_final", "never_final_profit"]


def _payload(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"), sort_keys=True)


def _call(tool_call_id: str, name: str, args: dict[str, Any], based_on: tuple[str, ...]) -> str:
    return _payload(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": list(based_on),
            "call": {"tool_call_id": tool_call_id, "name": name, "args": args},
        }
    )


def _final(identifiers: list[str]) -> str:
    return _payload(
        {
            "kind": "final",
            "intent": "readonly_inquiry",
            "evidence_refs": identifiers,
            "claims": [{"kind": "fact", "refs": [identifier]} for identifier in identifiers],
        }
    )


class OfflineStubChooser:
    """脚本化“模型”：只看摘要，第二个工具由第一个结果驱动。"""

    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

    def __init__(self, mode: StubMode = "cross_domain") -> None:
        if mode not in (
            "profit",
            "cross_domain",
            "mixed",
            "never_final",
            "never_final_profit",
        ):
            raise ValueError("UNKNOWN_STUB_MODE")
        self._mode = mode

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        if self._mode == "profit":
            return self._profit(context, results)
        if self._mode == "mixed":
            return self._mixed(context, results)
        if self._mode == "never_final":
            return self._never(context, results)
        if self._mode == "never_final_profit":
            return self._never_profit(context, results)
        return self._cross_domain(context, results)

    def _profit(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        if not results:
            return _call(
                "p1",
                "get_profit_breakdown",
                {
                    "shop_key": context.shop_key,
                    "period_from": context.period_from.isoformat(),
                    "period_to": context.period_to.isoformat(),
                    "skus": [],
                },
                (),
            )
        facts = {
            fact.metric: fact.evidence_id for fact in results[0].facts if fact.value is not None
        }
        chosen = [
            facts[metric]
            for metric in ("contribution", "known_subtotal", "completeness")
            if metric in facts
        ]
        if not chosen:
            return _payload(
                {"kind": "final", "intent": "unsupported", "evidence_refs": [], "claims": []}
            )
        return _final(chosen)

    def _mixed(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        """跨注册表：先 R5 利润，再 M3 commerce 库存；第二轮引用第一轮结果。"""

        if not results:
            return _call(
                "m1",
                "get_profit_breakdown",
                {
                    "shop_key": context.shop_key,
                    "period_from": context.period_from.isoformat(),
                    "period_to": context.period_to.isoformat(),
                    "skus": [],
                },
                (),
            )
        first = results[0]
        if len(results) == 1 and first.domain == "profit":
            if not context.initial_skus:
                return _payload(
                    {"kind": "final", "intent": "unsupported", "evidence_refs": [], "claims": []}
                )
            return _call(
                "m2",
                "get_inventory_position",
                {"skus": list(context.initial_skus)},
                (first.tool_call_id,),
            )
        profit_refs = [
            fact.evidence_id
            for result in results
            if result.domain == "profit"
            for fact in result.facts
            if fact.metric in ("contribution", "known_subtotal") and fact.value is not None
        ]
        stock_refs = [
            fact.evidence_id
            for result in results
            if result.domain == "inventory"
            for fact in result.facts
            if fact.metric == "available_stock"
        ]
        identifiers = profit_refs[:1] + stock_refs[:1]
        if not identifiers:
            return _payload(
                {"kind": "final", "intent": "unsupported", "evidence_refs": [], "claims": []}
            )
        return _final(identifiers)

    def _cross_domain(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        if not results:
            if not context.initial_skus:
                return _payload(
                    {"kind": "final", "intent": "unsupported", "evidence_refs": [], "claims": []}
                )
            return _call(
                "c1",
                "get_inventory_position",
                {"skus": list(context.initial_skus)},
                (),
            )
        first = results[0]
        if len(results) == 1 and first.domain == "inventory":
            observed = first.as_of
            return _call(
                "c2",
                "get_orders_summary",
                {
                    "skus": list(first.sku_keys),
                    "windows": [
                        {
                            "start": (observed - timedelta(days=7)).isoformat(),
                            "end": observed.isoformat(),
                        }
                    ],
                },
                (first.tool_call_id,),
            )
        stock = [
            fact.evidence_id
            for result in results
            if result.domain == "inventory"
            for fact in result.facts
            if fact.metric == "available_stock"
        ]
        sales = [
            fact.evidence_id
            for result in results
            if result.domain == "orders"
            for fact in result.facts
            if fact.metric == "order_net"
        ]
        identifiers = stock[:1] + sales[:1]
        if not identifiers:
            return _payload(
                {"kind": "final", "intent": "unsupported", "evidence_refs": [], "claims": []}
            )
        return _final(identifiers)

    def _never(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        based = (results[-1].tool_call_id,) if results else ()
        return _call(
            f"n{len(results) + 1}",
            "get_inventory_position",
            {"skus": list(context.initial_skus) or ["sku-unknown"]},
            based,
        )

    def _never_profit(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        based = (results[-1].tool_call_id,) if results else ()
        return _call(
            f"q{len(results) + 1}",
            "get_profit_breakdown",
            {
                "shop_key": context.shop_key,
                "period_from": context.period_from.isoformat(),
                "period_to": context.period_to.isoformat(),
                "skus": [],
            },
            based,
        )
