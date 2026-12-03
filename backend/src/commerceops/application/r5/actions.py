"""R5 A4 合同：ActionDraft / ConfirmRequest / 回执。纯模型，无 I/O。"""

import hashlib
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from commerceops.application.r5.contracts import SkuKey
from commerceops.application.v4_demo.contracts import Contract, Digest, Timestamp
from commerceops.domain.commerce_values import canonical_bytes

DRAFT_SCHEMA: Literal["r5-action-draft-v1"] = "r5-action-draft-v1"
RECEIPT_SCHEMA: Literal["r5-action-v1"] = "r5-action-v1"
DraftKind = Literal["internal_task"]
DraftStatus = Literal["draft", "confirmed", "rejected", "expired"]
Decision = Literal["confirm", "reject"]
ActionCode = Literal[
    "ACCESS_DENIED",
    "CONCURRENT_CONFLICT",
    "DRAFT_ALREADY_DECIDED",
    "DRAFT_EXPIRED",
    "DRAFT_TAMPERED",
    "IDEMPOTENCY_CONFLICT",
    "INVALID_REQUEST",
    "OPEN_ITEM_CONFLICT",
    "RESOURCE_NOT_FOUND",
    "SESSION_INVALID",
    "SERVICE_UNAVAILABLE",
    "STALE_SOURCE",
    "VERSION_CONFLICT",
]


class ActionRejected(ValueError):
    def __init__(self, code: ActionCode):
        self.code = code
        super().__init__(code)


class DraftItem(Contract):
    sku_key: SkuKey
    stock_pool_key: Annotated[str, Field(min_length=1, max_length=256)]
    quantity: Annotated[int, Field(ge=1, le=100000)]


class ActionPayload(Contract):
    schema_version: Literal["r5-action-draft-v1"] = DRAFT_SCHEMA
    item: DraftItem


class DraftSourceRef(Contract):
    kind: Literal["profit", "inventory", "orders", "report", "ledger", "internal"]
    ref: Annotated[str, Field(min_length=1, max_length=300)]


class CreateDraftRequest(Contract):
    schema_version: Literal["r5-action-draft-v1"] = DRAFT_SCHEMA
    shop_id: UUID
    title: Annotated[str, Field(min_length=1, max_length=200)]
    reason: Annotated[str, Field(min_length=1, max_length=1000)]
    facts_hash: Digest
    plan_version: Annotated[int, Field(ge=1)]
    payload: ActionPayload
    source_refs: tuple[DraftSourceRef, ...] = Field(default=(), max_length=20)

    @model_validator(mode="after")
    def trimmed(self) -> Self:
        if self.title != self.title.strip() or self.reason != self.reason.strip():
            raise ValueError("DRAFT_TEXT_NOT_TRIMMED")
        return self


class DraftView(Contract):
    draft_id: UUID
    organization_id: UUID
    shop_id: UUID
    principal_id: UUID
    kind: DraftKind
    title: str
    reason: str
    facts_hash: Digest
    plan_version: int
    payload: ActionPayload
    payload_digest: Digest
    source_refs: tuple[DraftSourceRef, ...]
    demo_tenant: bool
    status: DraftStatus
    approval_ref: UUID | None
    created_at: Timestamp
    expires_at: Timestamp


class ConfirmRequest(Contract):
    schema_version: Literal["r5-action-draft-v1"] = DRAFT_SCHEMA
    draft_id: UUID
    request_key: UUID
    expected_facts_hash: Digest
    expected_version: Annotated[int, Field(ge=1)]
    decision: Decision
    reason: Annotated[str, Field(min_length=1, max_length=1000)] | None = None

    @model_validator(mode="after")
    def reject_reason(self) -> Self:
        if self.reason is not None and self.reason != self.reason.strip():
            raise ValueError("CONFIRM_REASON_NOT_TRIMMED")
        if self.decision == "reject" and self.reason is None:
            raise ValueError("REJECT_REASON_REQUIRED")
        return self


class ConfirmReceipt(Contract):
    schema_version: Literal["r5-action-v1"] = RECEIPT_SCHEMA
    request_key: UUID
    draft_id: UUID
    decision: Decision
    task_id: UUID | None = None
    approval_id: UUID | None = None
    execution_id: UUID | None = None
    item_id: UUID | None = None
    duplicate: bool = False
    committed_at: Timestamp

    @model_validator(mode="after")
    def decision_links(self) -> Self:
        links = (self.task_id, self.approval_id, self.execution_id, self.item_id)
        if (self.decision == "confirm") != all(link is not None for link in links):
            raise ValueError("RECEIPT_LINK_MISMATCH")
        return self


class ConfirmLookup(Contract):
    schema_version: Literal["r5-action-v1"] = RECEIPT_SCHEMA
    request_key: UUID
    status: Literal["UNKNOWN", "CONFIRMED", "REJECTED"]
    receipt: ConfirmReceipt | None = None

    @model_validator(mode="after")
    def lookup_consistency(self) -> Self:
        if (self.status == "UNKNOWN") != (self.receipt is None):
            raise ValueError("LOOKUP_RECEIPT_MISMATCH")
        if self.receipt is not None and (
            self.receipt.request_key != self.request_key
            or self.receipt.decision != ("confirm" if self.status == "CONFIRMED" else "reject")
        ):
            raise ValueError("LOOKUP_IDENTITY_MISMATCH")
        return self


def payload_digest(payload: ActionPayload) -> str:
    return hashlib.sha256(canonical_bytes(payload.model_dump(mode="json"))).hexdigest()


def request_hash(request: ConfirmRequest) -> str:
    material = request.model_dump(mode="json", exclude={"request_key"})
    return hashlib.sha256(canonical_bytes(material)).hexdigest()
