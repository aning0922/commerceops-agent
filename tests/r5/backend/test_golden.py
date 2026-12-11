"""G-A1-1：固定种子两次生成逐字节一致；提交金标与清单一致。"""

import hashlib
import json
from pathlib import Path

import pytest

from scripts import r5_golden
from tests.r5.backend import support

pytestmark = pytest.mark.offline


def _digests(files: dict[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(data).hexdigest() for name, data in sorted(files.items())}


def test_same_seed_twice_gives_identical_hashes() -> None:
    first = r5_golden.build(51001)
    second = r5_golden.build(51001)
    assert _digests(first) == _digests(second)
    assert r5_golden.bundle_digest(first) == r5_golden.bundle_digest(second)
    assert r5_golden.manifest(first)["bundle_sha256"] == r5_golden.manifest(second)["bundle_sha256"]


def test_different_seed_changes_bundle() -> None:
    assert r5_golden.bundle_digest(r5_golden.build(51001)) != r5_golden.bundle_digest(
        r5_golden.build(51002)
    )


def test_committed_fixtures_verify_clean() -> None:
    assert r5_golden.verify(support.GOLDEN) == []


def test_committed_bytes_equal_fresh_generation(tmp_path: Path) -> None:
    r5_golden.generate(tmp_path, 51001)
    for relative in r5_golden.build(51001):
        assert (tmp_path / relative).read_bytes() == (support.GOLDEN / relative).read_bytes()
    assert (tmp_path / "manifest.json").read_bytes() == (
        support.GOLDEN / "manifest.json"
    ).read_bytes()


def test_manifest_records_seed_and_version() -> None:
    document = r5_golden.manifest(r5_golden.build(51001), 51001)
    assert document["generator_version"] == "r5-golden-1"
    assert document["seed"] == 51001
    assert document["reconciliation_report_sha256"] == r5_golden.RECONCILIATION_REPORT_SHA256
    files = document["files"]
    assert isinstance(files, dict)
    assert set(files) == {
        "listings.csv",
        "settlement/shop-a-2026-10.csv",
        "settlement/shop-b-2026-10.csv",
        "settlement/shop-a-cross-shop.csv",
        "costs/purchase-costs.csv",
        "shipments/shipments-2026-10.csv",
    }


def test_tampered_fixture_is_detected(tmp_path: Path) -> None:
    r5_golden.generate(tmp_path, 51001)
    target = tmp_path / "settlement" / "shop-a-2026-10.csv"
    target.write_bytes(target.read_bytes().replace(b"TXN-A-003", b"TXN-A-999"))
    errors = r5_golden.verify(tmp_path)
    assert any(error.startswith("MISMATCH:settlement/shop-a-2026-10.csv") for error in errors)
    assert any(error.startswith("DIGEST:settlement/shop-a-2026-10.csv") for error in errors)


def test_tampered_reconciliation_digest_is_detected(tmp_path: Path) -> None:
    r5_golden.generate(tmp_path, 51001)
    manifest_path = tmp_path / "manifest.json"
    document = json.loads(manifest_path.read_text(encoding="utf-8"))
    document["reconciliation_report_sha256"] = "0" * 64
    manifest_path.write_text(
        json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    assert "RECONCILIATION_DIGEST" in r5_golden.verify(tmp_path)
