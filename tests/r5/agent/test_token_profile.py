"""批 9：tokenizer 可见提示上限扩大（实测最坏 4 摘要）与端口码区分。"""

import asyncio
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

import httpx
import pytest
from commerceops.adapters.model_explanation.tool_calls import (
    ToolCallModelAdapter,
    build_tool_messages,
)
from commerceops.application.commerce.readonly_inquiry_contracts import (
    InventoryArgs,
    InventoryCall,
    OrdersArgs,
    OrdersCall,
    ProductsArgs,
    ProductsCall,
    Window,
)
from commerceops.application.model_explanation.contracts import (
    MODEL,
    BudgetRequest,
    Message,
    Reservation,
)
from commerceops.application.r5.agent.contracts import (
    ModelPortError,
    ProfitArgs,
    ProfitCall,
    ToolSummary,
    summarize,
)
from commerceops.infrastructure.p204_token_counter import (
    API_MARGIN,
    MAX_VISIBLE_BYTES,
    VerifiedTextCounter,
)
from pydantic import SecretStr

from tests.r5.agent import support
from tests.test_model_explanation import PRICE, Counter, LedgerStub, envelope

pytestmark = pytest.mark.offline
NOW = datetime(2026, 11, 1, 2, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def counter() -> VerifiedTextCounter:
    return VerifiedTextCounter()


def _summaries() -> tuple[ToolSummary, ...]:
    registry = support.live_tools()
    context = support.context().model_copy(
        update={"initial_skus": tuple(f"sku/shop-{index:02d}/x" for index in range(20))}
    )

    async def read(tool: str, call: Any) -> Any:
        binding = registry.get(tool)
        assert binding is not None
        return await binding.port.read(
            context, call, deadline=monotonic() + 5, rows_remaining=10_000
        )

    inventory = asyncio.run(
        read(
            "commerce.read_inventory",
            InventoryCall(
                tool_call_id="i1",
                name="commerce.read_inventory",
                args=InventoryArgs(skus=support.COMMERCE_SKUS),
            ),
        )
    )
    orders = asyncio.run(
        read(
            "commerce.read_orders",
            OrdersCall(
                tool_call_id="o1",
                name="commerce.read_orders",
                args=OrdersArgs(
                    skus=support.COMMERCE_SKUS,
                    windows=(Window(start=NOW - timedelta(days=7), end=NOW),),
                ),
            ),
        )
    )
    profit = asyncio.run(
        read(
            "r5.read_profit",
            ProfitCall(
                tool_call_id="p1",
                name="r5.read_profit",
                args=ProfitArgs(
                    shop_key="shop-a",
                    period_from=support.PERIOD_FROM,
                    period_to=support.PERIOD_TO,
                ),
            ),
        )
    )
    products = asyncio.run(
        read(
            "commerce.read_products",
            ProductsCall(
                tool_call_id="q1", name="commerce.read_products", args=ProductsArgs(query="SKU-A1")
            ),
        )
    )
    return (
        summarize(inventory, "get_inventory_position", "inventory"),
        summarize(orders, "get_orders_summary", "orders"),
        summarize(profit, "get_profit_breakdown", "profit"),
        summarize(products, "get_product_identity", "catalog"),
    )


def test_four_summary_worst_case_counts(counter: VerifiedTextCounter) -> None:
    """A3-T1：上下文 + 工具目录 + 4 份摘要的实测最坏提示可计数。"""

    context = support.context()
    messages = build_tool_messages(context, _summaries(), support.live_tools().model_catalog())
    result = counter.count(messages, model=MODEL)

    assert result.evidence == "verified_tokenizer"
    assert result.input_tokens > 4096 + API_MARGIN  # 旧的 4096 上限已不足以容纳该形状
    assert f"byte{MAX_VISIBLE_BYTES}" in result.tokenizer_version
    payload_bytes = len(counter.render(messages).encode())
    expected_tokens = payload_bytes + API_MARGIN
    measured = result.input_tokens
    assert measured == expected_tokens


def test_second_turn_single_summary_counts(counter: VerifiedTextCounter) -> None:
    """A3-T1：窗口 8 的第二轮形状（1 份 inventory 摘要）可计数。"""

    messages = build_tool_messages(
        support.context(), _summaries()[:1], support.live_tools().model_catalog()
    )
    result = counter.count(messages, model=MODEL)
    assert result.evidence == "verified_tokenizer"


def test_over_new_limit_is_still_rejected(counter: VerifiedTextCounter) -> None:
    """A3-T2：超过新上限仍以 TOKENIZER_PROFILE_DENIED 拒绝。"""

    oversized = "x" * (MAX_VISIBLE_BYTES + 100)
    with pytest.raises(ValueError, match="TOKENIZER_PROFILE_DENIED"):
        counter.count((Message("system", "s"), Message("user", oversized)), model=MODEL)


class _ProfileDeniedCounter:
    def count(self, messages: tuple[Message, ...], *, model: str) -> object:
        raise ValueError("TOKENIZER_PROFILE_DENIED")


class _RaisingAdmission:
    async def reserve(self, request: BudgetRequest) -> Reservation | None:
        raise RuntimeError("ledger backend down")


def _adapter(**kwargs: object) -> ToolCallModelAdapter:
    values: dict[str, object] = {
        "api_key": SecretStr("test"),
        "catalog": support.default_tools().model_catalog(),
        "token_counter": Counter(),
        "admission": LedgerStub(),
        "pricing": PRICE,
        "offline_transport": httpx.MockTransport(
            lambda request: httpx.Response(200, json=envelope("{}"))
        ),
    }
    values.update(kwargs)
    return ToolCallModelAdapter(**values)  # type: ignore[arg-type]


def test_profile_denied_maps_to_distinct_port_code() -> None:
    adapter = _adapter(token_counter=_ProfileDeniedCounter())
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "MODEL_PROFILE_DENIED"


def test_admission_failed_maps_to_distinct_port_code() -> None:
    adapter = _adapter(admission=_RaisingAdmission())
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "ADMISSION_FAILED"


def test_unavailable_maps_to_distinct_port_code() -> None:
    adapter = _adapter(
        offline_transport=httpx.MockTransport(lambda request: httpx.Response(503, json={}))
    )
    with pytest.raises(ModelPortError) as caught:
        asyncio.run(adapter.choose(support.context(), ()))
    assert caught.value.code == "MODEL_UNAVAILABLE"
