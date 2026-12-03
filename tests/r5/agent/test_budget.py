"""A3-G4：超预算返回 budget_exceeded，不静默截断。"""

import pytest
from commerceops.application.r5.agent.contracts import AgentResult
from commerceops.application.r5.agent.loop import TurnLimits
from commerceops.application.r5.agent.stub import OfflineStubChooser

from tests.r5.agent import support

pytestmark = pytest.mark.offline


def test_model_turn_limit_stops_with_budget_exceeded() -> None:
    outcome = support.run(OfflineStubChooser("never_final"))

    assert outcome.status == "budget_exceeded"
    assert outcome.model_calls == 3
    assert outcome.tool_calls == 2
    assert outcome.results == ()
    assert outcome.evidence_refs == () and outcome.claims == ()
    result = support.result(outcome)
    assert result.status == "budget_exceeded"
    assert result.traces and len(result.traces) == result.tool_calls
    assert result.results == () and result.profit_results == ()


def test_injected_model_limit_is_reported_in_budget() -> None:
    outcome = support.run(OfflineStubChooser("cross_domain"), limits=TurnLimits(model_calls=1))

    assert outcome.status == "budget_exceeded"
    assert outcome.model_calls == 1
    assert outcome.tool_calls == 0
    assert outcome.budget.model_calls_limit == 1
    assert outcome.budget.tool_calls_limit == 4


def test_injected_tool_limit_refuses_second_call() -> None:
    outcome = support.run(OfflineStubChooser("cross_domain"), limits=TurnLimits(tool_calls=1))

    assert outcome.status == "budget_exceeded"
    assert outcome.tool_calls == 1
    assert [trace.tool_call_id for trace in outcome.traces] == ["c1"]


def test_per_tool_call_cap_stops_repeat_invocations() -> None:
    outcome = support.run(
        OfflineStubChooser("never_final_profit"),
        registry=support.single_tool("shop-b", cap=1),
        agent_context=support.context(shop_key="shop-b", initial_skus=()),
    )

    assert outcome.status == "budget_exceeded"
    assert outcome.tool_calls == 1
    assert AgentResult.from_agent_outcome(outcome).results == ()


def test_profit_row_capacity_maps_to_budget_exceeded() -> None:
    """P2-08：行容量超限必须以 budget_exceeded 终止，不得伪装成来源不完整。"""

    outcome = support.run(
        OfflineStubChooser("profit"),
        registry=support.single_tool("shop-b", 2),
        agent_context=support.context(shop_key="shop-b", initial_skus=()),
        limits=TurnLimits(scanned_rows=5),
    )

    assert outcome.status == "budget_exceeded"
    assert outcome.tool_calls == 0
    assert outcome.results == ()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"model_calls": 4},
        {"tool_calls": 5},
        {"scanned_rows": 10_001},
        {"deadline_seconds": 61.0},
        {"model_calls": 0},
        {"deadline_seconds": 0},
    ],
)
def test_turn_limits_cannot_exceed_contract(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        TurnLimits(**kwargs)  # type: ignore[arg-type]
