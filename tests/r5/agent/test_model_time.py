"""批 8：模型可见 orders 时间窗允许 naive 并按 UTC 归一化；内部 Window 仍严格。"""

import json
from datetime import UTC, datetime

import pytest
from commerceops.application.commerce.readonly_inquiry_contracts import OrdersCall, Window
from commerceops.application.r5.agent.contracts import (
    ProfitCall,
    ToolRequest,
    canonical_call,
    parse_agent_choice,
)

from tests.r5.agent import support

pytestmark = pytest.mark.offline
SKUS = ["sku/shop-a/100/p", "sku/shop-a/101/p"]


def _orders_raw(windows: list[dict[str, str]]) -> str:
    return json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "o1",
                "name": "get_orders_summary",
                "args": {"skus": SKUS, "windows": windows},
            },
        },
        separators=(",", ":"),
    )


def _offset_hours(value: datetime) -> float:
    offset = value.utcoffset()
    assert offset is not None
    return offset.total_seconds() / 3600


def _canonical(raw: str) -> OrdersCall:
    choice = parse_agent_choice(raw)
    assert isinstance(choice, ToolRequest)
    canonical = canonical_call(choice.call)
    assert isinstance(canonical, OrdersCall)
    return canonical


def test_naive_windows_are_normalized_to_utc() -> None:
    """窗口 7 的实际输出（naive）现在被接受，并按 UTC 归一化。"""

    raw = _orders_raw(
        [
            {"start": "2026-09-01T00:00:00", "end": "2026-09-30T23:59:59"},
            {"start": "2026-10-01T00:00:00", "end": "2026-10-31T23:59:59"},
        ]
    )
    canonical = _canonical(raw)

    assert canonical.args.windows[0].start == datetime(2026, 9, 1, tzinfo=UTC)
    assert canonical.args.windows[0].end == datetime(2026, 9, 30, 23, 59, 59, tzinfo=UTC)
    for window in canonical.args.windows:
        assert _offset_hours(window.start) == 0
        assert _offset_hours(window.end) == 0


def test_aware_windows_are_preserved() -> None:
    raw = _orders_raw(
        [
            {
                "start": "2026-09-01T00:00:00+08:00",
                "end": "2026-09-30T23:59:59+08:00",
            }
        ]
    )
    canonical = _canonical(raw)
    start = canonical.args.windows[0].start
    assert _offset_hours(start) == 8
    assert start.hour == 0 and start.day == 1


def test_mixed_naive_and_aware_in_one_window() -> None:
    raw = _orders_raw([{"start": "2026-09-01T00:00:00", "end": "2026-09-30T23:59:59+08:00"}])
    canonical = _canonical(raw)
    window = canonical.args.windows[0]
    assert _offset_hours(window.start) == 0
    assert _offset_hours(window.end) == 8


@pytest.mark.parametrize(
    "window",
    [
        {"start": "2026-09-01T00:00:00", "end": "2026-09-01T00:00:00"},
        {"start": "2026-09-02T00:00:00", "end": "2026-09-01T00:00:00"},
        {"start": "2026-09-01T00:00:00+00:00", "end": "2026-09-01T00:00:00+00:00"},
    ],
)
def test_inverted_or_equal_windows_are_rejected(window: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        parse_agent_choice(_orders_raw([window]))


def test_empty_and_three_windows_are_rejected() -> None:
    with pytest.raises(ValueError):
        parse_agent_choice(_orders_raw([]))
    window = {"start": "2026-09-01T00:00:00", "end": "2026-09-02T00:00:00"}
    with pytest.raises(ValueError):
        parse_agent_choice(_orders_raw([window, window, window]))


def test_non_orders_tools_are_unaffected() -> None:
    profit_raw = json.dumps(
        {
            "kind": "call_tool",
            "intent": "readonly_inquiry",
            "based_on": [],
            "call": {
                "tool_call_id": "p1",
                "name": "get_profit_breakdown",
                "args": {
                    "shop_key": "shop-a",
                    "period_from": "2026-10-01",
                    "period_to": "2026-10-31",
                    "skus": [],
                },
            },
        },
        separators=(",", ":"),
    )
    choice = parse_agent_choice(profit_raw)
    assert isinstance(choice, ToolRequest)
    canonical = canonical_call(choice.call)
    assert isinstance(canonical, ProfitCall)
    assert canonical.args.period_from == support.PERIOD_FROM


def test_internal_window_still_requires_aware_datetimes() -> None:
    with pytest.raises(ValueError):
        Window(start=datetime(2026, 9, 1), end=datetime(2026, 9, 2))
