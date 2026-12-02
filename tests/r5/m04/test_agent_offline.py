"""M-04 离线引擎链：装配、上下文与跨域 complete（不触 HTTP/PG/真实模型）。"""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from time import monotonic
from uuid import uuid4

import pytest
from commerceops.application.r5.agent.assembly import load_complete_profit_source
from commerceops.application.r5.agent.contracts import (
    AgentResult,
    ProfitArgs,
    ProfitCall,
    ProfitResult,
)
from commerceops.application.r5.agent.http_contracts import (
    AgentTurnRequest,
    AgentTurnResponse,
)
from commerceops.application.r5.agent.loop import run_turn
from commerceops.application.replenishment.contracts import WebActor
from commerceops.infrastructure.r5_agent_runtime import R5AgentRuntime
from pydantic import ValidationError

from tests.r5.agent import support as agent_support
from tests.r5.m04 import support

pytestmark = pytest.mark.offline
ACTOR = WebActor(uuid4(), uuid4(), uuid4(), uuid4(), 1)


def _command(**overrides: object) -> AgentTurnRequest:
    values: dict[str, object] = {
        "shop_key": support.SHOP_KEY,
        "question": "分析 2026-10 期间的利润与库存状况",
        "period_from": date(2026, 10, 1),
        "period_to": date(2026, 10, 31),
    }
    values.update(overrides)
    return AgentTurnRequest.model_validate(values)


def _turn(runtime: R5AgentRuntime, command: AgentTurnRequest) -> AgentResult:
    context = runtime.context(ACTOR, command)
    registry = runtime.registry()
    run_id = uuid4()
    outcome = asyncio.run(
        run_turn(
            context,
            runtime.chooser(context, registry),
            support.AllowIdentity(),
            registry,
            run_id=run_id,
        )
    )
    return AgentResult.from_agent_outcome(outcome)


def test_context_uses_fixture_identity_and_session_skus() -> None:
    runtime = R5AgentRuntime(support.agent_config())
    fixture = runtime.fixture()
    context = runtime.context(ACTOR, _command())
    assert context.shop_id == fixture.source.shop_id == "shop-a"
    assert context.shop_key in (support.SHOP_KEY,)
    assert context.source_binding == fixture.source.provenance.raw_hash
    assert context.profit_binding == runtime.profit_binding()
    assert context.timezone == "Asia/Taipei"
    assert context.initial_skus == ("sku/shop-a/100/p", "sku/shop-a/101/p")
    assert context.principal_id == str(ACTOR.principal_id)
    assert context.auth_version in (ACTOR.auth_version,)


def test_explicit_skus_override_session_context() -> None:
    runtime = R5AgentRuntime(support.agent_config())
    context = runtime.context(ACTOR, _command(skus=("sku/shop-a/101/p",)))
    assert context.initial_skus == ("sku/shop-a/101/p",)


def test_offline_cross_domain_turn_is_complete_with_two_domains() -> None:
    result = _turn(R5AgentRuntime(support.agent_config()), _command())
    assert result.status == "complete"
    assert result.evidence_mode == "offline_stub"
    domains = {trace.domain for trace in result.traces}
    assert len(result.traces) >= 2
    assert {"inventory", "orders"} <= domains
    assert result.claims and all(claim.refs for claim in result.claims)
    refs = {ref for claim in result.claims for ref in claim.refs}
    assert refs == set(result.evidence_refs)
    assert result.stop_reason is None


def test_offline_profit_scenario_is_complete_and_profit_only() -> None:
    runtime = R5AgentRuntime(support.agent_config(offline_scenario="profit"))
    result = _turn(runtime, _command())
    assert result.status == "complete"
    assert {trace.domain for trace in result.traces} == {"profit"}
    assert result.claims and result.evidence_refs
    body = AgentTurnResponse.from_result(
        result, server_time=datetime(2026, 11, 1, tzinfo=UTC), trace_id=uuid4()
    )
    assert body.traces == result.traces


def test_response_view_has_exact_contract_fields() -> None:
    runtime = R5AgentRuntime(support.agent_config())
    result = _turn(runtime, _command())
    body = AgentTurnResponse.from_result(
        result, server_time=datetime(2026, 11, 1, tzinfo=UTC), trace_id=uuid4()
    )
    assert set(body.model_dump(mode="json")) == {
        "schema_version",
        "server_time",
        "trace_id",
        "status",
        "run_id",
        "model_calls",
        "tool_calls",
        "scanned_rows",
        "evidence_mode",
        "traces",
        "claims",
        "evidence_refs",
        "budget",
        "stop_reason",
        "observer_error",
    }
    assert body.schema_version == "r5-agent-v1"
    assert body.traces == result.traces
    assert body.budget == result.budget
    assert body.run_id == result.run_id


def test_runtime_complete_profit_source_matches_g5_fixture() -> None:
    ours = load_complete_profit_source(
        support.GOLDEN,
        "shop-a",
        timezone="Asia/Taipei",
        observed_at=datetime(2026, 11, 1, 2, tzinfo=UTC),
    )
    theirs = agent_support.shop_a_complete_source()
    assert ours is not None
    assert ours.dataset.costs == theirs.dataset.costs
    assert ours.dataset.allocations == theirs.dataset.allocations
    assert ours.dataset.labels == theirs.dataset.labels


def test_runtime_profit_tool_complete_with_window14_model_args() -> None:
    runtime = R5AgentRuntime(support.agent_config())
    context = runtime.context(ACTOR, _command())
    binding = runtime.registry().get("r5.read_profit")
    assert binding is not None
    call = ProfitCall(
        tool_call_id="p1",
        name="r5.read_profit",
        args=ProfitArgs(
            shop_key="shop-a",
            period_from=date(2026, 10, 1),
            period_to=date(2026, 10, 31),
            skus=("sku/shop-a/100/p", "sku/shop-a/101/p"),
        ),
    )
    result = asyncio.run(
        binding.port.read(context, call, deadline=monotonic() + 60, rows_remaining=10_000)
    )
    assert isinstance(result, ProfitResult)
    assert result.complete is True
    assert result.contribution is not None
    assert result.contribution.completeness == "COMPLETE"
    assert set(result.sku_keys) == {"sku/shop-a/100/p", "sku/shop-a/101/p"}


def test_request_rejects_bad_period_duplicate_skus_and_extra_keys() -> None:
    with pytest.raises(ValidationError):
        _command(period_from=date(2026, 11, 1), period_to=date(2026, 10, 1))
    with pytest.raises(ValidationError):
        _command(skus=("sku/shop-a/100/p", "sku/shop-a/100/p"))
    with pytest.raises(ValidationError):
        AgentTurnRequest.model_validate({**support.turn(), "unexpected": True})
    with pytest.raises(ValidationError):
        _command(question="")
    with pytest.raises(ValidationError):
        _command(shop_key="Shop-A")


def test_missing_fixture_is_rejected(tmp_path: Path) -> None:
    runtime = R5AgentRuntime(
        support.agent_config(fixture_directory=tmp_path, golden_directory=tmp_path)
    )
    with pytest.raises((OSError, ValueError)):
        runtime.fixture()
