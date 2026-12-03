"""A3 工具注册表：逐工具声明 name/input/output/provenance/permission/预算/effect。"""

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from commerceops.application.commerce.readonly_inquiry_contracts import ProvenanceKind, Strict
from commerceops.application.r5.agent.contracts import (
    ALLOWED_EFFECTS,
    FORBIDDEN_EFFECTS,
    FORBIDDEN_NAME_TOKENS,
    MODEL_TOOL_MAP,
    MODEL_TOOL_NAMES,
    AgentToolPort,
    Domain,
    Effect,
)

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
DOMAINS: frozenset[str] = frozenset({"profit", "orders", "inventory", "catalog", "reports"})
if ALLOWED_EFFECTS & FORBIDDEN_EFFECTS:  # pragma: no cover - 静态不变量
    raise RuntimeError("EFFECT_SETS_OVERLAP")


class ToolRejected(ValueError):
    """注册被拒固定码；不进入注册表的工具对模型永不可见。"""


class ToolCatalogEntry(Strict):
    name: str
    domain: Domain
    effect: Effect
    description: str
    permission: str
    input_schema: dict[str, Any]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    domain: Domain
    effect: Effect
    description: str
    input_model: type[BaseModel]
    output_name: str
    provenance: tuple[ProvenanceKind, ...]
    permission: str
    max_calls_per_turn: int
    max_rows_per_call: int


@dataclass(frozen=True)
class ToolBinding:
    spec: ToolSpec
    port: AgentToolPort


class ToolRegistry:
    def __init__(self) -> None:
        self._bindings: dict[str, ToolBinding] = {}

    def register(self, binding: ToolBinding) -> None:
        spec = binding.spec
        if not isinstance(spec.name, str) or NAME_PATTERN.fullmatch(spec.name) is None:
            raise ToolRejected("INVALID_TOOL_NAME")
        if not isinstance(spec.effect, str) or spec.effect not in ALLOWED_EFFECTS:
            raise ToolRejected("FORBIDDEN_TOOL_EFFECT")
        lowered = spec.name.casefold()
        if any(token in lowered for token in FORBIDDEN_NAME_TOKENS):
            raise ToolRejected("FORBIDDEN_TOOL_NAME")
        if spec.domain not in DOMAINS:
            raise ToolRejected("UNKNOWN_DOMAIN")
        if not spec.description or not spec.permission or not spec.output_name:
            raise ToolRejected("INCOMPLETE_TOOL_SPEC")
        if not spec.provenance or any(kind not in _PROVENANCE for kind in spec.provenance):
            raise ToolRejected("INVALID_PROVENANCE")
        if spec.max_calls_per_turn < 1 or spec.max_rows_per_call < 1:
            raise ToolRejected("INVALID_TOOL_BUDGET")
        if spec.name in self._bindings:
            raise ToolRejected("DUPLICATE_TOOL")
        self._bindings[spec.name] = binding

    def get(self, name: str) -> ToolBinding | None:
        return self._bindings.get(name)

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._bindings))

    def catalog(self) -> tuple[ToolCatalogEntry, ...]:
        return tuple(
            ToolCatalogEntry(
                name=binding.spec.name,
                domain=binding.spec.domain,
                effect=binding.spec.effect,
                description=binding.spec.description,
                permission=binding.spec.permission,
                input_schema=binding.spec.input_model.model_json_schema(),
            )
            for _, binding in sorted(self._bindings.items())
        )

    def model_catalog(self) -> tuple[ToolCatalogEntry, ...]:
        """U-01 补充单 §2：模型可见集合固定 4 个（R4 名称），其余内部工具不暴露。"""

        entries: list[ToolCatalogEntry] = []
        for model_name in MODEL_TOOL_NAMES:
            binding = self._bindings.get(MODEL_TOOL_MAP[model_name])
            if binding is None:
                continue
            entries.append(
                ToolCatalogEntry(
                    name=model_name,
                    domain=binding.spec.domain,
                    effect=binding.spec.effect,
                    description=binding.spec.description,
                    permission=binding.spec.permission,
                    input_schema=binding.spec.input_model.model_json_schema(),
                )
            )
        return tuple(entries)


_PROVENANCE: frozenset[str] = frozenset(
    {
        "synthetic",
        "imported_synthetic",
        "test_store_api",
        "derived",
        "derived_simulation",
        "reference_document",
        "internal_runtime",
    }
)
