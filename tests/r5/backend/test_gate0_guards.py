"""A4-Gate0 offline guards: permission denial, shop binding, amount bound, deadlock mapping."""

from dataclasses import replace
from decimal import Decimal
from typing import Any, cast
from uuid import uuid4

import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5 import store as store_module
from commerceops.application.r5.agent.stub import OfflineStubChooser
from commerceops.application.r5.store import RETRYABLE_DB_ERRORS, R5LedgerStore
from commerceops.application.r5.tools import ProfitDataset, SyntheticProfitSource
from psycopg import errors

from tests.r5.agent import support

pytestmark = pytest.mark.offline


class _DeadlockConnection:
    def __enter__(self) -> "_DeadlockConnection":
        raise errors.DeadlockDetected("deadlock detected")

    def __exit__(self, *arguments: object) -> None:
        return None


def test_permission_denied_tool_stops_before_execution() -> None:
    identity = support.AllowIdentity(permissions=frozenset({"commerce.read"}))
    outcome = support.run(OfflineStubChooser("profit"), identity=identity)

    assert outcome.status == "tool_denied"
    assert outcome.tool_calls == 0
    assert outcome.results == ()


def test_profitable_permission_does_not_grant_other_domains() -> None:
    identity = support.AllowIdentity(permissions=frozenset({"r5.profit.read"}))
    outcome = support.run(OfflineStubChooser("cross_domain"), identity=identity)

    assert outcome.status == "tool_denied"
    assert outcome.tool_calls == 0


def test_dataset_shop_id_is_structurally_bound() -> None:
    base = support.profit_source("shop-a").dataset
    with pytest.raises(ValueError, match="INVALID_SHOP_ID"):
        SyntheticProfitSource(replace(base, shop_id=""))


def test_dataset_shop_id_mismatch_is_refused_at_read() -> None:
    base = support.profit_source("shop-a").dataset
    source = SyntheticProfitSource(replace(base, shop_id="shop-b"))
    outcome = support.run(OfflineStubChooser("profit"), registry=support.profit_registry(source, 2))

    assert outcome.status == "invalid_response"
    assert outcome.tool_calls == 0
    assert outcome.results == ()


def test_amount_bound_accepts_twenty_digits_and_rejects_more() -> None:
    twenty = "9" * 20
    assert dto.parse_amount(twenty) == Decimal(twenty)
    assert dto.render_amount(Decimal(twenty)) == twenty
    with pytest.raises(ValueError, match="INVALID_AMOUNT"):
        dto.parse_amount("9" * 21)


def test_deadlock_errors_map_to_retryable_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert all(
        issubclass(error, RETRYABLE_DB_ERRORS)
        for error in (errors.DeadlockDetected, errors.SerializationFailure, errors.LockNotAvailable)
    )
    assert not issubclass(errors.UniqueViolation, RETRYABLE_DB_ERRORS)

    monkeypatch.setattr(store_module, "connect", lambda settings: _DeadlockConnection())
    store = R5LedgerStore(cast(Any, object()))
    command = dto.ConfirmLedgerImport(
        shop_id=uuid4(),
        request_key=uuid4(),
        job_id=uuid4(),
        expected_job_digest="a" * 64,
    )
    with pytest.raises(dto.LedgerRejected) as caught:
        store.confirm(command)
    assert caught.value.code == "CONCURRENT_CONFLICT"


def test_profit_dataset_requires_shop_id_field() -> None:
    base = support.profit_source("shop-a").dataset
    with pytest.raises(TypeError):
        ProfitDataset(  # type: ignore[call-arg]
            shop_key=base.shop_key,
            currency=base.currency,
            timezone=base.timezone,
            binding=base.binding,
            observed_at=base.observed_at,
            lines=base.lines,
            costs=base.costs,
            allocations=base.allocations,
            labels=base.labels,
        )
