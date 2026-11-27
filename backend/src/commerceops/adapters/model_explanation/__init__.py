"""固定DeepSeek适配器；默认缺admission不发送；G5 授权/台账/预检同包导出。"""

from commerceops.adapters.model_explanation.deepseek import DeepSeekAdapter
from commerceops.adapters.model_explanation.tool_calls import (
    ToolCallModelAdapter,
)
from commerceops.adapters.model_explanation.tool_ledger import (
    TOOLS_PROMPT_VERSION,
    G5Ledger,
    U01Grant,
    U01NotEffective,
    load_grant,
    preflight,
)

__all__ = [
    "DeepSeekAdapter",
    "G5Ledger",
    "TOOLS_PROMPT_VERSION",
    "ToolCallModelAdapter",
    "U01Grant",
    "U01NotEffective",
    "load_grant",
    "preflight",
]
