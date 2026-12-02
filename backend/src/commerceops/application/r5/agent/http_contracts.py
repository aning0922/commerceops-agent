"""M-04 HTTP 合同：单轮 Agent 请求与严格响应视图；纯模型，无 I/O。"""

from datetime import date, datetime
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from commerceops.application.commerce.readonly_inquiry_contracts import Claim, TurnBudget
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.agent.contracts import (
    AgentResult,
    AgentStatus,
    AgentTrace,
)
from commerceops.application.v4_demo.contracts import Contract, Timestamp

TURN_SCHEMA: Literal["r5-agent-v1"] = "r5-agent-v1"


class AgentTurnRequest(Contract):
    """只读单轮请求；skus 缺省时由服务端以会话上下文（夹具）SKU 补齐。"""

    shop_key: dto.ShopKey
    question: str = Field(min_length=1, max_length=2000)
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


class AgentTurnResponse(Contract):
    """契约字段全集；不携带 results/权威数值，claims 与 evidence_refs 由引擎给出。"""

    schema_version: Literal["r5-agent-v1"] = TURN_SCHEMA
    server_time: Timestamp
    trace_id: UUID
    status: AgentStatus
    run_id: UUID
    model_calls: int = Field(ge=0, le=3)
    tool_calls: int = Field(ge=0, le=4)
    scanned_rows: int = Field(ge=0)
    evidence_mode: Literal["offline_stub", "actual_provider"]
    traces: tuple[AgentTrace, ...] = Field(max_length=4)
    claims: tuple[Claim, ...] = Field(max_length=100)
    evidence_refs: tuple[str, ...] = Field(max_length=100)
    budget: TurnBudget
    stop_reason: str | None = None
    observer_error: str | None = None

    @classmethod
    def from_result(
        cls, value: AgentResult, *, server_time: datetime, trace_id: UUID
    ) -> "AgentTurnResponse":
        return cls(
            server_time=server_time,
            trace_id=trace_id,
            status=value.status,
            run_id=value.run_id,
            model_calls=value.model_calls,
            tool_calls=value.tool_calls,
            scanned_rows=value.scanned_rows,
            evidence_mode=value.evidence_mode,
            traces=value.traces,
            claims=value.claims,
            evidence_refs=value.evidence_refs,
            budget=value.budget,
            stop_reason=value.stop_reason,
            observer_error=value.observer_error,
        )
