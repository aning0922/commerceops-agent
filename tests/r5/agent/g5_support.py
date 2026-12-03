"""G5 测试夹具：授权/台账/请求构造；只写临时目录，不触网、不读真实 key。"""

import json
import os
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from commerceops.adapters.model_explanation.tool_ledger import (
    PRICING_VERSION,
    TOOLS_PROMPT_VERSION,
    U01_BUDGET_USD,
    U01_MAX_CALLS,
    U01_STAGE_BUDGET_USD,
    U01_WINDOW_END,
    U01_WINDOW_START,
    G5Ledger,
    U01Grant,
)
from commerceops.application.model_explanation.contracts import MODEL, BudgetRequest
from commerceops.application.r5.agent.contracts import MODEL_TOOL_NAMES


def grant(**overrides: object) -> U01Grant:
    values: dict[str, object] = {
        "window_id": "u01-g5-test",
        "starts_at": U01_WINDOW_START,
        "ends_at": U01_WINDOW_END,
        "max_calls": U01_MAX_CALLS,
        "budget_usd": U01_BUDGET_USD,
        "stage_budget_usd": U01_STAGE_BUDGET_USD,
        "tools": MODEL_TOOL_NAMES,
        "prompt_version": TOOLS_PROMPT_VERSION,
    }
    values.update(overrides)
    return U01Grant(**values)  # type: ignore[arg-type]


def grant_json(path: Path, **overrides: object) -> Path:
    value = grant(**overrides)
    path.write_text(
        json.dumps(
            {
                "window_id": value.window_id,
                "starts_at": value.starts_at.isoformat(),
                "ends_at": value.ends_at.isoformat(),
                "max_calls": value.max_calls,
                "budget_usd": str(value.budget_usd),
                "stage_budget_usd": str(value.stage_budget_usd),
                "tools": list(value.tools),
                "prompt_version": value.prompt_version,
            },
            indent=1,
        )
        + "\n"
    )
    return path


def ledger(path: Path, **overrides: object) -> G5Ledger:
    return G5Ledger(path, grant(**overrides))


def request(cost: str | None = "0.00336") -> BudgetRequest:
    return BudgetRequest(
        str(uuid4()),
        "a" * 64,
        "b" * 64,
        "deepseek",
        MODEL,
        TOOLS_PROMPT_VERSION,
        1000,
        800,
        "dsv41-test",
        "price-test",
        None if cost is None else Decimal(cost),
        "actual_provider",
    )


def key_file(path: Path, mode: int = 0o600) -> Path:
    path.write_text("test-key-not-real\n")
    os.chmod(path, mode)
    return path


def pricing_json(path: Path, **overrides: object) -> Path:
    values: dict[str, object] = {
        "version": PRICING_VERSION,
        "input_per_million": "0.30",
        "output_per_million": "1.20",
    }
    values.update(overrides)
    path.write_text(json.dumps(values) + "\n")
    os.chmod(path, 0o600)
    return path
