"""R5 A3 工具调用模型端口：live 仅 U-01 生效窗口；离线探针不触网、不读 key。"""

import asyncio
import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from time import monotonic
from typing import Literal
from uuid import uuid4

import httpx
from pydantic import SecretStr

from commerceops.adapters.model_explanation.deepseek import (
    BASE_URL,
    DEADLINE_SECONDS,
    MAX_RESPONSE_BYTES,
    parse_response,
    remaining,
    safe_label,
)
from commerceops.adapters.model_explanation.tool_ledger import (
    TOOLS_PROMPT_VERSION,
    G5Ledger,
    U01Grant,
    U01NotEffective,
)
from commerceops.application.model_explanation.contracts import (
    MAX_INPUT,
    MAX_OUTPUT,
    MODEL,
    Admission,
    BudgetRequest,
    Message,
    ModelReply,
    Pricing,
    Reservation,
    TokenCounter,
)
from commerceops.application.r5.agent.contracts import (
    MODEL_TOOL_NAMES,
    AgentContext,
    ModelPortError,
    ToolSummary,
)
from commerceops.application.r5.agent.registry import ToolCatalogEntry

MAX_PROMPT_BYTES = 48_000
SYSTEM_PROMPT = (
    "你是只读电商分析代理，只能调用给定工具。"
    "每次仅输出一个严格 JSON 对象，不得输出解释或代码块："
    '{"kind":"call_tool","intent":"readonly_inquiry","based_on":["<此前tool_call_id>"],'
    '"call":{"tool_call_id":"<新id>","name":"<工具名>","args":{...}}}'
    " 或 "
    '{"kind":"final","intent":"readonly_inquiry","evidence_refs":["<evidence_id>"],'
    '"claims":[{"kind":"fact","refs":["<evidence_id>"]}]}。'
    "金额与数量只能引用 evidence_id，不得自行给出权威数值；"
    "based_on 只能引用本次已返回结果的 tool_call_id。"
    "边界（超过即 budget_exceeded，不会放宽）："
    "订单窗口跨度不得超过 30 天；SKU 总数不得超过 100；"
    "单轮最多 3 次模型决策、4 次工具调用、10000 扫描行；"
    "利润期间必须在上下文期间内且跨度不超过 30 天。"
    "datetime 必须带时区偏移（如 +00:00）；订单窗口必须在上下文 "
    "period_from–period_to 内，所有窗口合计跨度 ≤30 天；"
    "SKU 使用上下文 initial_skus。"
    "若问题涉及多个业务域（例如利润与库存），必须对每个涉及的域分别调用工具后再输出 final；"
    "final 的 claims 需覆盖问题的每一部分；仅覆盖部分域时不得输出 final。"
    "`fact` claim 必须恰好 1 个 ref；"
    "`compare` claim 必须恰好 2 个 refs（同一 SKU 与指标、两个不同期间）。"
    "引用多个事实时，写成多条 `fact` claim（每条 1 个 ref）；"
    "所有 claim 的 refs 并集必须等于 evidence_refs（不得遗漏、不得重复）。"
    "所有时间参数必须落在 context 的 period_from–period_to 内；"
    "不要把“上月/本月”等相对说法解释为期间外的月份。"
)


class _ReplyFailure(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _mapped(code: str) -> ModelPortError:
    if code == "BUDGET_DENIED":
        return ModelPortError("MODEL_BUDGET_DENIED")
    if code == "ADMISSION_FAILED":
        return ModelPortError("ADMISSION_FAILED")
    if code == "TIMEOUT":
        return ModelPortError("MODEL_TIMEOUT")
    if code in {
        "AUTH_FAILED",
        "BALANCE_EXHAUSTED",
        "RATE_LIMIT",
        "PROVIDER_UNAVAILABLE",
        "HTTP_ERROR",
        "TRANSPORT_ERROR",
        "RESPONSE_TOO_LARGE",
    }:
        return ModelPortError("MODEL_UNAVAILABLE")
    return ModelPortError("MODEL_INVALID")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def build_tool_messages(
    context: AgentContext,
    results: tuple[ToolSummary, ...],
    catalog: tuple[ToolCatalogEntry, ...],
) -> tuple[Message, Message]:
    """确定性、限长的模型输入；只含注册表目录与结果摘要。"""

    body = {
        "context": {
            "shop_id": context.shop_id,
            "shop_key": context.shop_key,
            "question": context.question,
            "period_from": context.period_from.isoformat(),
            "period_to": context.period_to.isoformat(),
            "timezone": context.timezone,
            "initial_skus": list(context.initial_skus),
        },
        "tools": [entry.model_dump(mode="json") for entry in catalog],
        "results": [summary.model_dump(mode="json") for summary in results],
    }
    payload = json.dumps(body, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
    if len(payload.encode()) > MAX_PROMPT_BYTES:
        raise ModelPortError("MODEL_INVALID")
    return (Message("system", SYSTEM_PROMPT), Message("user", payload))


class ToolCallModelAdapter:
    """实现 A3 AgentChoicePort：live 构造需 U-01 窗口；离线探针仅限 MockTransport。"""

    def __init__(
        self,
        *,
        api_key: SecretStr,
        catalog: tuple[ToolCatalogEntry, ...],
        grant: U01Grant | None = None,
        token_counter: TokenCounter | None = None,
        admission: Admission | None = None,
        pricing: Pricing | None = None,
        offline_transport: httpx.MockTransport | None = None,
        ledger: G5Ledger | None = None,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if offline_transport is not None and type(offline_transport) is not httpx.MockTransport:
            raise ValueError("UNSAFE_TRANSPORT")
        if not isinstance(api_key, SecretStr) or not api_key.get_secret_value():
            raise ValueError("INVALID_PROVIDER_CONFIG")
        if tuple(entry.name for entry in catalog) != MODEL_TOOL_NAMES:
            raise ValueError("MODEL_TOOL_SET_MISMATCH")
        if isinstance(grant, U01Grant):
            grant.validate()
        if ledger is not None:
            if admission is not None and id(admission) != id(ledger):
                # live 一律以固定码 LEDGER_REQUIRED fail-closed。
                raise ValueError(
                    "LEDGER_REQUIRED" if offline_transport is None else "LEDGER_MISMATCH"
                )
            admission = ledger
        self._credential = api_key
        self._catalog = catalog
        self._grant = grant
        self._counter = token_counter
        self._admission = admission
        self._ledger = ledger
        self._pricing = pricing
        self._offline = offline_transport
        self._clock = clock
        self._replies: list[ModelReply] = []
        self.evidence_mode: Literal["offline_stub", "actual_provider"] = (
            "offline_stub" if offline_transport is not None else "actual_provider"
        )
        if offline_transport is None:
            if not isinstance(grant, U01Grant) or not grant.active(clock()):
                raise U01NotEffective
            # live 必须使用 G5 台账本身作为 admission；不允许普通 Ledger 旁路预算。
            if not isinstance(ledger, G5Ledger) or admission is not ledger:
                raise ValueError("LEDGER_REQUIRED")

    @property
    def replies(self) -> tuple[ModelReply, ...]:
        return tuple(self._replies)

    def _facts_hash(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        payload = json.dumps(
            {
                "context": context.model_dump(mode="json"),
                "results": [summary.model_dump(mode="json") for summary in results],
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode()).hexdigest()

    async def choose(self, context: AgentContext, results: tuple[ToolSummary, ...]) -> str:
        if self._offline is None and (
            not isinstance(self._grant, U01Grant) or not self._grant.active(self._clock())
        ):
            raise ModelPortError("U01_NOT_EFFECTIVE")
        if self._admission is None or self._counter is None:
            raise ModelPortError("MODEL_INVALID")
        start = monotonic()
        deadline = start + DEADLINE_SECONDS
        messages = build_tool_messages(context, results, self._catalog)
        try:
            async with asyncio.timeout(remaining(deadline)):
                count = await asyncio.to_thread(self._counter.count, messages, model=MODEL)
            remaining(deadline)
        except TimeoutError:
            raise ModelPortError("MODEL_TIMEOUT") from None
        except ModelPortError:
            raise
        except ValueError as exc:
            # 计数器/渲染剖面拒绝使用独立码，其余计数异常仍归 MODEL_INVALID。
            if "TOKENIZER_PROFILE_DENIED" in str(exc):
                raise ModelPortError("MODEL_PROFILE_DENIED") from None
            raise ModelPortError("MODEL_INVALID") from None
        except Exception:
            raise ModelPortError("MODEL_INVALID") from None
        if (
            count.model != MODEL
            or not safe_label(count.tokenizer_version)
            or count.evidence not in {"verified_tokenizer", "offline_stub"}
            or (self._offline is None and count.evidence != "verified_tokenizer")
            or type(count.input_tokens) is not int
        ):
            raise ModelPortError("MODEL_INVALID")
        if not 1 <= count.input_tokens <= MAX_INPUT:
            # 输入预算与剖面拒绝分开：便于直接定位提示规模问题。
            raise ModelPortError("MODEL_INPUT_LIMIT")
        if self._offline is None and self._pricing is None:
            raise ModelPortError("MODEL_INVALID")
        body = json.dumps(
            {
                "model": MODEL,
                "messages": [{"role": item.role, "content": item.content} for item in messages],
                "thinking": {"type": "disabled"},
                "stream": False,
                "response_format": {"type": "json_object"},
                "max_tokens": MAX_OUTPUT,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("utf-8")
        request_id = str(uuid4())
        request = BudgetRequest(
            request_id,
            hashlib.sha256(body).hexdigest(),
            self._facts_hash(context, results),
            "deepseek",
            MODEL,
            TOOLS_PROMPT_VERSION,
            count.input_tokens,
            MAX_OUTPUT,
            count.tokenizer_version,
            self._pricing.version if self._pricing else None,
            self._pricing.cost(count.input_tokens, MAX_OUTPUT) if self._pricing else None,
            "offline_stub" if self._offline is not None else "actual_provider",
        )
        reply = ModelReply(
            provider="deepseek",
            requested_model=MODEL,
            prompt_version=TOOLS_PROMPT_VERSION,
            pricing_version=self._pricing.version if self._pricing else None,
            request_id=request_id,
        )
        try:
            async with asyncio.timeout(remaining(deadline)):
                try:
                    reserved = await self._admission.reserve(request)
                except Exception:
                    raise _ReplyFailure("ADMISSION_FAILED") from None
                if reserved is None:
                    raise _ReplyFailure("BUDGET_DENIED")
                if not isinstance(reserved, Reservation) or (
                    reserved.request_id != request_id
                    or reserved.request_hash != request.request_hash
                ):
                    raise _ReplyFailure("ADMISSION_FAILED")
                remaining(deadline)
                transport = self._offline or httpx.AsyncHTTPTransport(retries=0)
                async with httpx.AsyncClient(
                    transport=transport,
                    trust_env=False,
                    follow_redirects=False,
                    timeout=httpx.Timeout(remaining(deadline)),
                ) as client:
                    remaining(deadline)
                    async with client.stream(
                        "POST",
                        BASE_URL + "/chat/completions",
                        content=body,
                        headers={
                            "Authorization": "Bearer " + self._credential.get_secret_value(),
                            "Content-Type": "application/json",
                            "Accept-Encoding": "identity",
                        },
                    ) as response:
                        if response.status_code != 200:
                            code = {
                                401: "AUTH_FAILED",
                                402: "BALANCE_EXHAUSTED",
                                429: "RATE_LIMIT",
                            }.get(response.status_code, "HTTP_ERROR")
                            if 500 <= response.status_code <= 599:
                                code = "PROVIDER_UNAVAILABLE"
                            raise _ReplyFailure(code)
                        if response.headers.get("content-encoding", "identity") != "identity":
                            raise _ReplyFailure("INVALID_SCHEMA")
                        collected = bytearray()
                        async for chunk in response.aiter_bytes():
                            remaining(deadline)
                            if len(collected) + len(chunk) > MAX_RESPONSE_BYTES:
                                raise _ReplyFailure("RESPONSE_TOO_LARGE")
                            collected.extend(chunk)
                        remaining(deadline)
                        reply = parse_response(bytes(collected), reply, self._pricing)
                        reply = replace(reply, latency_ms=max(0, int((monotonic() - start) * 1000)))
                        if self._ledger is not None:
                            # 无论成功/失败，只要收到响应即回填台账；未知 usage/cost 记 null。
                            self._ledger.settle(request_id, reply.usage, reply.cost_estimate)
                        self._replies.append(reply)
                        if reply.error_code == "TRUNCATED":
                            # 输出达到 MAX_OUTPUT 被截断：单独成码，便于定位。
                            raise ModelPortError("MODEL_OUTPUT_LIMIT")
                        if reply.error_code is not None:
                            raise _ReplyFailure(reply.error_code)
                        if reply.usage and reply.usage.input_tokens > count.input_tokens:
                            raise _ReplyFailure("INPUT_BUDGET")
                        if not reply.content or not reply.content.strip():
                            raise _ReplyFailure("INVALID_SCHEMA")
                        remaining(deadline)
                        return reply.content
        except ModelPortError:
            raise
        except _ReplyFailure as failure:
            raise _mapped(failure.code) from None
        except (TimeoutError, httpx.TimeoutException):
            raise ModelPortError("MODEL_TIMEOUT") from None
        except Exception:
            raise ModelPortError("MODEL_UNAVAILABLE") from None


__all__ = [
    "SYSTEM_PROMPT",
    "TOOLS_PROMPT_VERSION",
    "ToolCallModelAdapter",
    "U01Grant",
    "U01NotEffective",
    "build_tool_messages",
]
