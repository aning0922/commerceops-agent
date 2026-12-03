"""A3-D1：每个 Stop 触发点携带独立原因码；预算越界各有单测。"""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import pytest
from commerceops.application.commerce.readonly_inquiry_contracts import (
    InventoryArgs,
    OrdersArgs,
    ReadResult,
    Window,
)
from commerceops.application.r5.agent.contracts import (
    AgentCall,
    AgentChoicePort,
    AgentContext,
    AgentIdentityPort,
    AgentOutcome,
    Domain,
    ModelPortError,
    ProfitArgs,
    ProfitFact,
    ProfitResult,
    ToolRequest,
    ToolSummary,
)
from commerceops.application.r5.agent.loop import CONTRACT_LIMITS, TurnLimits, run_turn
from commerceops.application.r5.agent.registry import ToolBinding, ToolRegistry, ToolSpec
from commerceops.application.r5.agent.stub import OfflineStubChooser

from tests.r5.agent import support

pytestmark = pytest.mark.offline
NOW = datetime(2026, 11, 1, 2, 0, tzinfo=UTC)


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, separators=(",", ":"))


def _profit_request(tool_call_id: str = "p1", **args: Any) -> str:
    values: dict[str, Any] = {
        "shop_key": "shop-a",
        "period_from": "2026-10-01",
        "period_to": "2026-10-31",
        "skus": [],
    }
    values.update(args)
    return _json(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": tool_call_id,
                "name": "get_profit_breakdown",
                "args": values,
            },
        }
    )


def _inventory_request(
    tool_call_id: str = "c1", skus: tuple[str, ...] = support.COMMERCE_SKUS
) -> str:
    return _json(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": tool_call_id,
                "name": "get_inventory_position",
                "args": {"skus": list(skus)},
            },
        }
    )


def _orders_request(windows: list[dict[str, str]]) -> str:
    return _json(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "o1",
                "name": "get_orders_summary",
                "args": {"skus": list(support.COMMERCE_SKUS), "windows": windows},
            },
        }
    )


def _final(refs: list[str] | None = None, claim_refs: list[list[str]] | None = None) -> str:
    evidence = ["e" * 64, "f" * 64] if refs is None else refs
    claims = (
        [{"kind": "fact", "refs": [ref]} for ref in evidence]
        if claim_refs is None
        else [{"kind": "fact", "refs": group} for group in claim_refs]
    )
    return _json(
        {
            "kind": "final",
            "intent": "readonly_inquiry",
            "evidence_refs": evidence,
            "claims": claims,
        }
    )


class _Scripted:
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

    def __init__(self, payloads: list[str]) -> None:
        self.payloads = payloads
        self.index = 0

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        payload = self.payloads[min(self.index, len(self.payloads) - 1)]
        self.index += 1
        return payload


class _Raising:
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        raise self.error


class _Clock:
    def __init__(self, values: list[float]) -> None:
        self.values = values

    def __call__(self) -> float:
        return self.values.pop(0) if self.values else 10**9


class _ProbePort:
    def __init__(self, results: list[Any]) -> None:
        self.results = results
        self.calls = 0

    async def read(
        self,
        context: AgentContext,
        call: AgentCall,
        *,
        deadline: float,
        rows_remaining: int,
    ) -> Any:
        result = self.results[min(self.calls, len(self.results) - 1)]
        self.calls += 1
        return result


def _profit_result(
    tool_call_id: str,
    *,
    skus: tuple[str, ...] = (),
    rows: int = 1,
    complete: bool = True,
    facts: tuple[ProfitFact, ...] = (),
    shop_key: str = "shop-a",
) -> ProfitResult:
    return ProfitResult(
        tool_call_id=tool_call_id,
        shop_key=shop_key,
        shop_id="shop-a",
        source_binding=support.golden_binding(),
        snapshot_id="s" * 64,
        as_of=NOW,
        complete=complete,
        scanned_rows=rows,
        sku_keys=skus,
        facts=facts,
        contribution=None,
    )


def _fact(evidence_id: str, value: str = "1") -> ProfitFact:
    return ProfitFact(
        evidence_id=evidence_id,
        metric="net_sales",
        period=Window(start=NOW - timedelta(days=1), end=NOW),
        as_of=NOW,
        value=value,
        unit="金额",
        currency="TWD",
    )


def _read_result(
    tool_call_id: str,
    *,
    shop_id: str = "shop-a",
    skus: tuple[str, ...] = (),
    windows: tuple[Window, ...] = (),
    rows: int = 1,
) -> ReadResult:
    return ReadResult(
        tool_call_id=tool_call_id,
        shop_id=shop_id,
        source_binding=support.commerce_fixture().source.provenance.raw_hash,
        snapshot_id="s" * 64,
        as_of=NOW,
        complete=True,
        scanned_rows=rows,
        sku_keys=skus,
        windows=windows,
    )


def _read_registry(name: str, domain: Domain, args_model: type, port: _ProbePort) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolBinding(
            spec=ToolSpec(
                name=name,
                domain=domain,
                effect="read",
                description="探针只读工具",
                input_model=args_model,
                output_name="ReadResult",
                provenance=("synthetic",),
                permission="commerce.read",
                max_calls_per_turn=2,
                max_rows_per_call=10_000,
            ),
            port=port,
        )
    )
    return registry


def _profit_registry(
    port: _ProbePort, *, max_rows: int = 10_000, max_calls: int = 4
) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolBinding(
            spec=ToolSpec(
                name="r5.read_profit",
                domain="profit",
                effect="read",
                description="探针利润工具",
                input_model=ProfitArgs,
                output_name="ProfitResult",
                provenance=("imported_synthetic",),
                permission="r5.profit.read",
                max_calls_per_turn=max_calls,
                max_rows_per_call=max_rows,
            ),
            port=port,
        )
    )
    return registry


def _run(
    chooser: AgentChoicePort,
    *,
    registry: ToolRegistry | None = None,
    limits: TurnLimits = CONTRACT_LIMITS,
    identity: AgentIdentityPort | None = None,
    clock: Callable[[], float] | None = None,
    on_choice: Callable[[ToolRequest | object], None] | None = None,
) -> AgentOutcome:
    kwargs: dict[str, Any] = {}
    if clock is not None:
        kwargs["clock"] = clock
    if on_choice is not None:
        kwargs["on_choice"] = on_choice
    return asyncio.run(
        run_turn(
            support.context(),
            chooser,
            identity or support.AllowIdentity(),
            registry or support.default_tools(),
            run_id=support.RUN_ID,
            limits=limits,
            **kwargs,
        )
    )


def _assert(outcome: AgentOutcome, status: str, reason: str) -> None:
    assert outcome.status == status
    assert outcome.stop_reason == reason


# -- budget_exceeded 触发点 -------------------------------------------------


def test_budget_model_calls() -> None:
    outcome = _run(OfflineStubChooser("never_final_profit"))
    _assert(outcome, "budget_exceeded", "budget.model_calls")


def test_budget_tool_calls() -> None:
    outcome = _run(OfflineStubChooser("cross_domain"), limits=TurnLimits(tool_calls=1))
    _assert(outcome, "budget_exceeded", "budget.tool_calls")


def test_budget_tool_repeat() -> None:
    outcome = _run(
        OfflineStubChooser("never_final_profit"),
        registry=support.single_tool("shop-a", 1),
    )
    _assert(outcome, "budget_exceeded", "budget.tool_repeat")


def test_budget_rows_exhausted() -> None:
    # 首轮利润探针耗尽 2 行后，下一轮订单调用在预检处命中行预算。
    port = _ProbePort([_profit_result("p1", rows=2)])
    base = support.default_tools()
    orders = base.get("commerce.read_orders")
    assert orders is not None
    registry = _profit_registry(port)
    registry.register(orders)
    windows = [{"start": "2026-10-01T00:00:00+00:00", "end": "2026-10-31T00:00:00+00:00"}]
    outcome = _run(
        _Scripted([_profit_request("p1"), _orders_request(windows)]),
        registry=registry,
        limits=TurnLimits(scanned_rows=2),
    )
    _assert(outcome, "budget_exceeded", "budget.rows_exhausted")


def test_budget_tool_capacity() -> None:
    # shop-a 数据集 13 行 > 注入 5 行上限 → 工具容量分支。
    outcome = _run(
        OfflineStubChooser("profit"),
        registry=support.single_tool("shop-a", 2),
        limits=TurnLimits(scanned_rows=5),
    )
    _assert(outcome, "budget_exceeded", "budget.tool_capacity")


def test_budget_skus() -> None:
    first = tuple(f"shop-a/sku-{index:03d}" for index in range(100))
    second = tuple(f"shop-a/alt-{index:03d}" for index in range(100))
    port = _ProbePort([_profit_result("p1", skus=first), _profit_result("p2", skus=second)])
    outcome = _run(
        _Scripted([_profit_request("p1"), _profit_request("p2"), _final()]),
        registry=_profit_registry(port),
    )
    _assert(outcome, "budget_exceeded", "budget.skus")


def test_budget_window_span() -> None:
    windows = [
        {"start": "2026-01-01T00:00:00+00:00", "end": "2026-02-01T00:00:00+00:00"},
        {"start": "2026-03-15T00:00:00+00:00", "end": "2026-03-16T00:00:00+00:00"},
    ]
    outcome = _run(_Scripted([_orders_request(windows)]))
    _assert(outcome, "budget_exceeded", "budget.window_span")


def test_budget_provider_denied() -> None:
    outcome = _run(_Raising(ModelPortError("MODEL_BUDGET_DENIED")))
    _assert(
        outcome,
        "budget_exceeded",
        "budget_exceeded.model_port.MODEL_BUDGET_DENIED",
    )


# -- 其余 Stop 触发点 -------------------------------------------------------


def test_timeout_before_operation() -> None:
    outcome = _run(OfflineStubChooser("profit"), clock=_Clock([0.0, 100.0]))
    _assert(outcome, "timeout", "timeout.before_operation")


def test_timeout_after_operation() -> None:
    outcome = _run(OfflineStubChooser("profit"), clock=_Clock([0.0, 0.0, 100.0]))
    _assert(outcome, "timeout", "timeout.after_operation")


def test_timeout_exception() -> None:
    class _Slow:
        evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"

        async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
            await asyncio.sleep(0.2)
            return _final()

    outcome = _run(_Slow(), limits=TurnLimits(deadline_seconds=0.05))
    _assert(outcome, "timeout", "timeout.exception")


@pytest.mark.parametrize(
    ("code", "status", "reason"),
    [
        ("MODEL_TIMEOUT", "timeout", "timeout.model_port.MODEL_TIMEOUT"),
        (
            "U01_NOT_EFFECTIVE",
            "access_denied",
            "access_denied.model_port.U01_NOT_EFFECTIVE",
        ),
        ("MODEL_INVALID", "invalid_response", "invalid_response.model_port.MODEL_INVALID"),
        (
            "MODEL_UNAVAILABLE",
            "invalid_response",
            "invalid_response.model_port.MODEL_UNAVAILABLE",
        ),
        (
            "MODEL_PROFILE_DENIED",
            "invalid_response",
            "invalid_response.model_port.MODEL_PROFILE_DENIED",
        ),
        (
            "MODEL_INPUT_LIMIT",
            "invalid_response",
            "invalid_response.model_port.MODEL_INPUT_LIMIT",
        ),
        (
            "MODEL_OUTPUT_LIMIT",
            "invalid_response",
            "invalid_response.model_port.MODEL_OUTPUT_LIMIT",
        ),
        (
            "ADMISSION_FAILED",
            "invalid_response",
            "invalid_response.model_port.ADMISSION_FAILED",
        ),
    ],
)
def test_model_port_reasons(code: str, status: str, reason: str) -> None:
    outcome = _run(_Raising(ModelPortError(code)))  # type: ignore[arg-type]
    _assert(outcome, status, reason)


def test_access_denied_identity() -> None:
    outcome = _run(
        OfflineStubChooser("cross_domain"),
        identity=support.AllowIdentity(deny=frozenset({"c1"})),
    )
    _assert(outcome, "access_denied", "access_denied.identity")


def test_invalid_response_parse() -> None:
    outcome = _run(_Scripted([_json({"kind": "call_tool", "call": {"name": "nope"}})]))
    _assert(outcome, "invalid_response", "invalid_response.parse")


def test_invalid_response_unexpected() -> None:
    outcome = _run(_Raising(RuntimeError("boom")))
    _assert(outcome, "invalid_response", "invalid_response.unexpected")


def test_invalid_response_based_on() -> None:
    raw = _json(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": ["missing"],
            "call": {
                "tool_call_id": "p1",
                "name": "get_profit_breakdown",
                "args": {
                    "shop_key": "shop-a",
                    "period_from": "2026-10-01",
                    "period_to": "2026-10-31",
                    "skus": [],
                },
            },
        }
    )
    outcome = _run(_Scripted([raw]))
    _assert(outcome, "invalid_response", "invalid_response.based_on")


def test_invalid_response_profit_period() -> None:
    outcome = _run(_Scripted([_profit_request(period_from="2020-01-01")]))
    _assert(outcome, "invalid_response", "invalid_response.profit_period")


def test_tool_denied_registry() -> None:
    outcome = _run(
        _Scripted([_inventory_request()]),
        registry=support.single_tool("shop-a", 2),
    )
    _assert(outcome, "tool_denied", "tool_denied.registry")


def test_tool_denied_permission() -> None:
    outcome = _run(
        _Scripted([_inventory_request()]),
        identity=support.AllowIdentity(permissions=frozenset()),
    )
    _assert(outcome, "tool_denied", "tool_denied.permission")


def test_source_incomplete_result() -> None:
    port = _ProbePort([_profit_result("p1", complete=False)])
    outcome = _run(_Scripted([_profit_request("p1")]), registry=_profit_registry(port))
    _assert(outcome, "source_incomplete", "source_incomplete.result")


def test_budget_rows_per_call() -> None:
    port = _ProbePort([_profit_result("p1", rows=2)])
    outcome = _run(
        _Scripted([_profit_request("p1")]),
        registry=_profit_registry(port, max_rows=1),
    )
    _assert(outcome, "budget_exceeded", "budget.rows_per_call")


def test_budget_rows_total() -> None:
    port = _ProbePort([_profit_result("p1", rows=2), _profit_result("p2", rows=2)])
    outcome = _run(
        _Scripted([_profit_request("p1"), _profit_request("p2")]),
        registry=_profit_registry(port),
        limits=TurnLimits(scanned_rows=3),
    )
    _assert(outcome, "budget_exceeded", "budget.rows_total")


def test_invalid_response_result_profit_binding() -> None:
    port = _ProbePort([_profit_result("p1", shop_key="shop-b")])
    outcome = _run(_Scripted([_profit_request("p1")]), registry=_profit_registry(port))
    _assert(outcome, "invalid_response", "invalid_response.result_profit_binding")


def test_insufficient_evidence_no_products() -> None:
    raw = _json(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "q1",
                "name": "get_product_identity",
                "args": {"query": "不存在的商品"},
            },
        }
    )
    outcome = _run(_Scripted([raw]))
    _assert(outcome, "insufficient_evidence", "insufficient_evidence.no_products")


@pytest.mark.parametrize(
    ("payload", "status", "reason"),
    [
        (_final(refs=[]), "insufficient_evidence", "insufficient_evidence.empty_refs"),
        (_final(refs=["z" * 64]), "insufficient_evidence", "insufficient_evidence.unknown_refs"),
        (
            _final(refs=["e" * 64, "e" * 64]),
            "invalid_response",
            "invalid_response.evidence_duplicate",
        ),
        (
            _final(refs=["e" * 64], claim_refs=[]),
            "invalid_response",
            "invalid_response.claims_mismatch",
        ),
    ],
)
def test_final_validation_reasons(payload: str, status: str, reason: str) -> None:
    port = _ProbePort([_profit_result("p1", facts=(_fact("e" * 64), _fact("f" * 64)))])
    outcome = _run(_Scripted([_profit_request("p1"), payload]), registry=_profit_registry(port))
    _assert(outcome, status, reason)


def test_invalid_response_compare() -> None:
    port = _ProbePort([_profit_result("p1", facts=(_fact("e" * 64), _fact("f" * 64, value="2")))])
    compare = _json(
        {
            "kind": "final",
            "intent": "readonly_inquiry",
            "evidence_refs": ["e" * 64, "f" * 64],
            "claims": [{"kind": "compare", "refs": ["e" * 64, "f" * 64]}],
        }
    )
    outcome = _run(_Scripted([_profit_request("p1"), compare]), registry=_profit_registry(port))
    _assert(outcome, "invalid_response", "invalid_response.compare")


def test_invalid_response_fact_duplicate() -> None:
    port = _ProbePort(
        [
            _profit_result("p1", facts=(_fact("e" * 64),)),
            _profit_result("p2", facts=(_fact("e" * 64),)),
        ]
    )
    outcome = _run(
        _Scripted([_profit_request("p1"), _profit_request("p2")]),
        registry=_profit_registry(port),
    )
    _assert(outcome, "invalid_response", "invalid_response.fact_duplicate")


# -- 读侧结果绑定触发点 -----------------------------------------------------


def test_invalid_response_result_binding() -> None:
    port = _ProbePort([_read_result("c1", shop_id="other-shop")])
    outcome = _run(
        _Scripted([_inventory_request("c1")]),
        registry=_read_registry("commerce.read_inventory", "inventory", InventoryArgs, port),
    )
    _assert(outcome, "invalid_response", "invalid_response.result_binding")


def test_invalid_response_result_skus() -> None:
    port = _ProbePort([_read_result("c1", skus=("sku/shop-a/999/p",))])
    outcome = _run(
        _Scripted([_inventory_request("c1")]),
        registry=_read_registry("commerce.read_inventory", "inventory", InventoryArgs, port),
    )
    _assert(outcome, "invalid_response", "invalid_response.result_skus")


def test_invalid_response_result_windows() -> None:
    requested = Window(start=NOW - timedelta(days=7), end=NOW)
    other = Window(start=NOW - timedelta(days=8), end=NOW - timedelta(days=1))
    port = _ProbePort([_read_result("o1", windows=(other,))])
    window_payload = [{"start": requested.start.isoformat(), "end": requested.end.isoformat()}]
    payload = _json(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "o1",
                "name": "get_orders_summary",
                "args": {"skus": list(support.COMMERCE_SKUS), "windows": window_payload},
            },
        }
    )
    outcome = _run(
        _Scripted([payload]),
        registry=_read_registry("commerce.read_orders", "orders", OrdersArgs, port),
    )
    _assert(outcome, "invalid_response", "invalid_response.result_windows")


# -- on_choice 追踪 ---------------------------------------------------------


def test_on_choice_receives_parsed_choices_and_first_turn() -> None:
    seen: list[tuple[str, str | None]] = []

    def capture(choice: object) -> None:
        if isinstance(choice, ToolRequest):
            seen.append(("tool_request", choice.call.name))
        else:
            seen.append(("final", None))

    outcome = _run(OfflineStubChooser("mixed"), on_choice=capture)

    assert outcome.status == "complete"
    assert seen == [
        ("tool_request", "get_profit_breakdown"),
        ("tool_request", "get_inventory_position"),
        ("final", None),
    ]
    assert all(
        name is None
        or name
        in (
            "get_product_identity",
            "get_orders_summary",
            "get_inventory_position",
            "get_profit_breakdown",
        )
        for _, name in seen
    )


def test_callback_error_is_isolated_and_observable() -> None:
    """P1-01 回归：回调异常不得改变 status/reason，且必须可观测。"""

    def boom(choice: object) -> None:
        raise RuntimeError("callback boom")

    base = _run(OfflineStubChooser("mixed"))
    observed = _run(OfflineStubChooser("mixed"), on_choice=boom)

    def comparable(outcome: AgentOutcome) -> tuple[object, ...]:
        return (
            outcome.status,
            outcome.run_id,
            outcome.model_calls,
            outcome.tool_calls,
            outcome.scanned_rows,
            outcome.traces,
            outcome.results,
            outcome.evidence_refs,
            outcome.claims,
            outcome.clarification_options,
            outcome.provenance_summary,
            outcome.evidence_mode,
            outcome.turn_id,
            outcome.stop_reason,
            (outcome.budget.model_calls_limit, outcome.budget.tool_calls_limit),
        )

    assert base.status == observed.status == "complete"
    assert base.stop_reason == observed.stop_reason is None
    # 除时间预算与观测标记外，逐字段一致（回调异常不影响控制流与结果）。
    assert comparable(observed) == comparable(base)
    assert base.observer_error is None
    assert observed.observer_error == "CALLBACK_ERROR"
