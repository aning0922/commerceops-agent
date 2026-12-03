"""A3 单轮多步编排：服务端逐步复核权限、预算与轨迹；失败即停，不静默截断。"""

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from functools import partial
from time import monotonic
from typing import TypeVar, cast
from uuid import UUID

from commerceops.application.commerce.readonly_inquiry_contracts import (
    Fact,
    Final,
    InventoryCall,
    OrdersCall,
    ProductMatch,
    ProductsCall,
    ProvenanceEntry,
    ProvenanceKind,
    ReadResult,
    ReportsCall,
    TurnBudget,
    Window,
)
from commerceops.application.r5.agent.contracts import (
    ALLOWED_EFFECTS,
    AgentCall,
    AgentChoicePort,
    AgentContext,
    AgentIdentityPort,
    AgentOutcome,
    AgentStatus,
    AgentTrace,
    ModelPortError,
    ParseFailure,
    ProfitCall,
    ProfitFact,
    ProfitResult,
    ToolCapacityExceeded,
    ToolRequest,
    ToolSummary,
    canonical_call,
    parse_agent_choice,
    parse_failure,
    summarize,
)
from commerceops.application.r5.agent.registry import ToolRegistry

T = TypeVar("T")
MODEL_STOP_REASONS: dict[str, tuple[AgentStatus, str]] = {
    "MODEL_BUDGET_DENIED": (
        "budget_exceeded",
        "budget_exceeded.model_port.MODEL_BUDGET_DENIED",
    ),
    "MODEL_TIMEOUT": ("timeout", "timeout.model_port.MODEL_TIMEOUT"),
    "U01_NOT_EFFECTIVE": (
        "access_denied",
        "access_denied.model_port.U01_NOT_EFFECTIVE",
    ),
    "MODEL_PROFILE_DENIED": (
        "invalid_response",
        "invalid_response.model_port.MODEL_PROFILE_DENIED",
    ),
    "MODEL_UNAVAILABLE": (
        "invalid_response",
        "invalid_response.model_port.MODEL_UNAVAILABLE",
    ),
    "MODEL_INVALID": (
        "invalid_response",
        "invalid_response.model_port.MODEL_INVALID",
    ),
    "MODEL_INPUT_LIMIT": (
        "invalid_response",
        "invalid_response.model_port.MODEL_INPUT_LIMIT",
    ),
    "MODEL_OUTPUT_LIMIT": (
        "invalid_response",
        "invalid_response.model_port.MODEL_OUTPUT_LIMIT",
    ),
    "ADMISSION_FAILED": (
        "invalid_response",
        "invalid_response.model_port.ADMISSION_FAILED",
    ),
}
MODEL_STOP_FALLBACK: tuple[AgentStatus, str] = (
    "invalid_response",
    "invalid_response.model_port.MODEL_INVALID",
)


@dataclass(frozen=True)
class TurnLimits:
    """不得宽于 M3 合同上限（model≤3 / tool≤4 / rows≤10k / deadline≤60s）。"""

    model_calls: int = 3
    tool_calls: int = 4
    scanned_rows: int = 10_000
    deadline_seconds: float = 60.0

    def __post_init__(self) -> None:
        if type(self.model_calls) is not int or not 1 <= self.model_calls <= 3:
            raise ValueError("INVALID_MODEL_LIMIT")
        if type(self.tool_calls) is not int or not 0 <= self.tool_calls <= 4:
            raise ValueError("INVALID_TOOL_LIMIT")
        if type(self.scanned_rows) is not int or not 1 <= self.scanned_rows <= 10_000:
            raise ValueError("INVALID_ROW_LIMIT")
        if (
            not isinstance(self.deadline_seconds, (int, float))
            or isinstance(self.deadline_seconds, bool)
            or not 0 < self.deadline_seconds <= 60
        ):
            raise ValueError("INVALID_DEADLINE")


CONTRACT_LIMITS = TurnLimits()


class Stop(ValueError):
    """终止携带固定状态与精确触发点原因码（一码一点，不合并）。"""

    def __init__(self, status: AgentStatus, reason: str) -> None:
        self.status = status
        self.reason = reason
        super().__init__(f"{status}:{reason}")


@dataclass(frozen=True)
class FactView:
    metric: str
    sku_key: str | None
    currency: str | None
    unit: str
    window: Window | None


def fact_view(fact: ProfitFact | Fact) -> FactView:
    if isinstance(fact, ProfitFact):
        return FactView(fact.metric, None, fact.currency, fact.unit, fact.period)
    return FactView(fact.metric, fact.sku_key, fact.currency, fact.unit, fact.window)


def facts_of(result: ReadResult | ProfitResult) -> tuple[ProfitFact | Fact, ...]:
    return tuple(result.facts)


def provenance_entries(
    results: Sequence[ReadResult | ProfitResult],
) -> tuple[ProvenanceEntry, ...]:
    counts: dict[str, int] = {}
    for result in results:
        if isinstance(result, ProfitResult):
            for entry in result.provenance:
                counts[entry.kind] = counts.get(entry.kind, 0) + entry.count
        else:
            known = len(result.facts) + len(result.products)
            if known:
                counts["synthetic"] = counts.get("synthetic", 0) + known
    return tuple(
        ProvenanceEntry(kind=cast(ProvenanceKind, kind), count=count)
        for kind, count in sorted(counts.items())
    )


async def run_turn(
    context: AgentContext,
    chooser: AgentChoicePort,
    identity: AgentIdentityPort,
    registry: ToolRegistry,
    *,
    run_id: UUID,
    limits: TurnLimits = CONTRACT_LIMITS,
    clock: Callable[[], float] = monotonic,
    on_choice: Callable[[ToolRequest | Final], None] | None = None,
    diagnostics: Callable[[ParseFailure], None] | None = None,
) -> AgentOutcome:
    start = clock()
    deadline = start + limits.deadline_seconds
    mode = chooser.evidence_mode
    if mode not in ("offline_stub", "actual_provider"):
        mode = "offline_stub"
    models = tools = rows = 0
    observer_error: str | None = None
    traces: list[AgentTrace] = []
    results: list[ReadResult | ProfitResult] = []
    summaries: list[ToolSummary] = []
    ids: set[str] = set()
    skus: set[str] = set()
    windows: list[Window] = []
    executed: list[AgentCall] = []
    counts: dict[str, int] = {}

    def budget() -> TurnBudget:
        return TurnBudget(
            model_calls_limit=limits.model_calls,
            tool_calls_limit=limits.tool_calls,
            elapsed_ms=max(0, int((clock() - start) * 1000)),
        )

    async def bounded(operation: Callable[[], Awaitable[T]]) -> T:
        remaining = deadline - clock()
        if remaining <= 0:
            raise Stop("timeout", "timeout.before_operation")
        async with asyncio.timeout(remaining):
            value = await operation()
        if clock() >= deadline:
            raise Stop("timeout", "timeout.after_operation")
        return value

    async def authorize(call: AgentCall | None = None) -> None:
        if not await bounded(lambda: identity.authorize(context, call)):
            raise Stop("access_denied", "access_denied.identity")

    def bounds(new_skus: tuple[str, ...], new_windows: tuple[Window, ...]) -> None:
        skus.update(new_skus)
        windows.extend(new_windows)
        if len(skus) > 100:
            raise Stop("budget_exceeded", "budget.skus")
        if windows and max(w.end for w in windows) - min(w.start for w in windows) > timedelta(
            days=30
        ):
            raise Stop("budget_exceeded", "budget.window_span")

    def outcome(
        status: AgentStatus,
        reason: str | None = None,
        final: Final | None = None,
        options: tuple[ProductMatch, ...] = (),
    ) -> AgentOutcome:
        return AgentOutcome(
            status=status,
            run_id=run_id,
            model_calls=models,
            tool_calls=tools,
            scanned_rows=rows,
            traces=tuple(traces),
            budget=budget(),
            results=tuple(results) if final is not None else (),
            evidence_refs=final.evidence_refs if final is not None else (),
            claims=final.claims if final is not None else (),
            clarification_options=options,
            provenance_summary=provenance_entries(results) if final is not None else (),
            evidence_mode=mode,
            stop_reason=reason,
            observer_error=observer_error,
        )

    def known_facts() -> dict[str, FactView]:
        return {
            fact.evidence_id: fact_view(fact) for result in results for fact in facts_of(result)
        }

    def valid_claims(final: Final) -> None:
        known = known_facts()
        if len(set(final.evidence_refs)) != len(final.evidence_refs):
            raise Stop("invalid_response", "invalid_response.evidence_duplicate")
        if not set(final.evidence_refs) <= known.keys():
            raise Stop("insufficient_evidence", "insufficient_evidence.unknown_refs")
        if {ref for claim in final.claims for ref in claim.refs} != set(final.evidence_refs):
            raise Stop("invalid_response", "invalid_response.claims_mismatch")
        for claim in final.claims:
            if claim.kind == "compare":
                first, second = (known[ref] for ref in claim.refs)
                if (
                    first.window is None
                    or second.window is None
                    or first.metric != second.metric
                    or first.sku_key is None
                    or second.sku_key is None
                    or first.sku_key != second.sku_key
                    or first.currency != second.currency
                    or first.unit != second.unit
                    or first.window == second.window
                    or min(first.window.end, second.window.end)
                    > max(first.window.start, second.window.start)
                ):
                    raise Stop("invalid_response", "invalid_response.compare")

    try:
        # 即使上游用 model_construct/copy 构造，也重新校验上下文。
        context = AgentContext.model_validate_json(context.model_dump_json())
        for _ in range(limits.model_calls):
            await authorize()
            for old_call in executed:
                await authorize(old_call)
            models += 1
            try:
                raw = await bounded(lambda: chooser.choose(context, tuple(summaries)))
            except ModelPortError as exc:
                status, reason = MODEL_STOP_REASONS.get(exc.code, MODEL_STOP_FALLBACK)
                raise Stop(status, reason) from None
            try:
                choice = parse_agent_choice(raw)
            except Exception as exc:
                # 解析失败只带出有界证据（≤2048 字符摘录+错误摘要），不写文件。
                if diagnostics is not None:
                    try:
                        diagnostics(parse_failure(raw, exc))
                    except Exception:
                        observer_error = observer_error or "CALLBACK_ERROR"
                raise Stop("invalid_response", "invalid_response.parse") from None
            if on_choice is not None:
                # 只暴露已解析的选择（不传 context/原始文本/提示词）；回调异常
                # 独立隔离：不得改变 status/reason，也不得静默——记录固定码。
                try:
                    on_choice(choice)
                except Exception:
                    observer_error = observer_error or "CALLBACK_ERROR"
            if isinstance(choice, Final):
                await authorize()
                for old_call in executed:
                    await authorize(old_call)
                valid_claims(choice)
                if choice.intent != "readonly_inquiry":
                    return outcome(choice.intent)
                if not choice.evidence_refs:
                    raise Stop("insufficient_evidence", "insufficient_evidence.empty_refs")
                return outcome("complete", final=choice)
            if not isinstance(choice, ToolRequest):
                raise Stop("invalid_response", "invalid_response.choice_kind")
            if models == limits.model_calls:
                raise Stop("budget_exceeded", "budget.model_calls")
            if tools + 1 > limits.tool_calls:
                raise Stop("budget_exceeded", "budget.tool_calls")
            # 模型只使用 U-01 §2 的可见名；执行身份一律映射回内部注册名。
            call = canonical_call(choice.call)
            binding = registry.get(call.name)
            if binding is None or binding.spec.effect not in ALLOWED_EFFECTS:
                raise Stop("tool_denied", "tool_denied.registry")
            # 工具声明的 permission 由服务端身份端口复核；声明本身不构成授权。
            if not await bounded(partial(identity.permits, context, binding.spec.permission)):
                raise Stop("tool_denied", "tool_denied.permission")
            if counts.get(call.name, 0) + 1 > binding.spec.max_calls_per_turn:
                raise Stop("budget_exceeded", "budget.tool_repeat")
            based = set(choice.based_on)
            if len(based) != len(choice.based_on) or not based <= ids:
                raise Stop("invalid_response", "invalid_response.based_on")
            if isinstance(call, (OrdersCall, InventoryCall, ProfitCall)):
                bounds(call.args.skus, call.args.windows if isinstance(call, OrdersCall) else ())
            if isinstance(call, ProfitCall):
                # 利润期间必须落在上下文期间内，且跨度 ≤30 天（与窗口上界一致）。
                if (
                    call.args.period_from < context.period_from
                    or call.args.period_to > context.period_to
                    or (call.args.period_to - call.args.period_from).days > 30
                ):
                    raise Stop("invalid_response", "invalid_response.profit_period")
            if isinstance(call, OrdersCall) and rows >= limits.scanned_rows:
                raise Stop("budget_exceeded", "budget.rows_exhausted")
            await authorize(call)
            try:
                result = await bounded(
                    partial(
                        binding.port.read,
                        context,
                        call,
                        deadline=deadline,
                        rows_remaining=limits.scanned_rows - rows,
                    )
                )
            except ToolCapacityExceeded:
                raise Stop("budget_exceeded", "budget.tool_capacity") from None
            result = (
                ProfitResult.model_validate_json(result.model_dump_json())
                if isinstance(result, ProfitResult)
                else ReadResult.model_validate_json(result.model_dump_json())
            )
            if isinstance(result, ReadResult):
                if (
                    result.shop_id != context.shop_id
                    or result.source_binding != context.source_binding
                    or result.tool_call_id != call.tool_call_id
                ):
                    raise Stop("invalid_response", "invalid_response.result_binding")
                if isinstance(call, (InventoryCall, OrdersCall)) and not set(
                    result.sku_keys
                ) <= set(call.args.skus):
                    raise Stop("invalid_response", "invalid_response.result_skus")
                if isinstance(call, OrdersCall) and result.windows != call.args.windows:
                    raise Stop("invalid_response", "invalid_response.result_windows")
                if isinstance(call, ReportsCall) and result.report_id != call.args.report_id:
                    raise Stop("invalid_response", "invalid_response.result_report")
            else:
                if (
                    result.shop_id != context.shop_id
                    or result.shop_key != context.shop_key
                    or result.source_binding != context.profit_binding
                    or result.tool_call_id != call.tool_call_id
                ):
                    raise Stop("invalid_response", "invalid_response.result_profit_binding")
            if result.scanned_rows > binding.spec.max_rows_per_call:
                raise Stop("budget_exceeded", "budget.rows_per_call")
            rows += result.scanned_rows
            bounded_skus = result.sku_keys
            observed_windows = result.windows if isinstance(result, ReadResult) else ()
            bounds(bounded_skus, observed_windows)
            if rows > limits.scanned_rows:
                raise Stop("budget_exceeded", "budget.rows_total")
            if not result.complete:
                raise Stop("source_incomplete", "source_incomplete.result")
            if isinstance(call, ProductsCall):
                products = cast(ReadResult, result).products
                if len(products) > 1:
                    await authorize(call)
                    return outcome("clarify", options=products)
                if not products:
                    raise Stop("insufficient_evidence", "insufficient_evidence.no_products")
            previous = {fact.evidence_id for old in results for fact in facts_of(old)}
            incoming = [fact.evidence_id for fact in facts_of(result)]
            if len(set(incoming)) != len(incoming) or previous.intersection(incoming):
                raise Stop("invalid_response", "invalid_response.fact_duplicate")
            # 撤权后的结果不得进入下一轮模型输入。
            await authorize(call)
            ids.add(call.tool_call_id)
            tools += 1
            counts[call.name] = counts.get(call.name, 0) + 1
            traces.append(
                AgentTrace(
                    tool_call_id=call.tool_call_id,
                    name=call.name,
                    args_hash=hashlib.sha256(call.args.model_dump_json().encode()).hexdigest(),
                    domain=binding.spec.domain,
                    based_on=choice.based_on,
                    result_ref=result.snapshot_id,
                )
            )
            results.append(result)
            # 进入模型 prompt 的摘要只使用模型可见名；内部名仅保留在 trace/后端。
            summaries.append(summarize(result, choice.call.name, binding.spec.domain))
            executed.append(call)
        raise Stop("budget_exceeded", "budget.loop_exhausted")
    except Stop as exc:
        return outcome(exc.status, reason=exc.reason)
    except TimeoutError:
        return outcome("timeout", reason="timeout.exception")
    except Exception:
        return outcome("invalid_response", reason="invalid_response.unexpected")
