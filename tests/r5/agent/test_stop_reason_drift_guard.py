"""P2-02：Stop 原因码静态漂移守卫（新增触发点未登记即红）。"""

import ast
from pathlib import Path
from typing import get_args

import pytest
from commerceops.application.r5.agent.contracts import AgentStatus

pytestmark = pytest.mark.offline

ROOT = Path(__file__).resolve().parents[3]
LOOP = ROOT / "backend/src/commerceops/application/r5/agent/loop.py"
DESIGN = ROOT / "docs/r5/A3_DESIGN.md"
AGENT_TESTS = ROOT / "tests/r5/agent"
GUARD_FILE = Path(__file__).resolve()

# 已登记原因码 → (status, 是否防御性不可达)。新增/改名必须同步这里与 A3_DESIGN §4.7。
REGISTERED: dict[str, tuple[str, bool]] = {
    "timeout.before_operation": ("timeout", False),
    "timeout.after_operation": ("timeout", False),
    "timeout.model_port.MODEL_TIMEOUT": ("timeout", False),
    "timeout.exception": ("timeout", False),
    "access_denied.identity": ("access_denied", False),
    "access_denied.model_port.U01_NOT_EFFECTIVE": ("access_denied", False),
    "budget.skus": ("budget_exceeded", False),
    "budget.window_span": ("budget_exceeded", False),
    "budget.model_calls": ("budget_exceeded", False),
    "budget.tool_calls": ("budget_exceeded", False),
    "budget.tool_repeat": ("budget_exceeded", False),
    "budget.rows_exhausted": ("budget_exceeded", False),
    "budget.tool_capacity": ("budget_exceeded", False),
    "budget.rows_per_call": ("budget_exceeded", False),
    "budget.rows_total": ("budget_exceeded", False),
    "budget_exceeded.model_port.MODEL_BUDGET_DENIED": ("budget_exceeded", False),
    "budget.loop_exhausted": ("budget_exceeded", True),
    "tool_denied.registry": ("tool_denied", False),
    "tool_denied.permission": ("tool_denied", False),
    "source_incomplete.result": ("source_incomplete", False),
    "insufficient_evidence.empty_refs": ("insufficient_evidence", False),
    "insufficient_evidence.unknown_refs": ("insufficient_evidence", False),
    "insufficient_evidence.no_products": ("insufficient_evidence", False),
    "invalid_response.parse": ("invalid_response", False),
    "invalid_response.unexpected": ("invalid_response", False),
    "invalid_response.choice_kind": ("invalid_response", True),
    "invalid_response.model_port.MODEL_PROFILE_DENIED": ("invalid_response", False),
    "invalid_response.model_port.MODEL_UNAVAILABLE": ("invalid_response", False),
    "invalid_response.model_port.MODEL_INVALID": ("invalid_response", False),
    "invalid_response.model_port.MODEL_INPUT_LIMIT": ("invalid_response", False),
    "invalid_response.model_port.MODEL_OUTPUT_LIMIT": ("invalid_response", False),
    "invalid_response.model_port.ADMISSION_FAILED": ("invalid_response", False),
    "invalid_response.based_on": ("invalid_response", False),
    "invalid_response.profit_period": ("invalid_response", False),
    "invalid_response.evidence_duplicate": ("invalid_response", False),
    "invalid_response.claims_mismatch": ("invalid_response", False),
    "invalid_response.compare": ("invalid_response", False),
    "invalid_response.fact_duplicate": ("invalid_response", False),
    "invalid_response.result_binding": ("invalid_response", False),
    "invalid_response.result_skus": ("invalid_response", False),
    "invalid_response.result_windows": ("invalid_response", False),
    "invalid_response.result_report": ("invalid_response", True),
    "invalid_response.result_profit_binding": ("invalid_response", False),
}
DEFENSIVE = frozenset(
    {"budget.loop_exhausted", "invalid_response.choice_kind", "invalid_response.result_report"}
)
# P2-03：仅在注入受限 TurnLimits 时可达（合同默认 tool_calls=4 下不可达）。
INJECTED_LIMIT_ONLY = frozenset({"budget.tool_calls"})


def _stop_sites() -> dict[str, str]:
    tree = ast.parse(LOOP.read_text())
    sites: dict[str, str] = {}

    def add(reason: object, status: object) -> None:
        assert isinstance(reason, str) and isinstance(status, str)
        if reason in sites:
            # 常量表与回退可能给出同一码：值必须一致。
            assert sites[reason] == status, reason
            return
        sites[reason] = status

    for node in ast.walk(tree):
        if not isinstance(node, ast.Raise):
            continue
        call = node.exc
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)):
            continue
        if call.func.id != "Stop" or len(call.args) != 2:
            continue
        status, reason = call.args
        if not (isinstance(status, ast.Constant) and isinstance(reason, ast.Constant)):
            continue
        add(reason.value, status.value)

    # 直接以 outcome(<status>, reason="...") 返回的终止点（异常处理器）。
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not (isinstance(node.func, ast.Name) and node.func.id == "outcome"):
            continue
        if len(node.args) != 1 or not isinstance(node.args[0], ast.Constant):
            continue
        for keyword in node.keywords:
            if keyword.arg == "reason" and isinstance(keyword.value, ast.Constant):
                add(keyword.value.value, node.args[0].value)

    # 模型端口映射与回退（静态常量表，覆盖 raise 中动态取值的分支）。
    for node in ast.walk(tree):
        target = None
        value = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            if isinstance(node.targets[0], ast.Name):
                target, value = node.targets[0].id, node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target.id, node.value
        if target == "MODEL_STOP_REASONS" and value is not None:
            for status, reason in ast.literal_eval(value).values():
                add(reason, status)
        if target == "MODEL_STOP_FALLBACK" and value is not None:
            status, reason = ast.literal_eval(value)
            add(reason, status)
    return sites


def test_loop_stop_sites_match_registered_set() -> None:
    sites = _stop_sites()
    assert len(sites) == len(REGISTERED)
    assert set(sites) == set(REGISTERED)
    for reason, status in sites.items():
        assert REGISTERED[reason][0] == status, reason


def test_registered_statuses_are_agent_status_values() -> None:
    values = set(get_args(AgentStatus))
    assert {status for status, _ in REGISTERED.values()} <= values


def test_defensive_branches_are_exactly_the_documented_three() -> None:
    assert {reason for reason, (_, defensive) in REGISTERED.items() if defensive} == DEFENSIVE
    design = DESIGN.read_text()
    for reason in DEFENSIVE:
        assert reason in design
    assert "防御性分支" in design


def test_every_registered_reason_is_documented() -> None:
    design = DESIGN.read_text()
    missing = [reason for reason in REGISTERED if reason not in design]
    assert missing == []


def test_every_reachable_reason_has_a_test_reference() -> None:
    sources = [
        path.read_text() for path in AGENT_TESTS.rglob("*.py") if path.resolve() != GUARD_FILE
    ]
    haystack = "\n".join(sources)
    missing = [
        reason for reason in REGISTERED if reason not in DEFENSIVE and reason not in haystack
    ]
    assert missing == []


def test_injected_limit_only_notes_are_documented() -> None:
    design = DESIGN.read_text()
    assert "budget.tool_calls" in design
    assert "注入" in design
    assert INJECTED_LIMIT_ONLY <= set(REGISTERED)
