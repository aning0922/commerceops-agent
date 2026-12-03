"""M-04 Agent 端点显式部署配置；不加载隐式夹具、不读取模型 key。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, model_validator

from commerceops.infrastructure.web_config import private_bytes

ModelMode = Literal["offline_stub", "live"]
OfflineScenario = Literal["cross_domain", "profit"]


@dataclass(frozen=True)
class R5AgentConfig:
    """端点运行配置；路径必须显式给出，启用时夹具与金标目录必需。"""

    enabled: bool = False
    fixture_directory: Path | None = None
    golden_directory: Path | None = None
    fixture_case: str = "baseline"
    model_mode: ModelMode = "offline_stub"
    offline_scenario: OfflineScenario = "cross_domain"
    grant: Path | None = None
    key_file: Path | None = None
    pricing: Path | None = None
    ledger: Path | None = None


def _bounded_path(value: Path | None) -> Path | None:
    if value is None:
        return None
    if not value.is_absolute() or ".." in value.parts:
        raise ValueError("INVALID_R5_AGENT_DEPLOYMENT")
    return value


class R5AgentDeployment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    schema_version: Literal["r5-agent-deployment-v1"]
    enabled: bool = False
    fixture_directory: Path | None = None
    fixture_case: Literal["baseline"] = "baseline"
    golden_directory: Path | None = None
    model_mode: Literal["offline_stub", "live"] = "offline_stub"
    offline_scenario: Literal["cross_domain", "profit"] = "cross_domain"
    grant: Path | None = None
    key_file: Path | None = None
    pricing: Path | None = None
    ledger: Path | None = None

    @model_validator(mode="before")
    @classmethod
    def boolean_flags(cls, value: Any) -> Any:
        if isinstance(value, dict) and "enabled" in value and type(value["enabled"]) is not bool:
            raise ValueError("INVALID_R5_AGENT_DEPLOYMENT")
        return value

    @model_validator(mode="after")
    def explicit_paths(self) -> Self:
        for field in (
            "fixture_directory",
            "golden_directory",
            "grant",
            "key_file",
            "pricing",
            "ledger",
        ):
            _bounded_path(getattr(self, field))
        if self.enabled and (self.fixture_directory is None or self.golden_directory is None):
            raise ValueError("R5_AGENT_FIXTURES_REQUIRED")
        return self

    @classmethod
    def load(cls, path: Path) -> "R5AgentDeployment":
        try:
            return cls.model_validate_json(private_bytes(path))
        except (OSError, ValueError):
            raise ValueError("INVALID_R5_AGENT_DEPLOYMENT") from None

    def runtime(self) -> R5AgentConfig:
        return R5AgentConfig(
            enabled=self.enabled,
            fixture_directory=self.fixture_directory,
            golden_directory=self.golden_directory,
            fixture_case=self.fixture_case,
            model_mode=self.model_mode,
            offline_scenario=self.offline_scenario,
            grant=self.grant,
            key_file=self.key_file,
            pricing=self.pricing,
            ledger=self.ledger,
        )


__all__ = ["R5AgentConfig", "R5AgentDeployment"]
