"""U-01 G5 授权绑定、预算台账与 A3 预检；纯离线，不发起 provider 请求。"""

import fcntl
import json
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

from commerceops.application.model_explanation.contracts import (
    BudgetRequest,
    Pricing,
    Reservation,
    Usage,
)
from commerceops.application.r5.agent.contracts import MODEL_TOOL_NAMES

TOOLS_PROMPT_VERSION = "r5-agent-tool-v2"
U01_MAX_CALLS = 60
U01_BUDGET_USD = Decimal("0.30")
U01_STAGE_BUDGET_USD = Decimal("0.10")
U01_WINDOW_START = datetime(2026, 11, 30, 12, 30, tzinfo=UTC)
U01_WINDOW_END = datetime(2026, 11, 30, 13, 30, tzinfo=UTC)
PRICING_VERSION = "ds-v41-peak-20261010"
PRICING_FIELDS = frozenset({"version", "input_per_million", "output_per_million"})
LEDGER_SCHEMA = "r5-g5-ledger-v1"
DEFAULT_LEDGER_PATH = Path.home() / ".config/commerceops/r5-g5-ledger.json"
WindowStatus = Literal["NOT_OPEN", "ACTIVE", "EXPIRED"]


class U01NotEffective(RuntimeError):
    def __init__(self) -> None:
        super().__init__("U01_NOT_EFFECTIVE")


class U01ConfigMismatch(ValueError):
    """授权字段与已签主单/补充单不一致。"""


class LedgerError(RuntimeError):
    """台账损坏、越窗或与授权不一致；一律 fail-closed。"""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _aware(value: object, code: str) -> datetime:
    if type(value) is not str:
        raise U01ConfigMismatch(code)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise U01ConfigMismatch(code) from None
    if parsed.utcoffset() is None:
        raise U01ConfigMismatch(code)
    return parsed.astimezone(UTC)


def _decimal(value: object, code: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise U01ConfigMismatch(code)
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise U01ConfigMismatch(code) from None
    if not parsed.is_finite() or parsed < 0:
        raise U01ConfigMismatch(code)
    return parsed


def decimal_text(value: Decimal) -> str:
    return format(value, "f")


@dataclass(frozen=True)
class U01Grant:
    """与签署窗口/预算/工具清单/prompt 版本绑定；不符即拒。"""

    window_id: str
    starts_at: datetime
    ends_at: datetime
    max_calls: int
    budget_usd: Decimal
    stage_budget_usd: Decimal
    tools: tuple[str, ...]
    prompt_version: str

    def validate(self) -> None:
        if self.starts_at != U01_WINDOW_START or self.ends_at != U01_WINDOW_END:
            raise U01ConfigMismatch("U01_WINDOW_MISMATCH")
        if self.max_calls != U01_MAX_CALLS:
            raise U01ConfigMismatch("U01_CALL_LIMIT_MISMATCH")
        if self.budget_usd != U01_BUDGET_USD:
            raise U01ConfigMismatch("U01_BUDGET_MISMATCH")
        if self.stage_budget_usd != U01_STAGE_BUDGET_USD:
            raise U01ConfigMismatch("U01_STAGE_BUDGET_MISMATCH")
        if tuple(self.tools) != MODEL_TOOL_NAMES:
            raise U01ConfigMismatch("U01_TOOL_SET_MISMATCH")
        if self.prompt_version != TOOLS_PROMPT_VERSION:
            raise U01ConfigMismatch("U01_PROMPT_VERSION_MISMATCH")

    def window_status(self, now: datetime) -> WindowStatus:
        if now < self.starts_at:
            return "NOT_OPEN"
        return "ACTIVE" if now < self.ends_at else "EXPIRED"

    def active(self, now: datetime) -> bool:
        return self.window_status(now) == "ACTIVE"


def load_grant(path: Path) -> U01Grant:
    """严格读取授权 JSON；字段集固定，多余键拒绝。"""

    fields = {
        "window_id",
        "starts_at",
        "ends_at",
        "max_calls",
        "budget_usd",
        "stage_budget_usd",
        "tools",
        "prompt_version",
    }
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raise U01ConfigMismatch("U01_GRANT_UNREADABLE") from None
    if not isinstance(raw, dict) or set(raw) != fields:
        raise U01ConfigMismatch("U01_GRANT_FIELDS")
    tools = raw["tools"]
    if not isinstance(tools, list) or any(type(item) is not str for item in tools):
        raise U01ConfigMismatch("U01_TOOL_SET_MISMATCH")
    if type(raw["window_id"]) is not str or type(raw["prompt_version"]) is not str:
        raise U01ConfigMismatch("U01_GRANT_FIELDS")
    if type(raw["max_calls"]) is not int or isinstance(raw["max_calls"], bool):
        raise U01ConfigMismatch("U01_CALL_LIMIT_MISMATCH")
    grant = U01Grant(
        window_id=raw["window_id"],
        starts_at=_aware(raw["starts_at"], "U01_WINDOW_MISMATCH"),
        ends_at=_aware(raw["ends_at"], "U01_WINDOW_MISMATCH"),
        max_calls=raw["max_calls"],
        budget_usd=_decimal(raw["budget_usd"], "U01_BUDGET_MISMATCH"),
        stage_budget_usd=_decimal(raw["stage_budget_usd"], "U01_STAGE_BUDGET_MISMATCH"),
        tools=tuple(tools),
        prompt_version=raw["prompt_version"],
    )
    grant.validate()
    return grant


def _empty_state(grant: U01Grant, stage: str) -> dict[str, Any]:
    return {
        "schema_version": LEDGER_SCHEMA,
        "window_id": grant.window_id,
        "prompt_version": grant.prompt_version,
        "stage": stage,
        "max_calls": grant.max_calls,
        "budget_usd": decimal_text(grant.budget_usd),
        "stage_budget_usd": decimal_text(grant.stage_budget_usd),
        "cumulative_calls": 0,
        "cumulative_cost": "0",
        "cumulative_stage_cost": "0",
        "stop_required": False,
        "calls": [],
    }


def _totals(calls: list[dict[str, Any]], stage: str) -> tuple[Decimal | None, Decimal | None, bool]:
    total = Decimal(0)
    stage_total = Decimal(0)
    unknown = False
    for entry in calls:
        value = entry.get("cost_estimate")
        if value is None:
            unknown = True
            continue
        cost = Decimal(str(value))
        total += cost
        if entry.get("stage") == stage:
            stage_total += cost
    return (None if unknown else total, None if unknown else stage_total, unknown)


def _check_calls(calls: object) -> list[dict[str, Any]]:
    if not isinstance(calls, list):
        raise LedgerError("LEDGER_CORRUPT")
    entries: list[dict[str, Any]] = []
    for entry in calls:
        if not isinstance(entry, dict):
            raise LedgerError("LEDGER_CORRUPT")
        entries.append(entry)
    return entries


class _FileLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.stream: Any = None

    def __enter__(self) -> "_FileLock":
        descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        self.stream = os.fdopen(descriptor, "w")
        fcntl.flock(self.stream.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, *_: object) -> None:
        if self.stream is not None:
            fcntl.flock(self.stream.fileno(), fcntl.LOCK_UN)
            self.stream.close()
            self.stream = None


class G5Ledger:
    """仓库外原子 JSON 台账；实现 Admission，reserve 成功即视为已占用上界成本。"""

    def __init__(
        self,
        path: Path,
        grant: U01Grant,
        *,
        stage: str = "g5",
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        if not path.is_absolute():
            raise LedgerError("LEDGER_PATH_NOT_ABSOLUTE")
        if path.is_symlink():
            raise LedgerError("LEDGER_SYMLINK")
        grant.validate()
        self.path = path
        self.lock_path = path.with_name(path.name + ".lock")
        self.grant = grant
        self.stage = stage
        self._clock = clock
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self._locked():
            state = self._load(grant)
            self._validated(state)
            if not path.exists():
                self._save(state)

    # -- 公开读取 -------------------------------------------------------
    def state(self) -> dict[str, Any]:
        with self._locked():
            return self._validated(self._load(self.grant))

    async def reserve(self, request: BudgetRequest) -> Reservation | None:
        return self.reserve_sync(request)

    def reserve_sync(self, request: BudgetRequest) -> Reservation | None:
        with self._locked():
            state = self._validated(self._load(self.grant))
            if state["stop_required"]:
                return None
            calls = _check_calls(state["calls"])
            count = len(calls)
            if count >= self.grant.max_calls:
                state["stop_required"] = True
                self._save(state)
                return None
            cost = request.cost_upper_bound
            entry: dict[str, Any] = {
                "call_id": request.request_id,
                "timestamp_utc": self._clock().astimezone(UTC).isoformat(),
                "model": request.requested_model,
                "prompt_version": request.prompt_version,
                "stage": self.stage,
                "input_tokens": request.input_tokens,
                "output_tokens": request.output_tokens,
                "cost_estimate": None if cost is None else decimal_text(cost),
                "cumulative_calls": count + 1,
                "cumulative_cost": None,
                "stop_required": False,
            }
            calls.append(entry)
            total, stage_total, unknown = _totals(calls, self.stage)
            if cost is None or unknown or total is None or stage_total is None:
                # 未知成本记 null（不记 0），停止且不放行本次调用。
                entry["cumulative_cost"] = None
                entry["stop_required"] = True
                state["stop_required"] = True
                state["calls"] = calls
                state["cumulative_calls"] = len(calls)
                state["cumulative_cost"] = None
                state["cumulative_stage_cost"] = None
                self._save(state)
                return None
            elif total > self.grant.budget_usd or stage_total > self.grant.stage_budget_usd:
                calls.pop()
                state["stop_required"] = True
                self._save(state)
                return None
            else:
                stop = (
                    len(calls) >= self.grant.max_calls
                    or total >= self.grant.budget_usd
                    or stage_total >= self.grant.stage_budget_usd
                )
                entry["cumulative_cost"] = decimal_text(total)
                entry["stop_required"] = stop
                state["stop_required"] = stop
            state["calls"] = calls
            state["cumulative_calls"] = len(calls)
            state["cumulative_cost"] = None if total is None else decimal_text(total)
            state["cumulative_stage_cost"] = (
                None if stage_total is None else decimal_text(stage_total)
            )
            self._save(state)
            return Reservation(request.request_id, request.request_hash)

    def settle(self, call_id: str, usage: Usage | None, cost: Decimal | None) -> None:
        """回填实际 usage/cost；未知记 null（非 0）并置 stop_required。"""

        with self._locked():
            state = self._validated(self._load(self.grant))
            calls = _check_calls(state["calls"])
            target = next((entry for entry in reversed(calls) if entry["call_id"] == call_id), None)
            if target is None:
                raise LedgerError("LEDGER_UNKNOWN_CALL")
            target["output_tokens"] = None if usage is None else usage.output_tokens
            target["cost_estimate"] = None if usage is None or cost is None else decimal_text(cost)
            total, stage_total, unknown = _totals(calls, self.stage)
            stop = (
                unknown
                or len(calls) >= self.grant.max_calls
                or (total is not None and total >= self.grant.budget_usd)
                or (stage_total is not None and stage_total >= self.grant.stage_budget_usd)
            )
            target["stop_required"] = stop
            state["stop_required"] = stop
            state["cumulative_calls"] = len(calls)
            state["cumulative_cost"] = None if total is None else decimal_text(total)
            state["cumulative_stage_cost"] = (
                None if stage_total is None else decimal_text(stage_total)
            )
            self._save(state)

    # -- 内部 -----------------------------------------------------------
    def _validated(self, state: dict[str, Any]) -> dict[str, Any]:
        expected = _empty_state(self.grant, self.stage)
        for field in (
            "schema_version",
            "window_id",
            "prompt_version",
            "stage",
            "max_calls",
            "budget_usd",
            "stage_budget_usd",
        ):
            if state.get(field) != expected[field]:
                raise LedgerError("LEDGER_MISMATCH")
        _check_calls(state.get("calls"))
        return state

    def _load(self, grant: U01Grant) -> dict[str, Any]:
        if not self.path.exists():
            return _empty_state(grant, self.stage)
        try:
            raw = json.loads(self.path.read_text())
        except (OSError, ValueError):
            raise LedgerError("LEDGER_CORRUPT") from None
        if not isinstance(raw, dict):
            raise LedgerError("LEDGER_CORRUPT")
        return raw

    def _save(self, state: dict[str, Any]) -> None:
        payload = (json.dumps(state, ensure_ascii=True, indent=1, sort_keys=True) + "\n").encode()
        descriptor, name = tempfile.mkstemp(
            dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp"
        )
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.path)
            os.chmod(self.path, 0o600)
        except BaseException:
            try:
                os.unlink(name)
            except OSError:
                pass
            raise

    def _locked(self) -> "_FileLock":
        return _FileLock(self.lock_path)


def _positive_price(value: object, code: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise U01ConfigMismatch(code)
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        raise U01ConfigMismatch(code) from None
    if not parsed.is_finite() or parsed <= 0:
        raise U01ConfigMismatch(code)
    return parsed


def load_pricing(path: Path) -> Pricing:
    """严格读取 G5 pricing 文件：仅 3 字段、固定版本、正有限价格。"""

    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        raise U01ConfigMismatch("PRICING_UNREADABLE") from None
    if not isinstance(raw, dict) or set(raw) != PRICING_FIELDS:
        raise U01ConfigMismatch("PRICING_FIELDS")
    version = raw["version"]
    if type(version) is not str or version != PRICING_VERSION:
        raise U01ConfigMismatch("PRICING_VERSION_MISMATCH")
    return Pricing(
        version=version,
        input_per_million=_positive_price(raw["input_per_million"], "PRICING_AMOUNT"),
        output_per_million=_positive_price(raw["output_per_million"], "PRICING_AMOUNT"),
    )


@dataclass(frozen=True)
class PreflightCheck:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class PreflightReport:
    ok: bool
    window: WindowStatus
    checks: tuple[PreflightCheck, ...]


def _pricing_checks(path: Path) -> tuple[PreflightCheck, ...]:
    if path.is_symlink():
        return (PreflightCheck("pricing_file", False, "SYMLINK"),)
    try:
        stat = path.stat()
    except OSError:
        return (PreflightCheck("pricing_file", False, "MISSING"),)
    checks = [
        PreflightCheck("pricing_file", path.is_file(), "TYPE"),
        PreflightCheck("pricing_permissions", (stat.st_mode & 0o777) == 0o600, "MODE"),
    ]
    try:
        load_pricing(path)
        checks.append(PreflightCheck("pricing_schema", True, "SCHEMA"))
    except U01ConfigMismatch as exc:
        checks.append(PreflightCheck("pricing_schema", False, str(exc)))
    return tuple(checks)


def _key_checks(path: Path) -> tuple[PreflightCheck, ...]:
    if path.is_symlink():
        return (PreflightCheck("key_file", False, "SYMLINK"),)
    try:
        stat = path.stat()
    except OSError:
        return (PreflightCheck("key_file", False, "MISSING"),)
    checks = [
        PreflightCheck("key_file", path.is_file(), "TYPE"),
        PreflightCheck("key_permissions", (stat.st_mode & 0o777) == 0o600, "MODE"),
        PreflightCheck("key_owner", stat.st_uid == os.getuid(), "OWNER"),
        PreflightCheck("key_size", 1 <= stat.st_size <= 512, "SIZE"),
    ]
    return tuple(checks)


def preflight(
    grant: U01Grant,
    key_file: Path,
    ledger: G5Ledger,
    pricing_file: Path,
    *,
    now: datetime | None = None,
) -> PreflightReport:
    """A3 专用预检：窗口/台账/工具集/prompt/key/pricing；不发起请求、不读 key 内容。"""

    moment = (now or _utcnow()).astimezone(UTC)
    checks: list[PreflightCheck] = []
    try:
        grant.validate()
        checks.append(PreflightCheck("grant", True, "CONFIG"))
    except U01ConfigMismatch as exc:
        checks.append(PreflightCheck("grant", False, str(exc)))
    checks.append(PreflightCheck("tools", tuple(grant.tools) == MODEL_TOOL_NAMES, "TOOL_SET"))
    checks.append(
        PreflightCheck("prompt_version", grant.prompt_version == TOOLS_PROMPT_VERSION, "PROMPT")
    )
    try:
        state = ledger.state()
        calls = len(_check_calls(state["calls"]))
        total = state["cumulative_cost"]
        stage_total = state["cumulative_stage_cost"]
        over = (
            bool(state["stop_required"])
            or calls >= grant.max_calls
            or (total is None)
            or (stage_total is None)
            or Decimal(str(total)) >= grant.budget_usd
            or Decimal(str(stage_total)) >= grant.stage_budget_usd
        )
        checks.append(PreflightCheck("ledger", not over, "STATE"))
        checks.append(
            PreflightCheck("ledger_path", os.access(ledger.path.parent, os.W_OK), "WRITABLE")
        )
    except LedgerError as exc:
        checks.append(PreflightCheck("ledger", False, str(exc)))
    checks.extend(_key_checks(key_file))
    checks.extend(_pricing_checks(pricing_file))
    return PreflightReport(
        ok=all(check.ok for check in checks),
        window=grant.window_status(moment),
        checks=tuple(checks),
    )


__all__ = [
    "DEFAULT_LEDGER_PATH",
    "G5Ledger",
    "LEDGER_SCHEMA",
    "LedgerError",
    "PRICING_VERSION",
    "PreflightCheck",
    "PreflightReport",
    "TOOLS_PROMPT_VERSION",
    "U01_BUDGET_USD",
    "U01_MAX_CALLS",
    "U01_STAGE_BUDGET_USD",
    "U01_WINDOW_END",
    "U01_WINDOW_START",
    "U01ConfigMismatch",
    "U01Grant",
    "U01NotEffective",
    "WindowStatus",
    "decimal_text",
    "load_grant",
    "load_pricing",
    "preflight",
]
