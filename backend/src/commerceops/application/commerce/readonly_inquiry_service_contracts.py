"""Strict inquiry Web/persistence DTOs; server-only source and offline mode."""

from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, model_validator
from pydantic.json_schema import SkipJsonSchema

from commerceops.application.commerce.readonly_inquiry_contracts import (
    Claim,
    ProductMatch,
    ProvenanceEntry,
    ReadResult,
    Strict,
    TurnBudget,
    Window,
)
from commerceops.application.commerce.readonly_inquiry_executor import Outcome, Trace

WORKFLOW: Literal["p6-readonly-inquiry-v1"] = "p6-readonly-inquiry-v1"
KIND = "readonly_inquiry"


class CreateInquiry(Strict):
    schema_version: Literal["p6-inquiry-web-v1"]
    shop_id: UUID
    question: str = Field(min_length=1, max_length=2000)
    context_report_id: UUID | None = None
    request_key: UUID

    @model_validator(mode="after")
    def nonempty(self) -> "CreateInquiry":
        if not self.question.strip():
            raise ValueError("EMPTY_QUESTION")
        return self


class TraceRead(Strict):
    tool_call_id: str = Field(min_length=1, max_length=128)
    name: Literal[
        "commerce.read_products", "commerce.read_orders", "commerce.read_inventory", "reports.read"
    ]
    args_hash: str = Field(pattern=r"^[a-f0-9]{64}$")


class ResultPayload(Strict):
    schema_version: Literal["p6-inquiry-result-v1"] = "p6-inquiry-result-v1"
    status: Literal[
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
    model_calls: int = Field(
        ge=0,
        le=3,
        description="Known model calls in this executor attempt; prior attempts UNKNOWN.",
    )
    tool_calls: int = Field(
        ge=0, le=4, description="Known tool calls in this executor attempt; prior attempts UNKNOWN."
    )
    scanned_rows: int = Field(
        ge=0, description="Known scanned rows in this executor attempt; prior attempts UNKNOWN."
    )
    traces: tuple[TraceRead, ...] = Field(max_length=4)
    results: tuple[ReadResult, ...] = Field(max_length=4)
    evidence_refs: tuple[str, ...] = Field(max_length=100)
    claims: tuple[Claim, ...] = Field(max_length=100)
    clarification_options: tuple[ProductMatch, ...] = Field(max_length=100)
    evidence_mode: Literal["offline_stub"] = "offline_stub"
    workflow_version: Literal["p6-readonly-inquiry-v1"] = WORKFLOW
    # C-06 加法扩展：默认缺省、不进 JSON schema、不参与序列化，M3 既有载荷逐字节不变。
    run_id: Annotated[UUID | None, SkipJsonSchema()] = Field(default=None, exclude=True)
    turn_id: Annotated[int, SkipJsonSchema()] = Field(default=1, ge=1, exclude=True)
    provenance_summary: Annotated[tuple[ProvenanceEntry, ...], SkipJsonSchema()] = Field(
        default=(), max_length=8, exclude=True
    )
    budget: Annotated[TurnBudget | None, SkipJsonSchema()] = Field(default=None, exclude=True)

    @classmethod
    def from_outcome(cls, value: Outcome) -> "ResultPayload":
        raw = asdict(value)
        return cls.model_validate(raw)

    @classmethod
    def safe_failure(cls, known: "ResultPayload | None") -> "ResultPayload":
        """Retain known current-attempt usage only; prior-attempt usage is UNKNOWN.

        None is used before execute has returned an Outcome. In this runner all
        ordinary executor errors return an Outcome; pre-executor failures consumed
        zero calls in this attempt. This never asserts zero across prior attempts.
        """
        if known is None:
            return cls.from_outcome(Outcome("access_denied", 0, 0, 0, ()))
        known = cls.model_validate_json(known.model_dump_json())
        return cls(
            status="access_denied",
            model_calls=known.model_calls,
            tool_calls=known.tool_calls,
            scanned_rows=known.scanned_rows,
            traces=known.traces,
            results=(),
            evidence_refs=(),
            claims=(),
            clarification_options=(),
        )

    def outcome(self) -> Outcome:
        return Outcome(
            status=self.status,
            model_calls=self.model_calls,
            tool_calls=self.tool_calls,
            scanned_rows=self.scanned_rows,
            traces=tuple(Trace(**trace.model_dump()) for trace in self.traces),
            results=self.results,
            evidence_refs=self.evidence_refs,
            claims=self.claims,
            clarification_options=self.clarification_options,
        )

    @model_validator(mode="after")
    def disclosure(self) -> "ResultPayload":
        if len(self.traces) != self.tool_calls or len(
            {trace.tool_call_id for trace in self.traces}
        ) != len(self.traces):
            raise ValueError("TRACE_BINDING")
        if any(
            result.tool_call_id not in {trace.tool_call_id for trace in self.traces}
            for result in self.results
        ):
            raise ValueError("RESULT_TRACE_BINDING")
        if any(not result.complete for result in self.results):
            raise ValueError("INCOMPLETE_DISCLOSURE")
        if self.status != "complete" and (self.results or self.evidence_refs or self.claims):
            raise ValueError("FAILURE_DISCLOSURE")
        if self.status != "clarify" and self.clarification_options:
            raise ValueError("INVALID_OPTIONS")
        return self


State = Literal["queued", "analyzing", "completed", "failed", "needs_attention"]


class InquiryReceipt(Strict):
    schema_version: Literal["p6-inquiry-web-v1"] = "p6-inquiry-web-v1"
    identity_mode: Literal["session"] = "session"
    task_id: UUID
    shop_id: UUID
    request_key: UUID
    state: State
    duplicate: bool
    source_mode: Literal["mock"] = "mock"
    source_binding: str = Field(pattern=r"^[a-f0-9]{64}$")
    source_domain: Window
    evidence_mode: Literal["offline_stub"] = "offline_stub"
    server_time: datetime
    trace_id: UUID


class InquiryRead(InquiryReceipt):
    result: ResultPayload | None
    answer: str | None
    data_label: Literal["本地演示数据 / 离线模型替身"] = "本地演示数据 / 离线模型替身"


class InquiryError(Strict):
    schema_version: Literal["p6-inquiry-web-v1"] = "p6-inquiry-web-v1"
    code: Literal[
        "SESSION_INVALID",
        "ACCESS_DENIED",
        "RESOURCE_NOT_FOUND",
        "INVALID_REQUEST",
        "INVALID_JSON",
        "UNSUPPORTED_MEDIA_TYPE",
        "ORIGIN_DENIED",
        "CSRF_INVALID",
        "IDEMPOTENCY_CONFLICT",
        "SERVICE_UNAVAILABLE",
        "INQUIRY_DISABLED",
        "NOT_READY",
    ]
    message: Literal["无法处理此查询，请核对当前权限、输入或原请求回执。"] = (
        "无法处理此查询，请核对当前权限、输入或原请求回执。"
    )
    trace_id: UUID
