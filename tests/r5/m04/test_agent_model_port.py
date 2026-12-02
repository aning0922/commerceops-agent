"""M-04 模型端口选择：默认离线 stub；live 缺配置/窗口非 ACTIVE 一律拒绝且不读 key。"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from commerceops.adapters.model_explanation.tool_ledger import (
    U01_WINDOW_END,
    U01_WINDOW_START,
)
from commerceops.application.r5.agent.contracts import AgentChoicePort
from commerceops.application.r5.agent.http_contracts import AgentTurnRequest
from commerceops.application.replenishment.contracts import WebActor
from commerceops.infrastructure.r5_agent_runtime import (
    ModelNotEnabled,
    R5AgentRuntime,
)

from tests.r5.m04 import support

pytestmark = pytest.mark.offline
ACTOR = WebActor(uuid4(), uuid4(), uuid4(), uuid4(), 1)


def _command() -> AgentTurnRequest:
    return AgentTurnRequest.model_validate_json(json.dumps(support.turn()))


def _chooser(runtime: R5AgentRuntime) -> AgentChoicePort:
    context = runtime.context(ACTOR, _command())
    return runtime.chooser(context, runtime.registry())


def test_default_mode_uses_offline_stub() -> None:
    chooser = _chooser(R5AgentRuntime(support.agent_config()))
    assert chooser.evidence_mode == "offline_stub"


def test_live_without_explicit_paths_is_model_not_enabled() -> None:
    runtime = R5AgentRuntime(support.agent_config(model_mode="live"))
    with pytest.raises(ModelNotEnabled) as caught:
        _chooser(runtime)
    assert caught.value.reason == "LIVE_NOT_CONFIGURED"


def test_live_window_not_open_rejects_before_reading_key(tmp_path: Path) -> None:
    grant = support.signed_window_grant(tmp_path)
    key = tmp_path / "never-read-key"
    runtime = R5AgentRuntime(
        support.agent_config(
            model_mode="live",
            grant=grant,
            key_file=key,
            pricing=tmp_path / "pricing.json",
            ledger=tmp_path / "ledger.json",
        ),
        clock=lambda: U01_WINDOW_START - timedelta(hours=1),
    )
    with pytest.raises(ModelNotEnabled) as caught:
        _chooser(runtime)
    assert caught.value.reason == "U01_WINDOW_NOT_ACTIVE"
    assert not key.exists()


def test_live_window_expired_rejects(tmp_path: Path) -> None:
    grant = support.signed_window_grant(tmp_path)
    runtime = R5AgentRuntime(
        support.agent_config(
            model_mode="live",
            grant=grant,
            key_file=tmp_path / "never-read-key",
            pricing=tmp_path / "pricing.json",
            ledger=tmp_path / "ledger.json",
        ),
        clock=lambda: U01_WINDOW_END + timedelta(seconds=1),
    )
    with pytest.raises(ModelNotEnabled) as caught:
        _chooser(runtime)
    assert caught.value.reason == "U01_WINDOW_NOT_ACTIVE"


def test_live_malformed_grant_is_model_not_enabled(tmp_path: Path) -> None:
    grant = tmp_path / "grant.json"
    grant.write_text("{}")
    runtime = R5AgentRuntime(
        support.agent_config(
            model_mode="live",
            grant=grant,
            key_file=tmp_path / "never-read-key",
            pricing=tmp_path / "pricing.json",
            ledger=tmp_path / "ledger.json",
        ),
        clock=lambda: datetime(2026, 12, 2, 14, 30, tzinfo=UTC),
    )
    with pytest.raises(ModelNotEnabled) as caught:
        _chooser(runtime)
    assert caught.value.reason == "U01_CONFIG_INVALID"
