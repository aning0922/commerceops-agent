"""店内 SKU/Listing 最小身份。跨店同名永不合并；歧义带候选拒绝。"""

from collections.abc import Iterable

from commerceops.application.r5.contracts import (
    AmbiguousListing,
    IdentityRejected,
    ListingRecord,
    SkuIdentity,
)


class IdentityIndex:
    """只读索引；构建时校验登记冲突，解析时用固定码拒绝。"""

    def __init__(self, listings: Iterable[ListingRecord]) -> None:
        self._skus: dict[tuple[str, str], SkuIdentity] = {}
        self._listings: dict[tuple[str, str], list[str]] = {}
        self._shops_by_sku: dict[str, set[str]] = {}
        self._shops_by_listing: dict[str, set[str]] = {}
        for record in listings:
            self._register(record)

    def _register(self, record: ListingRecord) -> None:
        folded = record.sku.casefold()
        key = (record.shop_key, folded)
        identity = self._skus.get(key)
        if identity is None:
            self._skus[key] = SkuIdentity(
                shop_key=record.shop_key,
                sku=record.sku,
                sku_key=f"{record.shop_key}/{folded}",
                currency=record.currency,
            )
        elif identity.currency != record.currency:
            raise IdentityRejected("CURRENCY_CONFLICT", shops=(record.shop_key,))
        candidates = self._listings.setdefault((record.shop_key, record.listing_id), [])
        if record.sku in candidates:
            raise IdentityRejected("DUPLICATE_LISTING", shops=(record.shop_key,))
        candidates.append(record.sku)
        self._shops_by_sku.setdefault(folded, set()).add(record.shop_key)
        self._shops_by_listing.setdefault(record.listing_id, set()).add(record.shop_key)

    def resolve_sku(self, shop_key: str, sku: str) -> SkuIdentity:
        identity = self._skus.get((shop_key, sku.casefold()))
        if identity is not None:
            return identity
        others = self._shops_by_sku.get(sku.casefold(), set()) - {shop_key}
        if others:
            raise IdentityRejected("CROSS_SHOP_SKU", shops=tuple(others))
        raise IdentityRejected("UNKNOWN_SKU")

    def resolve_listing(self, shop_key: str, listing_id: str) -> SkuIdentity:
        candidates = self._listings.get((shop_key, listing_id), [])
        if len(candidates) > 1:
            raise IdentityRejected("MAPPING_AMBIGUOUS", candidates=tuple(candidates))
        if len(candidates) == 1:
            identity = self._skus[(shop_key, candidates[0].casefold())]
            return identity
        others = self._shops_by_listing.get(listing_id, set()) - {shop_key}
        if others:
            raise IdentityRejected("CROSS_SHOP_LISTING", shops=tuple(others))
        raise IdentityRejected("UNKNOWN_LISTING")

    def identity(self, sku_key: str) -> SkuIdentity:
        for identity in self._skus.values():
            if identity.sku_key == sku_key:
                return identity
        raise IdentityRejected("UNKNOWN_SKU")

    def currency(self, sku_key: str) -> str:
        return self.identity(sku_key).currency

    def skus_for_shop(self, shop_key: str) -> tuple[str, ...]:
        return tuple(
            sorted(identity.sku for (shop, _), identity in self._skus.items() if shop == shop_key)
        )

    def ambiguous_listings(self) -> tuple[AmbiguousListing, ...]:
        rows = [
            AmbiguousListing(
                shop_key=shop_key,
                listing_id=listing_id,
                candidate_skus=tuple(sorted(skus)),
            )
            for (shop_key, listing_id), skus in self._listings.items()
            if len(skus) > 1
        ]
        return tuple(sorted(rows, key=lambda row: (row.shop_key, row.listing_id)))
