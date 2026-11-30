"""批 6：R5 SkuKey 有界放宽（与 M3 夹具多段键对齐）。"""

import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.agent.contracts import ProfitArgs
from pydantic import TypeAdapter, ValidationError

from tests.r5.agent import support
from tests.r5.backend import support as r5

pytestmark = pytest.mark.offline
SKU_KEY = TypeAdapter(dto.SkuKey)


def test_context_initial_skus_validate() -> None:
    for sku in support.context().initial_skus:
        assert SKU_KEY.validate_python(sku) == sku


def test_m3_style_and_r5_golden_keys_validate() -> None:
    accepted = [
        "sku/shop-a/100/p",
        "sku/shop-a/101/p",
        "sku/shop-a/100/v/red",
        *(f"{record.shop_key}/{record.sku.casefold()}" for record in r5.listing_records()),
        *(record.sku_key for record in r5.cost_records()),
    ]
    for sku in accepted:
        assert SKU_KEY.validate_python(sku) == sku


def test_profit_args_accepts_fixture_skus() -> None:
    args = ProfitArgs(
        shop_key="shop-a",
        period_from=support.PERIOD_FROM,
        period_to=support.PERIOD_TO,
        skus=("shop-a/sku-a1", "sku/shop-a/100/p"),
    )
    assert args.skus == ("shop-a/sku-a1", "sku/shop-a/100/p")


@pytest.mark.parametrize(
    "value",
    [
        "",
        " ",
        "shop-a/sku ",
        "shop-a/sku\n",
        "shop-a/sku\x00",
        "Shop-a/SKU",
        "shop-a",
        "shop-a/",
        "/shop-a/sku",
        "shop-a//sku",
        "shop-a/" + "x" * 129,
        "shop-a/" + "x" * 65,
        "a/" + "/".join(["b"] * 8),
    ],
)
def test_sku_key_rejects_invalid_shapes(value: str) -> None:
    with pytest.raises(ValidationError):
        SKU_KEY.validate_python(value)


def test_profit_args_rejects_invalid_sku() -> None:
    with pytest.raises(ValidationError):
        ProfitArgs(
            shop_key="shop-a",
            period_from=support.PERIOD_FROM,
            period_to=support.PERIOD_TO,
            skus=("shop-a/sku bad",),
        )
