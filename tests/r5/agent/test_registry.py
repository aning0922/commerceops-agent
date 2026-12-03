"""A3-G2：注册表只暴露 read/simulate/draft；写/确认/审批永不进集合。"""

from typing import cast

import pytest
from commerceops.application.commerce.readonly_inquiry_contracts import ReadResult
from commerceops.application.r5.agent.contracts import (
    ALLOWED_EFFECTS,
    FORBIDDEN_EFFECTS,
    AgentCall,
    AgentContext,
    Domain,
    Effect,
    ProfitResult,
)
from commerceops.application.r5.agent.registry import (
    ToolBinding,
    ToolRegistry,
    ToolRejected,
    ToolSpec,
)
from pydantic import BaseModel

from tests.r5.agent import support

pytestmark = pytest.mark.offline
EXPECTED_NAMES = (
    "commerce.read_inventory",
    "commerce.read_orders",
    "commerce.read_products",
    "r5.read_profit",
    "reports.read",
)
FORBIDDEN_WORDS = ("write", "confirm", "approve", "decision", "resolve", "execute", "delete")


class _Args(BaseModel):
    query: str = "x"


class _Port:
    async def read(
        self, context: AgentContext, call: AgentCall, *, deadline: float, rows_remaining: int
    ) -> ReadResult | ProfitResult:
        raise NotImplementedError


def _spec(**overrides: object) -> ToolSpec:
    values: dict[str, object] = {
        "name": "demo.probe",
        "domain": "catalog",
        "effect": "read",
        "description": "探针",
        "input_model": _Args,
        "output_name": "ReadResult",
        "provenance": ("synthetic",),
        "permission": "commerce.read",
        "max_calls_per_turn": 1,
        "max_rows_per_call": 100,
    }
    values.update(overrides)
    return ToolSpec(**values)  # type: ignore[arg-type]


def test_default_registry_exposes_only_read_effects() -> None:
    registry = support.default_tools()
    assert registry.names() == EXPECTED_NAMES
    catalog = registry.catalog()
    assert len(catalog) == len(EXPECTED_NAMES)
    for entry in catalog:
        assert entry.effect in ALLOWED_EFFECTS
        assert entry.effect not in FORBIDDEN_EFFECTS
        assert not any(word in entry.name.casefold() for word in FORBIDDEN_WORDS)
        assert set(entry.input_schema["properties"]) != set()
    assert {entry.name for entry in catalog} == set(EXPECTED_NAMES)


@pytest.mark.parametrize("effect", ["write", "confirm", "decision", "resolve", "approve"])
def test_forbidden_effect_is_rejected(effect: str) -> None:
    registry = ToolRegistry()
    with pytest.raises(ToolRejected, match="FORBIDDEN_TOOL_EFFECT"):
        registry.register(ToolBinding(spec=_spec(effect=cast(Effect, effect)), port=_Port()))


def test_forbidden_tool_name_is_rejected() -> None:
    for name in ("tasks.confirm", "approvals.decide", "orders.write_back", "x.resolve"):
        registry = ToolRegistry()
        with pytest.raises(ToolRejected, match="FORBIDDEN_TOOL_NAME"):
            registry.register(ToolBinding(spec=_spec(name=name), port=_Port()))


def test_duplicate_and_incomplete_specs_are_rejected() -> None:
    registry = ToolRegistry()
    registry.register(ToolBinding(spec=_spec(), port=_Port()))
    with pytest.raises(ToolRejected, match="DUPLICATE_TOOL"):
        registry.register(ToolBinding(spec=_spec(), port=_Port()))
    with pytest.raises(ToolRejected, match="UNKNOWN_DOMAIN"):
        ToolRegistry().register(
            ToolBinding(spec=_spec(domain=cast(Domain, "payments")), port=_Port())
        )
    with pytest.raises(ToolRejected, match="INVALID_PROVENANCE"):
        ToolRegistry().register(ToolBinding(spec=_spec(provenance=()), port=_Port()))
    with pytest.raises(ToolRejected, match="INVALID_TOOL_BUDGET"):
        ToolRegistry().register(ToolBinding(spec=_spec(max_calls_per_turn=0), port=_Port()))
    with pytest.raises(ToolRejected, match="INVALID_TOOL_NAME"):
        ToolRegistry().register(ToolBinding(spec=_spec(name="Bad Name"), port=_Port()))
