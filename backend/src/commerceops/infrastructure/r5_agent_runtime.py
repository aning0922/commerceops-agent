"""M-04 Agent 运行时：离线装配复用、模型端口选择与逐轮身份复核。

默认仅离线 stub；live 只有在显式配置 grant/key/ledger/pricing 且 U-01 窗口
ACTIVE、预检通过时才构造真实适配器，否则以固定码 MODEL_NOT_ENABLED 拒绝，
不静默降级。本模块不写业务表、不发起网络请求。
"""

import asyncio
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import SecretStr

from commerceops.adapters.commerce.mock import Fixture
from commerceops.adapters.model_explanation.tool_calls import (
    ToolCallModelAdapter,
    build_tool_messages,
)
from commerceops.adapters.model_explanation.tool_ledger import (
    G5Ledger,
    LedgerError,
    U01ConfigMismatch,
    U01NotEffective,
    load_grant,
    load_pricing,
    preflight,
)
from commerceops.application.r5.agent.assembly import (
    build_runtime_registry,
    fixture_skus,
    golden_binding,
    load_commerce_fixture,
    load_complete_profit_source,
)
from commerceops.application.r5.agent.contracts import (
    AgentCall,
    AgentChoicePort,
    AgentContext,
    AgentIdentityPort,
)
from commerceops.application.r5.agent.http_contracts import AgentTurnRequest
from commerceops.application.r5.agent.registry import ToolRegistry
from commerceops.application.r5.agent.stub import OfflineStubChooser
from commerceops.application.replenishment.contracts import WebActor, WebFailure
from commerceops.infrastructure.database import DatabaseSettings, connect
from commerceops.infrastructure.p204_token_counter import VerifiedTextCounter
from commerceops.infrastructure.r5_agent_config import R5AgentConfig
from commerceops.infrastructure.web_sessions import role_scope

PERMISSIONS = frozenset({"commerce.read", "r5.profit.read"})
AUTH_ROLES = ("operator", "approver")


class AgentUnavailable(RuntimeError):
    """夹具/配置不可用：以 SERVICE_UNAVAILABLE 拒绝，不降级。"""


class ModelNotEnabled(RuntimeError):
    """live 未配置或窗口非 ACTIVE：以 MODEL_NOT_ENABLED 拒绝，不降级。

    reason 只用于测试/日志核对，不回显到 HTTP 响应。
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class HttpAgentIdentity:
    """每次复核都读取当前 PG 权限；撤权后已执行结果不再进入下一轮。"""

    def __init__(self, settings: DatabaseSettings, actor: WebActor, shop_id: UUID) -> None:
        self._settings, self._actor, self._shop_id = settings, actor, shop_id

    def _check(self) -> bool:
        try:
            with connect(self._settings) as db:
                return any(role_scope(db, self._actor, self._shop_id, role) for role in AUTH_ROLES)
        except WebFailure:
            # 会话撤销/过期或身份失效：按拒绝处理，由引擎收敛为 access_denied。
            return False

    async def authorize(self, context: AgentContext, call: AgentCall | None) -> bool:
        return await asyncio.to_thread(self._check)

    async def permits(self, context: AgentContext, permission: str) -> bool:
        if permission not in PERMISSIONS:
            return False
        return await asyncio.to_thread(self._check)


class R5AgentRuntime:
    """按部署配置加载一次夹具；未启用的运行时不加载任何文件。"""

    def __init__(
        self,
        config: R5AgentConfig,
        *,
        clock: Callable[[], datetime] = _utcnow,
    ) -> None:
        self.config = config
        self._clock = clock
        self._lock = threading.Lock()
        self._fixture: Fixture | None = None
        self._registry: ToolRegistry | None = None
        self._binding: str | None = None

    @property
    def enabled(self) -> bool:
        return bool(
            self.config.enabled
            and self.config.fixture_directory is not None
            and self.config.golden_directory is not None
        )

    def _build(self) -> None:
        fixtures = self.config.fixture_directory
        golden = self.config.golden_directory
        if not self.enabled or fixtures is None or golden is None:
            raise AgentUnavailable
        if self._registry is not None:
            return
        with self._lock:
            if self._registry is not None:
                return
            fixture = load_commerce_fixture(fixtures, self.config.fixture_case)
            source = load_complete_profit_source(
                golden,
                fixture.source.shop_id,
                timezone=fixture.source.timezone,
                observed_at=fixture.now,
            )
            if source is None:
                raise AgentUnavailable
            self._fixture = fixture
            self._registry = build_runtime_registry(fixture, source)
            self._binding = golden_binding(golden)

    def fixture(self) -> Fixture:
        self._build()
        if self._fixture is None:
            raise AgentUnavailable
        return self._fixture

    def registry(self) -> ToolRegistry:
        self._build()
        if self._registry is None:
            raise AgentUnavailable
        return self._registry

    def profit_binding(self) -> str:
        self._build()
        if self._binding is None:
            raise AgentUnavailable
        return self._binding

    def context(self, actor: WebActor, command: AgentTurnRequest) -> AgentContext:
        fixture = self.fixture()
        return AgentContext(
            request_id=str(uuid4()),
            principal_id=str(actor.principal_id),
            organization_id=str(actor.organization_id),
            shop_id=fixture.source.shop_id,
            identity_id=str(actor.identity_id),
            auth_version=actor.auth_version,
            source_binding=fixture.source.provenance.raw_hash,
            profit_binding=self.profit_binding(),
            question=command.question,
            shop_key=command.shop_key,
            period_from=command.period_from,
            period_to=command.period_to,
            timezone=fixture.source.timezone,
            initial_skus=command.skus or fixture_skus(fixture),
        )

    def identity(
        self, settings: DatabaseSettings, actor: WebActor, shop_id: UUID
    ) -> AgentIdentityPort:
        return HttpAgentIdentity(settings, actor, shop_id)

    def chooser(self, context: AgentContext, registry: ToolRegistry) -> AgentChoicePort:
        if not self.enabled:
            raise AgentUnavailable
        if self.config.model_mode == "offline_stub":
            return OfflineStubChooser(self.config.offline_scenario)
        if self.config.model_mode != "live":
            raise ModelNotEnabled("MODEL_MODE_INVALID")
        paths = {
            name: getattr(self.config, name) for name in ("grant", "key_file", "pricing", "ledger")
        }
        if any(value is None for value in paths.values()):
            raise ModelNotEnabled("LIVE_NOT_CONFIGURED")
        now = self._clock()
        grant_path = _path(paths["grant"])
        key_file = _path(paths["key_file"])
        pricing_path = _path(paths["pricing"])
        ledger_path = _path(paths["ledger"])
        try:
            grant = load_grant(grant_path)
        except (OSError, ValueError, U01ConfigMismatch):
            raise ModelNotEnabled("U01_CONFIG_INVALID") from None
        if grant.window_status(now) != "ACTIVE":
            raise ModelNotEnabled("U01_WINDOW_NOT_ACTIVE")
        try:
            pricing = load_pricing(pricing_path)
            ledger = G5Ledger(ledger_path, grant)
            report = preflight(grant, key_file, ledger, pricing_path, now=now)
        except (OSError, ValueError, LedgerError, U01ConfigMismatch, U01NotEffective):
            raise ModelNotEnabled("U01_PREFLIGHT_FAILED") from None
        if not report.ok:
            raise ModelNotEnabled("U01_PREFLIGHT_FAILED")
        catalog = registry.model_catalog()
        counter = VerifiedTextCounter()
        try:
            counter.render(build_tool_messages(context, (), catalog))
            key = SecretStr(key_file.read_text().strip())
            return ToolCallModelAdapter(
                api_key=key,
                catalog=catalog,
                grant=grant,
                token_counter=counter,
                admission=ledger,
                pricing=pricing,
                ledger=ledger,
                clock=self._clock,
            )
        except (OSError, ValueError, U01ConfigMismatch, U01NotEffective):
            raise ModelNotEnabled("U01_ADAPTER_REFUSED") from None


def _path(value: Path | None) -> Path:
    if value is None:
        raise ModelNotEnabled("LIVE_NOT_CONFIGURED")
    return value


__all__ = [
    "AgentUnavailable",
    "HttpAgentIdentity",
    "ModelNotEnabled",
    "R5AgentRuntime",
]
