"""R5 A3 合同：工具调用信封、利润工具结果、轨迹与运行级 AgentResult。纯模型，无 I/O。"""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Annotated, Literal, Protocol, Self
from uuid import UUID

from pydantic import Field, TypeAdapter, ValidationError, model_validator

from commerceops.application.commerce.contracts import Timezone as CommerceTimezone
from commerceops.application.commerce.readonly_inquiry_contracts import (
    Claim,
    Context,
    Final,
    InventoryArgs,
    InventoryCall,
    Key,
    OrdersArgs,
    OrdersCall,
    ProductMatch,
    ProductsArgs,
    ProductsCall,
    ProvenanceEntry,
    ReadResult,
    ReportsCall,
    Strict,
    TurnBudget,
    Window,
)
from commerceops.application.commerce.readonly_inquiry_executor import Outcome
from commerceops.application.commerce.readonly_inquiry_service_contracts import (
    ResultPayload,
    TraceRead,
)
from commerceops.application.r5 import contracts as dto

Domain = Literal["profit", "orders", "inventory", "catalog", "reports"]
Effect = Literal["read", "simulate", "draft"]
AgentToolName = Literal[
    "commerce.read_products",
    "commerce.read_orders",
    "commerce.read_inventory",
    "reports.read",
    "r5.read_profit",
]
# C-05：模型可见副作用仅此三类；写/确认/裁决/处置永远不是可注册效果。
ALLOWED_EFFECTS: frozenset[str] = frozenset({"read", "simulate", "draft"})
FORBIDDEN_EFFECTS: frozenset[str] = frozenset(
    {"write", "confirm", "decision", "resolve", "approve", "execute", "delete"}
)
FORBIDDEN_NAME_TOKENS: tuple[str, ...] = (
    "write",
    "confirm",
    "approve",
    "approval",
    "decision",
    "resolve",
    "execute",
    "delete",
)
AgentStatus = Literal[
    "complete",
    "clarify",
    "unsupported",
    "insufficient_evidence",
    "invalid_response",
    "source_incomplete",
    "access_denied",
    "budget_exceeded",
    "timeout",
    "tool_denied",
]
ModelFailureCode = Literal[
    "U01_NOT_EFFECTIVE",
    "MODEL_TIMEOUT",
    "MODEL_BUDGET_DENIED",
    "MODEL_UNAVAILABLE",
    "MODEL_INVALID",
    "MODEL_PROFILE_DENIED",
    "MODEL_INPUT_LIMIT",
    "MODEL_OUTPUT_LIMIT",
    "ADMISSION_FAILED",
]
ProfitMetric = Literal[
    "net_sales",
    "cogs",
    "marketplace_fees",
    "inbound_freight_allocated",
    "known_subtotal",
    "contribution",
    "completeness",
]
PROFIT_TOOL = "r5.read_profit"
INQUIRY_NAMES: frozenset[str] = frozenset(
    {"commerce.read_products", "commerce.read_orders", "commerce.read_inventory", "reports.read"}
)
# U-01 补充单 §2：G5 模型可见集合固定 4 个；reports.read/get_source_health 不暴露。
ModelToolName = Literal[
    "get_product_identity",
    "get_orders_summary",
    "get_inventory_position",
    "get_profit_breakdown",
]
MODEL_TOOL_NAMES: tuple[ModelToolName, ...] = (
    "get_product_identity",
    "get_orders_summary",
    "get_inventory_position",
    "get_profit_breakdown",
)
MODEL_TOOL_MAP: dict[str, AgentToolName] = {
    "get_product_identity": "commerce.read_products",
    "get_orders_summary": "commerce.read_orders",
    "get_inventory_position": "commerce.read_inventory",
    "get_profit_breakdown": "r5.read_profit",
}


class ModelPortError(RuntimeError):
    """模型端口失败固定码；不回显 provider 文本。"""

    def __init__(self, code: ModelFailureCode) -> None:
        self.code = code
        super().__init__(code)


class ToolCapacityExceeded(RuntimeError):
    """工具行容量超限：必须以 budget_exceeded 终止，不得伪装成来源不完整。"""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class ProfitArgs(Strict):
    shop_key: dto.ShopKey
    period_from: date
    period_to: date
    skus: tuple[dto.SkuKey, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.period_from > self.period_to:
            raise ValueError("PERIOD_ORDER")
        if len(set(self.skus)) != len(self.skus):
            raise ValueError("DUPLICATE_SKU")
        return self


class ProfitCall(Strict):
    tool_call_id: Key
    name: Literal["r5.read_profit"]
    args: ProfitArgs


AgentCall = Annotated[
    ProductsCall | OrdersCall | InventoryCall | ReportsCall | ProfitCall,
    Field(discriminator="name"),
]


class ModelProductsCall(Strict):
    tool_call_id: Key
    name: Literal["get_product_identity"]
    args: ProductsArgs


class ModelWindow(Strict):
    """模型可见时间窗：naive 按 UTC 归一化，aware 原样保留；内部 Window 仍严格。"""

    start: datetime
    end: datetime

    def _normalized(self) -> tuple[datetime, datetime]:
        start = self.start if self.start.utcoffset() is not None else self.start.replace(tzinfo=UTC)
        end = self.end if self.end.utcoffset() is not None else self.end.replace(tzinfo=UTC)
        return start, end

    @model_validator(mode="after")
    def valid(self) -> Self:
        start, end = self._normalized()
        if start >= end:
            raise ValueError("INVALID_WINDOW")
        return self

    def to_window(self) -> Window:
        start, end = self._normalized()
        return Window(start=start, end=end)


class ModelOrdersArgs(Strict):
    skus: tuple[Key, ...] = Field(min_length=1, max_length=100)
    windows: tuple[ModelWindow, ...] = Field(min_length=1, max_length=2)


class ModelOrdersCall(Strict):
    tool_call_id: Key
    name: Literal["get_orders_summary"]
    args: ModelOrdersArgs


class ModelInventoryCall(Strict):
    tool_call_id: Key
    name: Literal["get_inventory_position"]
    args: InventoryArgs


class ModelProfitCall(Strict):
    tool_call_id: Key
    name: Literal["get_profit_breakdown"]
    args: ProfitArgs


ModelCall = Annotated[
    ModelProductsCall | ModelOrdersCall | ModelInventoryCall | ModelProfitCall,
    Field(discriminator="name"),
]


def canonical_call(call: ModelCall | object) -> AgentCall:
    """模型可见名 → 内部注册名；参数对象原样复用，未知名一律拒绝。"""

    if isinstance(call, ModelProductsCall):
        return ProductsCall(
            tool_call_id=call.tool_call_id, name="commerce.read_products", args=call.args
        )
    if isinstance(call, ModelOrdersCall):
        return OrdersCall(
            tool_call_id=call.tool_call_id,
            name="commerce.read_orders",
            args=OrdersArgs(
                skus=call.args.skus,
                windows=tuple(window.to_window() for window in call.args.windows),
            ),
        )
    if isinstance(call, ModelInventoryCall):
        return InventoryCall(
            tool_call_id=call.tool_call_id, name="commerce.read_inventory", args=call.args
        )
    if isinstance(call, ModelProfitCall):
        return ProfitCall(tool_call_id=call.tool_call_id, name="r5.read_profit", args=call.args)
    raise ValueError("UNKNOWN_MODEL_TOOL")


class ToolRequest(Strict):
    kind: Literal["call_tool"]
    intent: Literal["readonly_inquiry"]
    based_on: tuple[Key, ...] = Field(default=(), max_length=4)
    call: ModelCall


AGENT_CHOICE: TypeAdapter[ToolRequest | Final] = TypeAdapter(
    Annotated[ToolRequest | Final, Field(discriminator="kind")]
)
# 有界容忍：仅接受整段（strip 后）纯 JSON，或恰好一层 ```json 围栏且块外无其他字符。
FENCE_PATTERN = re.compile(r"^```json\n(.*)\n```$", re.DOTALL)
EXCERPT_LIMIT = 2048


def _json_text(raw: str) -> str:
    text = raw.strip()
    matched = FENCE_PATTERN.fullmatch(text)
    if matched is not None:
        text = matched.group(1).strip()
    return text


def parse_agent_choice(raw: str) -> ToolRequest | Final:
    """严格解析模型输出：限长、拒绝重复键、单层 json 围栏容忍、按 kind 判别。"""

    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for name, value in pairs:
            if name in result:
                raise ValueError("DUPLICATE_JSON_KEY")
            result[name] = value
        return result

    if len(raw.encode()) > 65_536:
        raise ValueError("RESPONSE_TOO_LARGE")
    text = _json_text(raw)
    json.loads(text, object_pairs_hook=unique)
    return AGENT_CHOICE.validate_json(text)


@dataclass(frozen=True)
class ParseFailure:
    """解析失败的有界证据：纯数据，不含 traceback/密钥/提示词。"""

    excerpt: str
    error: str


def parse_failure(raw: str, exc: Exception) -> ParseFailure:
    excerpt = raw[:EXCERPT_LIMIT]
    if isinstance(exc, ValidationError):
        parts = [
            f"{error.get('type')}@{'.'.join(str(part) for part in error.get('loc', ()))}"
            for error in exc.errors()[:9]
        ]
        error = "; ".join(parts)[:512] or "VALIDATION_ERROR"
    elif isinstance(exc, json.JSONDecodeError):
        error = f"JSONDecodeError: line {exc.lineno} column {exc.colno}"
    else:
        error = f"{type(exc).__name__}: {str(exc)[:256]}"
    return ParseFailure(excerpt=excerpt, error=error)


class ProfitFact(Strict):
    evidence_id: Key
    metric: ProfitMetric
    period: Window
    as_of: datetime
    value: Annotated[str, Field(max_length=80)] | None
    unit: Key
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None = None
    quality_flags: tuple[Key, ...] = ()

    @model_validator(mode="after")
    def aware(self) -> Self:
        if self.as_of.utcoffset() is None:
            raise ValueError("INVALID_AS_OF")
        return self


class ProfitResult(Strict):
    """利润工具结果：数值为后端绑定事实；PARTIAL 时贡献整项为 None 并列出未知分量。"""

    tool_call_id: Key
    shop_key: Key
    shop_id: Key
    source_binding: Key
    snapshot_id: Key
    as_of: datetime
    complete: bool
    quality_flags: tuple[Key, ...] = ()
    scanned_rows: int = Field(ge=0)
    sku_keys: tuple[Key, ...] = Field(max_length=100)
    sku_labels: dict[Key, Key] = Field(default_factory=dict, max_length=100)
    facts: tuple[ProfitFact, ...] = Field(default=(), max_length=100)
    provenance: tuple[ProvenanceEntry, ...] = Field(default=(), max_length=8)
    contribution: dto.ProfitContribution | None = None

    @model_validator(mode="after")
    def bound(self) -> Self:
        if self.as_of.utcoffset() is None:
            raise ValueError("INVALID_AS_OF")
        if not set(self.sku_labels) <= set(self.sku_keys):
            raise ValueError("LABEL_BINDING")
        if self.contribution is not None and self.contribution.shop_key != self.shop_key:
            raise ValueError("CONTRIBUTION_SHOP_MISMATCH")
        return self


class SummaryFact(Strict):
    evidence_id: Key
    metric: Key
    sku_key: Key | None = None
    sku_label: Key | None = None
    value: Annotated[str, Field(max_length=80)] | None = None
    unit: Key
    currency: str | None = None
    quality_flags: tuple[Key, ...] = ()


class ToolSummary(Strict):
    """模型可见投影（C-05）：名称必须使用 U-01 §2 可见名，不含内部注册名。"""

    tool_call_id: Key
    name: ModelToolName
    domain: Domain
    status: Literal["ok", "partial"]
    snapshot_id: Key
    as_of: datetime
    scanned_rows: int = Field(ge=0)
    quality_flags: tuple[Key, ...] = ()
    sku_keys: tuple[Key, ...] = Field(default=(), max_length=100)
    products: tuple[ProductMatch, ...] = Field(default=(), max_length=100)
    facts: tuple[SummaryFact, ...] = Field(default=(), max_length=100)


def summarize(
    result: ReadResult | ProfitResult, name: ModelToolName, domain: Domain
) -> ToolSummary:
    flags = tuple(result.quality_flags)
    # status 描述结果是否带业务质量标记：PARTIAL 贡献等已知质量标记 → "partial"；
    # 传输失败（complete=False）不会进入摘要（loop 先停）。
    status: Literal["ok", "partial"] = "ok" if result.complete and not flags else "partial"
    if isinstance(result, ProfitResult):
        facts = tuple(
            SummaryFact(
                evidence_id=fact.evidence_id,
                metric=fact.metric,
                value=fact.value,
                unit=fact.unit,
                currency=fact.currency,
                quality_flags=fact.quality_flags,
            )
            for fact in result.facts
        )
        return ToolSummary(
            tool_call_id=result.tool_call_id,
            name=name,
            domain=domain,
            status=status,
            snapshot_id=result.snapshot_id,
            as_of=result.as_of,
            scanned_rows=result.scanned_rows,
            quality_flags=flags,
            sku_keys=result.sku_keys,
            facts=facts,
        )
    facts = tuple(
        SummaryFact(
            evidence_id=fact.evidence_id,
            metric=fact.metric,
            sku_key=fact.sku_key,
            value=fact.value,
            unit=fact.unit,
            currency=fact.currency,
            quality_flags=fact.quality_flags,
        )
        for fact in result.facts
    )
    return ToolSummary(
        tool_call_id=result.tool_call_id,
        name=name,
        domain=domain,
        status=status,
        snapshot_id=result.snapshot_id,
        as_of=result.as_of,
        scanned_rows=result.scanned_rows,
        quality_flags=flags,
        sku_keys=result.sku_keys,
        products=result.products,
        facts=facts,
    )


class AgentTrace(TraceRead):
    name: AgentToolName  # type: ignore[assignment]
    domain: Domain
    based_on: tuple[Key, ...] = Field(default=(), max_length=4)
    result_ref: Key


class AgentContext(Strict):
    request_id: Key
    principal_id: Key
    organization_id: Key
    shop_id: Key
    identity_id: Key
    auth_version: int = Field(ge=1)
    source_binding: Key
    profit_binding: Key
    question: str = Field(min_length=1, max_length=2000)
    shop_key: dto.ShopKey
    period_from: date
    period_to: date
    timezone: CommerceTimezone
    initial_skus: tuple[Key, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.period_from > self.period_to:
            raise ValueError("PERIOD_ORDER")
        if len(set(self.initial_skus)) != len(self.initial_skus):
            raise ValueError("DUPLICATE_SKU")
        return self

    def to_inquiry(self) -> Context:
        return Context(
            request_id=self.request_id,
            principal_id=self.principal_id,
            organization_id=self.organization_id,
            shop_id=self.shop_id,
            identity_id=self.identity_id,
            auth_version=self.auth_version,
            source_binding=self.source_binding,
            question=self.question,
        )


class AgentIdentityPort(Protocol):
    async def authorize(self, context: AgentContext, call: AgentCall | None) -> bool: ...

    async def permits(self, context: AgentContext, permission: str) -> bool: ...


class AgentChoicePort(Protocol):
    evidence_mode: Literal["offline_stub", "actual_provider"]

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str: ...


class AgentToolPort(Protocol):
    async def read(
        self, context: AgentContext, call: AgentCall, *, deadline: float, rows_remaining: int
    ) -> ReadResult | ProfitResult: ...


@dataclass(frozen=True)
class AgentOutcome:
    status: AgentStatus
    run_id: UUID
    model_calls: int
    tool_calls: int
    scanned_rows: int
    traces: tuple[AgentTrace, ...]
    budget: TurnBudget
    results: tuple[ReadResult | ProfitResult, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    claims: tuple[Claim, ...] = ()
    clarification_options: tuple[ProductMatch, ...] = ()
    provenance_summary: tuple[ProvenanceEntry, ...] = ()
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"
    turn_id: int = 1
    stop_reason: str | None = None
    observer_error: str | None = None


class AgentResult(ResultPayload):
    """C-06 运行级结果：继承 M3 信封，逐字段启用 A3 的加法扩展。"""

    run_id: UUID
    turn_id: Literal[1] = 1
    provenance_summary: tuple[ProvenanceEntry, ...] = Field(max_length=8)
    budget: TurnBudget
    workflow_version: Literal["r5-agent-v1"] = "r5-agent-v1"  # type: ignore[assignment]
    evidence_mode: Literal["offline_stub", "actual_provider"] = "offline_stub"  # type: ignore[assignment]
    traces: tuple[AgentTrace, ...] = Field(max_length=4)
    profit_results: tuple[ProfitResult, ...] = Field(default=(), max_length=4)
    stop_reason: str | None = None
    observer_error: str | None = None

    @model_validator(mode="after")
    def agent_disclosure(self) -> Self:
        trace_ids = {trace.tool_call_id for trace in self.traces}
        profit_ids = [result.tool_call_id for result in self.profit_results]
        if len(set(profit_ids)) != len(profit_ids):
            raise ValueError("PROFIT_TRACE_BINDING")
        if any(identifier not in trace_ids for identifier in profit_ids):
            raise ValueError("PROFIT_TRACE_BINDING")
        if any(not result.complete for result in self.profit_results):
            raise ValueError("PROFIT_INCOMPLETE_DISCLOSURE")
        if self.status != "complete" and self.profit_results:
            raise ValueError("FAILURE_DISCLOSURE")
        if self.status == "complete":
            bound = {result.tool_call_id for result in self.results} | set(profit_ids)
            if bound != trace_ids:
                raise ValueError("TRACE_RESULT_BINDING")
        return self

    @classmethod
    def from_agent_outcome(cls, value: AgentOutcome) -> "AgentResult":
        return cls(
            status=value.status,
            run_id=value.run_id,
            turn_id=1,
            model_calls=value.model_calls,
            tool_calls=value.tool_calls,
            scanned_rows=value.scanned_rows,
            traces=value.traces,
            results=tuple(result for result in value.results if isinstance(result, ReadResult)),
            profit_results=tuple(
                result for result in value.results if isinstance(result, ProfitResult)
            ),
            evidence_refs=value.evidence_refs,
            claims=value.claims,
            clarification_options=value.clarification_options,
            provenance_summary=value.provenance_summary,
            budget=value.budget,
            evidence_mode=value.evidence_mode,
            stop_reason=value.stop_reason,
            observer_error=value.observer_error,
        )

    def outcome(self) -> "Outcome":
        # M3 询单 Outcome 不承载 A3 结果；显式拒绝而不是静默降级。
        raise TypeError("AGENT_RESULT_NOT_INQUIRY_OUTCOME")

    @classmethod
    def from_outcome(cls, value: Outcome) -> "AgentResult":
        raise TypeError("AGENT_RESULT_REQUIRES_AGENT_OUTCOME")

    @classmethod
    def safe_failure(cls, known: ResultPayload | None) -> "AgentResult":
        raise TypeError("AGENT_RESULT_NOT_INQUIRY_OUTCOME")


def evidence_key(*parts: object) -> str:
    encoded = json.dumps(parts, sort_keys=True, ensure_ascii=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()
