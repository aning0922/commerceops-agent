"""确认策略纯函数：原子前置条件与幂等判定，不触 DB。"""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from commerceops.application.r5 import contracts as dto
from commerceops.application.r5 import ledger
from commerceops.application.r5.ledger import JobRecord, preview_settlement

from tests.r5.backend import support

pytestmark = pytest.mark.offline
NOW = datetime(2026, 10, 31, 12, 0, tzinfo=UTC)
EXPIRES = datetime(2026, 10, 31, 12, 10, tzinfo=UTC)
SHOP = UUID("00000000-0000-0000-0000-0000000000a1")


def _preview() -> dto.SettlementPreview:
    return preview_settlement(
        support.settlement("shop-a-2026-10.csv"),
        shop_key="shop-a",
        file_format="csv",
        mapping=support.MAPPING,
        index=support.index(),
    )


def _job(preview: dto.SettlementPreview, **overrides: object) -> JobRecord:
    values: dict[str, object] = {
        "job_id": uuid4(),
        "shop_id": SHOP,
        "state": "READY",
        "file_digest": preview.file_digest,
        "job_digest": preview.job_digest,
        "row_count": preview.row_count,
        "expires_at": EXPIRES,
        "lines": preview.lines,
    }
    values.update(overrides)
    return JobRecord(**values)  # type: ignore[arg-type]


def _command(job: JobRecord, **overrides: object) -> dto.ConfirmLedgerImport:
    values: dict[str, object] = {
        "shop_id": SHOP,
        "request_key": uuid4(),
        "job_id": job.job_id,
        "expected_job_digest": job.job_digest,
    }
    values.update(overrides)
    return dto.ConfirmLedgerImport(**values)  # type: ignore[arg-type]


def _rejects(job: JobRecord, command: dto.ConfirmLedgerImport, code: str, **kwargs: object) -> None:
    with pytest.raises(dto.LedgerRejected) as caught:
        ledger.confirm_policy(
            job,
            command,
            now=kwargs.pop("now", NOW),  # type: ignore[arg-type]
            committed_file=kwargs.pop("committed_file", False),  # type: ignore[arg-type]
            ledger_keys=kwargs.pop("ledger_keys", frozenset()),  # type: ignore[arg-type]
        )
    assert caught.value.code == code


def test_ready_job_passes_policy() -> None:
    job = _job(_preview())
    ledger.confirm_policy(
        job, _command(job), now=NOW, committed_file=False, ledger_keys=frozenset()
    )


def test_non_ready_state_is_rejected() -> None:
    job = _job(_preview(), state="INVALID")
    _rejects(job, _command(job), "NOT_CONFIRMABLE")


def test_digest_mismatch_is_version_conflict() -> None:
    job = _job(_preview())
    _rejects(job, _command(job, expected_job_digest="b" * 64), "VERSION_CONFLICT")


def test_expired_job_is_rejected() -> None:
    job = _job(_preview())
    _rejects(job, _command(job), "IMPORT_EXPIRED", now=EXPIRES)


def test_committed_file_is_duplicate_import() -> None:
    job = _job(_preview())
    _rejects(job, _command(job), "DUPLICATE_IMPORT", committed_file=True)


def test_overlapping_ledger_keys_are_rejected() -> None:
    job = _job(_preview())
    _rejects(
        job,
        _command(job),
        "LEDGER_CONFLICT",
        ledger_keys=frozenset({("TXN-A-001", "sale")}),
    )


def test_duplicate_keys_inside_payload_are_rejected() -> None:
    preview = _preview()
    job = _job(
        preview,
        row_count=preview.row_count + 1,
        lines=preview.lines + (preview.lines[0],),
    )
    _rejects(job, _command(job), "DUPLICATE_LEDGER_ROW")


def test_line_count_mismatch_is_version_conflict() -> None:
    preview = _preview()
    job = _job(preview, row_count=preview.row_count + 1)
    _rejects(job, _command(job), "VERSION_CONFLICT")
