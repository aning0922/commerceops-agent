"""R5 A3 演示与 G5 入口：默认离线；live 仅 U-01 窗口内且预检通过，预检不发起请求。"""

import argparse
import asyncio
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from commerceops.adapters.model_explanation.tool_calls import (
    ToolCallModelAdapter,
    build_tool_messages,
)
from commerceops.adapters.model_explanation.tool_ledger import (
    DEFAULT_LEDGER_PATH,
    G5Ledger,
    LedgerError,
    U01ConfigMismatch,
    U01NotEffective,
    load_grant,
    load_pricing,
    preflight,
)
from commerceops.application.commerce.readonly_inquiry_contracts import Final, ReadResult
from commerceops.application.r5.agent.contracts import (
    AgentResult,
    ParseFailure,
    ProfitResult,
    ToolRequest,
)
from commerceops.application.r5.agent.loop import CONTRACT_LIMITS, run_turn
from commerceops.application.r5.agent.stub import OfflineStubChooser
from pydantic import SecretStr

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
        "parse_failure": None,
    }


def _sanitized_preview(value: Any, *, items: int = 20, text: int = 200) -> Any:
    """脱敏预览：只保留前 20 项；字符串截断；绝不原样持久化完整结构。"""

    if isinstance(value, dict):
        return {
            key: _sanitized_preview(item, items=items, text=text)
            for key, item in list(value.items())[:items]
        }
    if isinstance(value, list):
        return [_sanitized_preview(item, items=items, text=text) for item in value[:items]]
    if isinstance(value, str):
        return value[:text]
    return value


def _failure_payload(failure: ParseFailure) -> dict[str, str]:
    return {"excerpt": failure.excerpt, "error": failure.error}


def _first_choice(choice: ToolRequest | Final) -> dict[str, Any]:
    if isinstance(choice, ToolRequest):
        payload = choice.call.args.model_dump(mode="json")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        return {
            "kind": "tool_request",
            "tool": choice.call.name,
            "args_sha256": hashlib.sha256(canonical.encode()).hexdigest(),
            "args_preview": _sanitized_preview(payload),
        }
    return {"kind": "final"}


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _not_run(reason: str, detail: str) -> int:
    _emit({"status": "NOT_RUN", "reason": reason, "detail": detail})
    return 2


def _preflight(arguments: argparse.Namespace) -> int:
    if not arguments.grant or not arguments.key_file:
        return _not_run("U01_GRANT_REQUIRED", "预检需要 --grant 与 --key-file；未读取 key")
    if not arguments.pricing:
        return _not_run("U01_PRICING_REQUIRED", "预检需要 --pricing；未读取 key")
    try:
        grant = load_grant(arguments.grant)
        ledger = G5Ledger(arguments.ledger, grant)
        report = preflight(
            grant, arguments.key_file, ledger, arguments.pricing, now=datetime.now(UTC)
        )
    except (U01ConfigMismatch, LedgerError) as exc:
        return _not_run("PREFLIGHT_FAILED", str(exc))
    _emit(
        {
            "status": "READY" if report.ok else "NOT_READY",
            "window": report.window,
            "checks": [
                {"name": check.name, "ok": check.ok, "detail": check.detail}
                for check in report.checks
            ],
            "key_read": False,
            "actual_provider_requests": 0,
        }
    )
    return 0 if report.ok else 2


def _live(arguments: argparse.Namespace) -> int:
    # 真实模型调用受 U-01 管：无 grant 时不读 key、不发起请求。
    if not arguments.grant:
        return _not_run("U01_NOT_EFFECTIVE", "未提供 U-01 授权文件；离线 stub 不受此限")
    if not arguments.key_file:
        return _not_run("U01_NOT_EFFECTIVE", "未提供 key 文件路径；未读取 key")
    try:
        grant = load_grant(arguments.grant)
    except U01ConfigMismatch as exc:
        return _not_run("U01_CONFIG_MISMATCH", str(exc))
    now = datetime.now(UTC)
    status = grant.window_status(now)
    if status != "ACTIVE":
        return _not_run("U01_WINDOW_NOT_OPEN", f"当前窗口状态 {status}；不续窗、不预读 key")
    if not arguments.pricing:
        return _not_run("PRICING_REQUIRED", "live 需要 --pricing；未发起请求")
    try:
        ledger = G5Ledger(arguments.ledger, grant)
        report = preflight(grant, arguments.key_file, ledger, arguments.pricing, now=now)
        pricing = load_pricing(arguments.pricing)
    except (U01ConfigMismatch, LedgerError) as exc:
        return _not_run("PREFLIGHT_FAILED", str(exc))
    if not report.ok:
        return _not_run("PREFLIGHT_FAILED", "预检未通过；未读取 key、未发起请求")
    from commerceops.infrastructure.p204_token_counter import VerifiedTextCounter

    key = SecretStr(arguments.key_file.read_text().strip())
    registry = support.default_tools()
    catalog = registry.model_catalog()
    context = support.context()
    counter = VerifiedTextCounter()
    try:
        counter.render(build_tool_messages(context, (), catalog))
    except ValueError:
        return _not_run("PROMPT_PROFILE_DENIED", "首轮提示超出已验证 tokenizer 剖面")
    try:
        adapter = ToolCallModelAdapter(
            api_key=key,
            catalog=catalog,
            grant=grant,
            token_counter=counter,
            admission=ledger,
            pricing=pricing,
            ledger=ledger,
        )
    except (U01NotEffective, U01ConfigMismatch, ValueError) as exc:
        return _not_run(
            "U01_NOT_EFFECTIVE" if isinstance(exc, U01NotEffective) else "PREFLIGHT_FAILED",
            "适配器构造被拒绝；未发起请求",
        )
    first: dict[str, Any] | None = None

    def capture(choice: ToolRequest | Final) -> None:
        nonlocal first
        if first is None:
            first = _first_choice(choice)

    parse_failure: dict[str, str] | None = None

    def capture_parse_failure(failure: ParseFailure) -> None:
        nonlocal parse_failure
        if parse_failure is None:
            parse_failure = _failure_payload(failure)

    outcome = asyncio.run(
        run_turn(
            context,
            adapter,
            support.AllowIdentity(),
            registry,
            run_id=uuid5(NAMESPACE_URL, f"r5-g5-live/{grant.window_id}/{now.isoformat()}"),
            limits=CONTRACT_LIMITS,
            on_choice=capture,
            diagnostics=capture_parse_failure,
        )
    )
    result = AgentResult.from_agent_outcome(outcome)
    _emit(
        {
            "mode": "live",
            "window_id": grant.window_id,
            "status": result.status,
            "stop_reason": result.stop_reason,
            "observer_error": result.observer_error,
            "first_choice": first,
            "parse_failure": parse_failure,
            "result": result.model_dump(mode="json"),
            "calls": [
                {
                    "request_id": reply.request_id,
                    "returned_model": reply.returned_model,
                    "usage": None if reply.usage is None else reply.usage.__dict__,
                    "latency_ms": reply.latency_ms,
                    "cost_estimate": None
                    if reply.cost_estimate is None
                    else str(reply.cost_estimate),
                    "stop_required": reply.stop_required,
                    "error_code": reply.error_code,
                    "evidence_mode": reply.evidence_mode,
                }
                for reply in adapter.replies
            ],
            "ledger": str(arguments.ledger),
            "key_read": True,
        }
    )
    return 0 if result.status == "complete" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R5 A3 Agent 演示与 G5 预检（默认离线）")
    parser.add_argument("--scenario", choices=SCENARIOS, default="cross-domain")
    parser.add_argument("--live", action="store_true", help="窗口内真实模型入口")
    parser.add_argument("--preflight", action="store_true", help="A3 专用预检；不发起请求")
    parser.add_argument("--grant", type=Path, default=None)
    parser.add_argument("--key-file", type=Path, default=None)
    parser.add_argument("--pricing", type=Path, default=None)
    parser.add_argument("--ledger", type=Path, default=DEFAULT_LEDGER_PATH)
    args = parser.parse_args(argv)
    if args.preflight and args.live:
        parser.error("--preflight 与 --live 互斥")
    if args.preflight:
        return _preflight(args)
    if args.live:
        return _live(args)
    report = run(args.scenario)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    sys.exit(main())
