"""G-A1-2 / G-A1-3：跨店同名拒绝、歧义拒绝并给可核对原因。"""

import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5.identity import IdentityIndex

from tests.r5.backend import support

pytestmark = pytest.mark.offline


def test_resolves_own_shop_identity() -> None:
    index = support.index()
    identity = index.resolve_sku("shop-a", "SKU-A1")
    assert identity.sku_key == "shop-a/sku-a1"
    assert identity.currency == "TWD"
    listing = index.resolve_listing("shop-a", "L-100")
    assert listing == identity
    assert index.currency("shop-a/sku-a1") == "TWD"
    assert index.skus_for_shop("shop-b") == ("SKU-B1", "SKU-SHARED", "SKU-X")


def test_cross_shop_same_sku_is_rejected_not_merged() -> None:
    index = support.index()
    left = index.resolve_sku("shop-a", "SKU-SHARED")
    right = index.resolve_sku("shop-b", "SKU-SHARED")
    assert left.sku_key == "shop-a/sku-shared"
    assert right.sku_key == "shop-b/sku-shared"
    assert left.sku_key != right.sku_key
    assert (left.currency, right.currency) == ("TWD", "CNY")
    with pytest.raises(dto.IdentityRejected) as caught:
        index.resolve_sku("shop-a", "SKU-X")
    assert caught.value.code == "CROSS_SHOP_SKU"
    assert caught.value.shops == ("shop-b",)


def test_cross_shop_listing_is_rejected() -> None:
    index = support.index()
    with pytest.raises(dto.IdentityRejected) as caught:
        index.resolve_listing("shop-a", "L-200")
    assert caught.value.code == "CROSS_SHOP_LISTING"
    assert caught.value.shops == ("shop-b",)


def test_ambiguous_listing_is_rejected_with_sorted_candidates() -> None:
    index = support.index()
    with pytest.raises(dto.IdentityRejected) as caught:
        index.resolve_listing("shop-a", "L-AMB")
    assert caught.value.code == "MAPPING_AMBIGUOUS"
    assert caught.value.candidates == ("SKU-AMB1", "SKU-AMB2")
    ambiguities = index.ambiguous_listings()
    assert len(ambiguities) == 1
    assert ambiguities[0].shop_key == "shop-a"
    assert ambiguities[0].listing_id == "L-AMB"
    assert ambiguities[0].candidate_skus == ("SKU-AMB1", "SKU-AMB2")


def test_unknown_sku_and_listing_are_reported() -> None:
    index = support.index()
    with pytest.raises(dto.IdentityRejected) as sku_error:
        index.resolve_sku("shop-a", "SKU-NOPE")
    assert sku_error.value.code == "UNKNOWN_SKU"
    with pytest.raises(dto.IdentityRejected) as listing_error:
        index.resolve_listing("shop-a", "L-999")
    assert listing_error.value.code == "UNKNOWN_LISTING"


def test_duplicate_listing_registration_rejected() -> None:
    base = dto.ListingRecord(
        shop_key="shop-a", listing_id="L-100", sku="SKU-A1", title="A1", currency="TWD"
    )
    with pytest.raises(dto.IdentityRejected) as caught:
        IdentityIndex((base, base))
    assert caught.value.code == "DUPLICATE_LISTING"


def test_currency_conflict_rejected() -> None:
    first = dto.ListingRecord(
        shop_key="shop-a", listing_id="L-100", sku="SKU-A1", title="A1", currency="TWD"
    )
    second = dto.ListingRecord(
        shop_key="shop-a", listing_id="L-101", sku="SKU-A1", title="A1 二号", currency="CNY"
    )
    with pytest.raises(dto.IdentityRejected) as caught:
        IdentityIndex((first, second))
    assert caught.value.code == "CURRENCY_CONFLICT"
