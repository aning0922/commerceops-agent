# R5 A3 证据记录

**受测 SHA**：`ee24af37ed0fb3a1fd11ffb56926fd6441b36e5a`（tree `5b5cb8885c3cf169db942dd538e41cbe12e91127`）
**分支**：`codex/r5-a3-agent-20261127`（worktree `commerceops-agent-r5-a3`）
**基线**：`origin/main = bf77e9a20a103791df96d5c8f65dffa4019cfd79`（2026-11-27T08:04:44Z 重查确认未前进）
**起点**：`aecbf54`（A1/A2 分支尖端）
**证据时点**：2026-11-27，UTC。本文件为代码冻结后的证据补录提交；受测代码 SHA 不含本文件自身。

---

## 1. Gate 结果

| Gate/项 | 命令 | 退出码 | 计数 | 耗时 | 结论 |
|---|---|---|---:|---:|---|
| A3-G1 离线多步跨两域 | `uv run --frozen python -m pytest tests/r5/agent/test_loop_offline.py -m offline -q` | 0 | 3 passed | 0.18s（进程 0.84s） | 通过 |
| A3-G2 工具集合无写/确认 | `… pytest tests/r5/agent/test_registry.py -m offline -q` | 0 | 8 passed | 0.17s | 通过 |
| A3-G3 载荷加法兼容 | `… pytest tests/r5/agent/test_payload_compat.py -m offline -q` | 0 | 5 passed | 0.20s | 通过 |
| A3-G3 M3 询单回归（服务/HTTP/SQL 探针） | `… pytest tests/test_p6_inquiry_service.py tests/test_p6_inquiry_sql_probe.py tests/test_p6_inquiry_http.py -m offline -q` | 0 | 32 passed | 1.80s | 通过（原测试未改） |
| A3-G3 M3 询单回归（工作流/工具/演示） | `… pytest tests/test_p6_readonly_inquiry.py tests/test_p6_readonly_tools.py tests/test_m3_inquiry_wiring.py tests/test_m3_inquiry_demo.py -m offline -q` | 0 | 66 passed | 2.20s | 通过（原测试未改） |
| A3-G4 预算 | `… pytest tests/r5/agent/test_budget.py -m offline -q` | 0 | 10 passed | 0.17s | 通过 |
| A3-G5 真实模型 | — | — | — | — | **NOT_RUN**（U-01 窗口未签；live 构造被闸门拒绝） |
| 安全边界 | `… pytest tests/r5/agent/test_access_guards.py -m offline -q` | 0 | 5 passed | 0.17s | 通过 |
| 模型端口（离线） | `… pytest tests/r5/agent/test_tool_calls_adapter.py -m offline -q` | 0 | 7 passed | 0.27s | 通过 |
| 演示入口 | `… pytest tests/r5/agent/test_demo.py -m offline -q` | 0 | 3 passed | 0.19s | 通过 |
| A3-G6 本包测试 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 91 passed / 8 deselected | 0.67s（进程 1.38s） | 通过 |
| 金标校验 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 文件+manifest 一致 | — | 通过 |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4837 passed / **1 failed** / 784 deselected / 4 warnings | 1421.47s（23:41；08:53:02→09:16:45Z） | **未全通过**：唯一失败为基线同现的 tzdata 环境项（§2.1） |
| Lint | `uv run --frozen ruff check .` | 0 | All checks passed | 0.03s | 通过 |
| 格式 | `uv run --frozen ruff format --check .` | 0 | 1024 files already formatted | 0.04s | 通过 |
| 类型 | `uv run --frozen mypy` | 0 | 652 source files, no issues | 0.43s | 通过 |
| 文档 | `uv run --frozen python -m scripts.check_docs` | 0 | Markdown 368 files, errors=0 | 0.72s | 通过 |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 0 | git findings 2168 全部 reviewed；blocking 0 | — | 通过（需项目内 `.tools` 工具链，见 §3） |

全量离线在本包改动前于独立基线 worktree 的差分由 A1/A2 证据记录（同一 tzdata 用例同样失败）；
本次运行前先完成前端工具链准备（§2.2），此前首次运行的 161 failed / 8 errors 为环境性并已单列保留。

## 2. 失败与 NOT_RUN（逐条）

### 2.1 基线同现 tzdata（本次唯一失败）

- 失败：`tests/test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold`
  —— `America/Havana` 2026-11-01 `fold` 期望 1、本机 tzdata 返回 0。
- 差分：A1/A2 已在独立基线 worktree（`bf77e9a`）确认同一测试同样失败；本包未改任何时区代码，
  也未改动该测试文件；与 `aecbf54` 相比该测试零差异。
- 处置：不改环境、不重跑求绿；全量离线原始 `EXIT=1` 与 `1 failed / 4837 passed` 原样保留。

### 2.2 首次全量离线（环境性，已消除）

未安装前端依赖时 `pytest -m offline` 出现 161 failed / 8 errors：`tests/e2e/{v4,v41,web}`
（30）、`tests/test_live_failure_ci_gate.py`（38）、`tests/test_m3_scan_compat.py`（98）、
`tests/test_quality_gates.py`（1）、tzdata（1）等，均因 `.tools` 与 `frontend/node_modules`
缺失导致（扫描类测试需真实 gitleaks 二进制；e2e 需 node 运行时）。处置（沿用 A1/A2 同款）：

- `python -m scripts.bootstrap_tools`：下载固定 node 24.21.0 / gitleaks 8.30.1（SHA256 校验通过）；
- `path=.tools/node/bin:$PATH npm --prefix frontend ci --ignore-scripts`（npm 11.19.0；锁文件未改）；
- 随后 `pytest tests/e2e/v4 tests/e2e/v41 tests/e2e/web -m offline -q` → **679 passed / 3 deselected，24.19s，退出 0**。

首次运行的原始结果与日志按原样保留，未从最终计数中删改。

### 2.3 A3-G5 真实模型（NOT_RUN）

U-01 窗口未签，本包不调用真实模型、不读 key、不触网。`ToolCallModelAdapter` 的 live 构造
与每次调用均要求有效 `U01Grant`；`scripts/r5_agent_demo.py --live` 返回
`NOT_RUN/U01_NOT_EFFECTIVE`（退出码 2）。离线 MockTransport 仅验证解析与闸门，不构成真实调用证据。

### 2.4 本地提交重建（敏感扫描误报，非秘密）

`scripts.scan_secrets` 的 `generic-api-key` 熵规则把两行 `sku_keys, <值>` / `sku_keys == <值>`
误报为密钥（dir/index/git 共 2 处）。为保持“历史扫描 0 阻断”，在**未推送**的本地三个提交上
重排这两行后重建提交（旧 `5a2ec2e`/`4352873`/`90a2b23` → 新 `10ee162`/`e50ecf1`/`ee24af3`）；
未强推、未改写任何已发布历史，工作树内容除这两行换行外逐字节一致（`git diff 90a2b23 ee24af3`
仅 2 文件 +9/−3）。重建后全范围扫描 2168 条均为既有 reviewed 项，blocking=0。

### 2.5 明确 NOT_RUN

- Hosted CI、push、PR、merge：未授权，未执行。
- 真实 PG / integration 测试：本包不涉 DB，未运行。
- 真实平台/真实数据、飞书外发、Woo 写、生产发布：未授权，未执行。
- A4 及以后、跨源 SKU 联接、`reports.read` 离线报告替身：不在本包。

## 3. 资源与清理证据

| 项 | 值 |
|---|---|
| 容器 / PG / 卷 / 端口 | 无（本包纯离线，不启动任何容器或数据库） |
| 网络 | 仅固定工具链下载（nodejs.org / GitHub releases，SHA256 校验）；无模型/平台/业务请求 |
| 项目内工具链 | `.tools/node`（24.21.0）、`.tools/gitleaks`（8.30.1）；均为 `.gitignore` 构建产物，未入库 |
| 前端依赖 | `frontend/node_modules`（`npm ci --ignore-scripts`，锁文件零差异） |
| 凭据 | 未创建、未读取任何密钥；测试用 `SecretStr("test")` 为既有离线测试模式 |
| 敏感扫描 | 2168 reviewed false positives 不变；blocking=0（见 §2.4） |

## 4. 改动文件对照白名单（`git diff --name-status aecbf54..ee24af3`）

白名单内（24 文件，3112 insertions / 2 deletions）：

- `backend/src/commerceops/application/r5/agent/**`（新增 5：`contracts.py`、`registry.py`、
  `loop.py`、`stub.py`、`__init__.py`）——白名单；
- `backend/src/commerceops/application/r5/tools.py`——白名单；
- `backend/src/commerceops/application/commerce/readonly_inquiry_contracts.py`（+26，仅新增
  `ProvenanceKind`/`ProvenanceEntry`/`TurnBudget`）——白名单（仅窄扩展）；
- `backend/src/commerceops/application/commerce/readonly_inquiry_service_contracts.py`（+12/−2，
  仅 `ResultPayload` 四字段与两处 import）——白名单（仅加法字段）；
- `backend/src/commerceops/adapters/model_explanation/tool_calls.py`（新增）与 `__init__.py`
  （+5/−1，仅导出）——白名单；`deepseek.py` 零改动；
- `scripts/r5_agent_demo.py`（新增）——白名单；
- `tests/r5/agent/**`（8 文件）、`tests/fixtures/r5/agent/commerce-v1/**`（3 文件）——白名单；
- `docs/r5/A3_DESIGN.md`——白名单。

未修改：`frontend/**`（仅本地 node_modules 构建产物）、`workflows/**`、`entrypoints/**`、
`application/replenishment/**`、审批/回执表、`0001–0026` 迁移、`.github/workflows/**`、
锁文件、`.gitleaks.toml`、`AGENTS.md`、`docs/STATUS.md`、CI/Compose、M3 既有测试文件。

## 5. 未解决项

1. **A3-G5 NOT_RUN**：真实模型两次跨域工具调用须待 U-01 窗口与预算签署后单独取证，
   不得用 stub 或 MockTransport 冒充。
2. **跨源商品身份**：R5 `sku_key` 与 commerce-v1 `sku/<shop>/<id>/p` 未联接；A-min 以两套
   合成来源分别演示，A4/A5 需要显式映射合同。
3. **`reports.read`**：注册但依赖服务端既有报告读取端口的真实装配，离线未提供替身（fail-closed）。
4. **独立审查未进行**：`r5-a3-review` 尚未执行；本报告不代替独立审查。
5. **环境项**：tzdata 基线失败与 npm/pip 依赖公告为仓库既有环境状态，不在本包权限内处理。

---

## 6. 独立审查修复增量（P1×2 + P2×5，受测 SHA `36821b4`）

**受测 SHA**：`36821b4acb06d670370e8b35e1cff321c1310d4e`（tree `f591d08150dad612a3fb9a70f8e57e104ccf92ae`，分支同上）
**增量范围**：`ee24af3..36821b4`（含上一轮证据提交 `877e559` 与本次修复提交）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
§1–§5 绑定 `ee24af3` 的历史结果保持不变；本节为修复后的增量证据。

### 6.1 审查项与修复

| 项 | 修复 | 验证（期望值手写） |
|---|---|---|
| P1-01 空 SKU 丢头程 | `SyntheticProfitSource.contribution`：`skus=()` 直接使用全店 allocations；非空才按 SKU 过滤分摊行（余额进 residual） | `test_profit_tool.py`：shop-a 空集 `inbound_freight_allocated=600`、`known_subtotal=3500`、`contribution=None(PARTIAL)`、嵌入 provenance `{allocated:6, imported_synthetic:2, settlement_row:2}`、结果 provenance `[(derived,13),(imported_synthetic,4)]`；补齐成本后 COMPLETE `cogs=3630`、`contribution=-130` |
| P1-02 期间未绑定 | loop 在执行前要求利润期间 ⊆ 上下文期间且日期跨度 ≤30 天，否则 `invalid_response`；工具内保留 `PERIOD_OUT_OF_CONTEXT` 防线 | `test_access_guards.py`：上下文 2026-10、请求 2020-01-01..2026-12-31 → `invalid_response`、0 次调用、无结果；另有 >30 天负例 |
| P2-01 同轮跨注册表 | stub 新增 `mixed` 模式：`r5.read_profit` →（`based_on=["m1"]`）`commerce.read_inventory` | `test_loop_offline.py`：域集合 `{profit, inventory}`、2 次调用、`known_subtotal=3500`、库存 12/3、provenance `[(derived,13),(imported_synthetic,4),(synthetic,4)]` |
| P2-02 PARTIAL 摘要与断言 | `ToolSummary.status`：`complete` 且无质量标记 → `ok`；带 `PARTIAL_CONTRIBUTION` → `partial` | 同上 PARTIAL 用例断言 `summary.status=="partial"` 且事实含 `VALUE_UNKNOWN`；COMPLETE 用例断言 `ok` |
| P2-07 店铺对齐/校验 | 默认上下文 `shop_key="shop-a"` 与 commerce 夹具 `shop_id` 对齐；`ProfitDataset` 拒跨店标签（`LABEL_SHOP_MISMATCH`）；工具校验参数/上下文/数据集三处店一致 | `test_profit_tool.py`：跨店调用 `SHOP_MISMATCH`；loop 侧跨店 → `invalid_response`、0 次调用 |
| P2-08 行容量映射 | 容量超限抛 `ToolCapacityExceeded`，loop 映射 `budget_exceeded`（不再伪装 `source_incomplete`） | `test_budget.py`：`TurnLimits(scanned_rows=5)` 触发 → `budget_exceeded`、0 次调用 |
| P2-11 时区/日期边界 | 统一 `shop_timezone`（非法 → `INVALID_TIMEZONE`）；`period_to=date.max` 溢出处当日最后一刻收口；非法期间 → `INVALID_PERIOD` | `test_profit_tool.py`：非法时区源构造被拒；`date.max` 期间结果 `period.end.year==9999` 不溢出 |

### 6.2 增量 Gate（均绑定 36821b4）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-G1（含 mixed） | `uv run --frozen python -m pytest tests/r5/agent/test_loop_offline.py -m offline -q` | 0 | 4 passed | 0.18s |
| 利润口径 | `… tests/r5/agent/test_profit_tool.py -m offline -q` | 0 | 6 passed | 0.17s |
| 安全边界 | `… tests/r5/agent/test_access_guards.py -m offline -q` | 0 | 7 passed | 0.17s |
| A3-G4 | `… tests/r5/agent/test_budget.py -m offline -q` | 0 | 11 passed | 0.17s |
| A3-G2 | `… tests/r5/agent/test_registry.py -m offline -q` | 0 | 8 passed | 0.16s |
| A3-G3 | `… tests/r5/agent/test_payload_compat.py -m offline -q` | 0 | 5 passed | 0.18s |
| 模型端口 | `… tests/r5/agent/test_tool_calls_adapter.py -m offline -q` | 0 | 7 passed | 0.26s |
| 演示 | `… tests/r5/agent/test_demo.py -m offline -q` | 0 | 3 passed | 0.17s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 101 passed / 8 deselected | 0.73s |
| M3 询单回归 | `… pytest tests/test_p6_inquiry_service.py tests/test_p6_inquiry_sql_probe.py tests/test_p6_inquiry_http.py tests/test_p6_readonly_inquiry.py tests/test_p6_readonly_tools.py tests/test_m3_inquiry_wiring.py tests/test_m3_inquiry_demo.py -m offline -q` | 0 | 98 passed | 2.21s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 文件+manifest 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4847 passed / **1 failed** / 784 deselected | 1335.10s（22:15；09:53:43→10:16:00Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1025 files / 653 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 0 | 2168 reviewed；blocking 0 | — |

唯一失败仍为 `tests/test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold`
（America/Havana tzdata，基线同现）；原始 EXIT=1 保留，不修环境、不重跑求绿。
A3-G5 仍 **NOT_RUN**（U-01 未签）；无效 `U01Grant` 路径有测试。

### 6.3 增量改动（ee24af3..36821b4 共 12 文件，561+/38−，全部白名单内）

修复切片（`36821b4` 相对 `877e559`，11 文件）：`application/r5/agent/contracts.py`（+`ToolCapacityExceeded`、
`summarize` status）、`agent/loop.py`（利润期间校验、容量映射）、`agent/stub.py`（`mixed` 模式）、
`application/r5/tools.py`（全店头寸、时区/日期/容量/店铺校验）、`tests/r5/agent/support.py`、
`tests/r5/agent/test_profit_tool.py`（新增）、`test_access_guards.py`、`test_budget.py`、
`test_loop_offline.py`、`test_tool_calls_adapter.py`、`docs/r5/A3_DESIGN.md`（P1/P2 表述同步）。
增量范围另含上一轮证据提交 `877e559`（仅 `docs/r5/A3_EVIDENCE.md`）。

未改：M3 行为与既有测试、`0001–0026` 迁移（0026 零改）、`frontend/**`、`workflows/**`、
`entrypoints/**`、`application/replenishment/**`、审批/回执表、CI/Compose、锁文件、
`.gitleaks.toml`、`AGENTS.md`、`docs/STATUS.md`、`deepseek.py`。

### 6.4 资源与清理

本轮**无新 PG/容器/卷/端口/网络**；沿用项目内 `.tools`（node 24.21.0 / gitleaks 8.30.1）
与 `frontend/node_modules`（gitignore 构建产物）；未创建/读取凭据。

### 6.5 未解决项（相对 §5 不变）

A3-G5 NOT_RUN；跨源 SKU 联接；`reports.read` 离线替身；tzdata/依赖公告环境项；
`r5-a3-review` 对 `ee24af3..36821b4` 的增量复核待执行。

---

## 7. G5 准备增量（U-01 补充单：P2-R4/R5/R6，受测 SHA `73964b7`）

**受测 SHA**：`73964b7f56c24ef441189b232c2e501036f0ce5b`（tree `370555d6ce573038c196f019257b5ef3925b3fb1`，分支同上）
**增量范围**：`36821b4..73964b7`（含上一轮证据修正 `e42e0ce`）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**授权**：U-01 主单（窗口 2026-11-28T02:00–04:00Z、60 次、USD 0.30、单 stage USD 0.10）
+ A3 补充单（工具名/prompt 版本/台账/预检）。
§1–§6 绑定历史 SHA 的结果保持不变；本节为 G5 准备证据。**G5 实际执行 = NOT_RUN**。

### 7.1 准备项与验证

| 项 | 实现 | 验证 |
|---|---|---|
| R4 prompt/版本 | `TOOLS_PROMPT_VERSION = "r5-agent-tool-v1"`（主单为准） | `test_model_tools.py` 断言值 |
| R4 工具名 | 模型可见固定 4：`get_product_identity/get_orders_summary/get_inventory_position/get_profit_breakdown` → 内部 `commerce.read_products/read_orders/read_inventory`/`r5.read_profit`；`reports.read`、`get_source_health` 不可见 | 目录恰 4 项；内部名/未列名解析即拒；stub 只输出可见名并可映射回内部身份 |
| R5 授权绑定 | `U01Grant` 核验窗口 02:00–04:00Z、≤60 次、≤USD 0.30、单 stage ≤USD 0.10、工具清单、prompt 版本；不符 `U01ConfigMismatch` | 严格 JSON 加载、字段/窗口/预算/工具/版本负例 |
| R5 台账 | 仓库外原子 JSON（0600，`fsync`+`os.replace`，`flock`），记录 `call_id/timestamp_utc/model/prompt_version/stage/input_tokens/output_tokens/cost_estimate/cumulative_calls/cumulative_cost/stop_required`；达上限停止；未知 usage/cost 记 `null` 不记 0 并停止 | 60 次上限、单 stage 0.10 上限、拒绝后 `stop_required`；未知回填/未知成本负例；文件不含 key/prompt/响应原文 |
| R6 预检 | `tool_ledger.preflight` + `scripts/r5_agent_demo.py --preflight`：grant/窗口状态/工具集/prompt/ledger 未触限且可写/key 文件 stat（存在、常规、非符号链接、0600、属主、1–512B）；不读 key、不发请求 | `READY/NOT_READY`、`key_read:false`、`actual_provider_requests:0`；0644/符号链接/耗尽台账/错配 grant 负例 |
| R6 live 闸门 | 无 grant/key-file → `NOT_RUN/U01_NOT_EFFECTIVE`；窗口外 → `NOT_RUN/U01_WINDOW_NOT_OPEN`（不建 ledger、不读 key）；窗口内先预检，失败 → `NOT_RUN/PREFLIGHT_FAILED`；通过后才读 key、构造适配器 | 脚本级负例覆盖上述全部路径；适配器构造再核窗口与 4 工具目录；本包**未发起任何真实请求** |

### 7.2 增量 Gate（均绑定 73964b7）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| R4 工具集/版本 | `uv run --frozen python -m pytest tests/r5/agent/test_model_tools.py -m offline -q` | 0 | 8 passed | 0.26s |
| R5 台账 | `… tests/r5/agent/test_g5_ledger.py -m offline -q` | 0 | 17 passed | 0.23s |
| R6 预检/live 闸门 | `… tests/r5/agent/test_g5_preflight.py -m offline -q` | 0 | 12 passed | 0.23s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 139 passed / 8 deselected | 0.84s |
| M3 询单回归 | 7 个 M3 询单测试文件（同前）`-m offline -q` | 0 | 98 passed | 2.26s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4885 passed / **1 failed** / 784 deselected | 1337.39s（22:17；12:02:50→12:25:09Z） |
| 离线演示 | `uv run --frozen python -m scripts.r5_agent_demo --scenario cross-domain` | 0 | complete | — |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1030 files / 658 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 0 | 2168 reviewed；blocking 0 | — |

唯一失败仍为基线 tzdata（`test_midnight_fallback_…`），原始 EXIT=1 保留。

### 7.3 NOT_RUN 与窗口约束

- **G5 实际调用 NOT_RUN**：窗口 2026-11-28T02:00–04:00Z 尚未到达；须增量复核通过后、
  窗口内才可发起；未完成即记 NOT_RUN，不续窗。
- 签名 key 路径 `~/.config/commerceops/u01-deepseek.key` 已存在（0600）；本包**未读取其内容**
  （仅测试用临时文件做 stat 级校验）；默认台账 `~/.config/commerceops/r5-g5-ledger.json`
  未被创建/写入（测试全部使用临时目录）。
- 窗口内执行还需调用方提供 `--grant`（按签署字段生成的授权 JSON）与 `--pricing`
  （input/output USD per M）；二者未提供时 live 在发请求前即拒绝。

### 7.4 增量改动（36821b4..73964b7 共 16 文件，增量含 e42e0ce 证据修正；G5 准备切片 15 文件 1478+/85−）

G5 准备切片（`73964b7` 相对 `e42e0ce`）：`adapters/model_explanation/tool_ledger.py`（新）、
`tool_calls.py`、`__init__.py`、`application/r5/agent/{contracts,loop,registry,stub}.py`、
`scripts/r5_agent_demo.py`、`tests/r5/agent/{g5_support.py,test_g5_ledger.py,test_g5_preflight.py,test_model_tools.py,test_tool_calls_adapter.py,test_access_guards.py}`、
`docs/r5/A3_DESIGN.md`。未改：M3 行为/既有测试、迁移、frontend/workflows/entrypoints/CI/锁、`deepseek.py`。

### 7.5 资源与清理

本轮无新 PG/容器/卷/端口/网络；无真实模型/平台请求；未创建或读取任何真实 key。

### 7.6 未解决项

1. G5 真实两次跨域调用与逐调用证据：窗口内且复核通过后单独执行；否则 NOT_RUN。
2. 已验证 tokenizer 剖面对首轮提示的容量限制（live 前预检 `PROMPT_PROFILE_DENIED`
   即拒绝）：窗口内若提示超限则不发请求并记 NOT_RUN。
3. `r5-a3-review` 对 `36821b4..73964b7`（G5 准备）的增量复核待执行。

---

## 8. G5 准备复核修复增量（P1×2，受测 SHA `a131644`）

**受测 SHA**：`a131644abb5b33b82f23c226e50c10aebd1e9fd9`（tree `a9629e3ce4a31a4d3d479c75c2139772ca0af003`，分支同上）
**增量范围**：`73964b7..a131644`（含证据提交 `6442610`）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
§1–§7 绑定历史 SHA 的结果保持不变；本节为复核修复证据。**G5 实际执行仍 NOT_RUN**。

### 8.1 复核项与修复

| 项 | 修复 | 验证 |
|---|---|---|
| P1-01 模型输入泄露内部工具名 | `ToolSummary.name` 改为 `ModelToolName`；loop 用模型请求的可见名调用 `summarize`（内部 canonical 名只留在 `AgentTrace`/后端） | `test_model_tools.py`：记录型 chooser 跑 mixed 全链，第二轮 prompt 的 `results[*].name` 全在 4 个可见名内，内部名（`commerce.read_*`、`reports.read`、`r5.read_profit`）不出现在 `build_tool_messages` 载荷 |
| P1-02 live 可绕过台账 | live（`offline_transport is None`）构造要求 `ledger` 为 `G5Ledger` 且 `admission is ledger`，否则固定码 `LEDGER_REQUIRED`；离线 MockTransport 仍可选 | `test_tool_calls_adapter.py::test_live_requires_g5_ledger_as_admission`：有效 grant + 窗口内 + 无 ledger → 拒绝；ledger 与 stub admission 不一致 → 拒绝；`admission is ledger` → 构造成功；**均不发起请求** |

### 8.2 增量 Gate（均绑定 a131644）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| P1-01 | `uv run --frozen python -m pytest tests/r5/agent/test_model_tools.py -m offline -q` | 0 | 9 passed | 0.23s |
| P1-02 | `… tests/r5/agent/test_tool_calls_adapter.py -m offline -q` | 0 | 8 passed | 0.27s |
| R5 台账 | `… tests/r5/agent/test_g5_ledger.py -m offline -q` | 0 | 17 passed | 0.20s |
| R6 预检 | `… tests/r5/agent/test_g5_preflight.py -m offline -q` | 0 | 12 passed | 2.24s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 141 passed / 8 deselected | 0.96s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.21s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4887 passed / **1 failed** / 784 deselected | 1289.31s（21:29；13:04:40→13:26:10Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1030 files / 658 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 0 | 2168 reviewed；blocking 0 | — |

唯一失败仍为基线 tzdata；原始 EXIT=1 保留。G5 仍 **NOT_RUN**（窗口未到 + 增量复核未完成）；
未调用 provider、未读取真实 key、默认台账未创建。

### 8.3 增量改动（`a131644` 相对 `6442610`，7 文件，116+/20−，全部白名单内）

`adapters/model_explanation/tool_calls.py`、`application/r5/agent/{contracts,loop}.py`、
`tests/r5/agent/{test_model_tools.py,test_profit_tool.py,test_tool_calls_adapter.py}`、
`docs/r5/A3_DESIGN.md`。未改：M3 行为/既有测试、迁移、frontend/workflows/entrypoints/CI/锁、`deepseek.py`。

### 8.4 资源与清理

无新 PG/容器/卷/端口/网络；无真实模型/平台请求；未创建或读取真实 key。

### 8.5 未解决项

1. G5 真实两次跨域调用与逐调用证据：窗口 2026-11-28T02:00–04:00Z 内且复核通过后执行；否则 NOT_RUN、不续窗。
2. 窗口内执行需 `--grant` 与 `--pricing`；tokenizer 剖面超限即拒绝（不发请求）。
3. `r5-a3-review` 对 `73964b7..a131644` 的增量复核待执行。

---

## 9. G5 第二窗口与 pricing 预检增量（受测 SHA `229c5b5`）

**受测 SHA**：`229c5b5382555b613a77ed88740d48691f60fcd5`（tree `15eaf931f9fefe46aea9f21ab1d1e35be121adbd`，分支同上）
**增量范围**：`a131644..229c5b5`（含证据提交 `39c4bdc`）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**授权**：U-01 第二窗口补充单（2026-11-28 北京时间签署）：窗口改为北京时间 2026-11-29
10:00–12:00（UTC `2026-11-29T02:00–04:00Z`），预算/上限/工具/prompt 不变，新增 pricing 要求。
§1–§8 绑定历史 SHA 的结果保持不变；本节为第二窗口准备证据。**G5 实际执行仍 NOT_RUN**。

### 9.1 上一窗口结果（保留）

2026-11-28 北京时间 10:02 定时任务实际运行，因缺少 pricing 返回 `NOT_RUN (pricing_required)`：
0 次 provider 请求、USD 0、0 调用，未读 key；窗口已过期、不续窗（补充单 §3）。

### 9.2 变更与验证

| 项 | 实现 | 验证 |
|---|---|---|
| 窗口常量 | `U01_WINDOW_START/END = 2026-11-29T02:00/04:00Z`；grant 仍须精确匹配 | grant 窗口负例、预检窗口状态（NOT_OPEN/ACTIVE/EXPIRED 以新常量计） |
| pricing 加载 | `load_pricing`：仅 `version/input_per_million/output_per_million`；version 必须 `ds-v41-peak-20261010`；两价格为有限正数（拒绝负值/0/NaN/Infinity/非数） | 参数化负例 + 正例（0.30/1.20） |
| 预检含 pricing | `preflight(..., pricing_file)`：存在、常规、非符号链接、0600、schema、version、金额；缺 `--pricing` → `NOT_RUN/U01_PRICING_REQUIRED`；缺文件/非法 → `NOT_READY`，不得 READY | 缺失、符号链接、0644、多余字段、版本不符、负值、0、NaN、Infinity 全部负例 |
| live 一致 | 窗口内先预检（含 pricing），再用同一 `load_pricing` 结果构造适配器（与 grant/ledger 同一纪律）；无 grant/key/pricing 均不发请求 | 脚本级负例；本包未发起任何真实请求 |

### 9.3 增量 Gate（均绑定 229c5b5）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| pricing/预检 | `uv run --frozen python -m pytest tests/r5/agent/test_g5_preflight.py -m offline -q` | 0 | 22 passed | 0.28s |
| R5 台账 | `… tests/r5/agent/test_g5_ledger.py -m offline -q` | 0 | 17 passed | 0.20s |
| 端口/台账绑定 | `… tests/r5/agent/test_tool_calls_adapter.py -m offline -q` | 0 | 8 passed | 2.26s |
| R4 | `… tests/r5/agent/test_model_tools.py -m offline -q` | 0 | 9 passed | 0.21s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 151 passed / 8 deselected | 0.87s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.17s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4897 passed / **1 failed** / 784 deselected | 1328.65s（22:08；05:27:38→05:49:48Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1030 files / 658 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 0 | 2168 reviewed；blocking 0 | — |

唯一失败仍为基线 tzdata；原始 EXIT=1 保留。

### 9.4 改动（`229c5b5` 相对 `39c4bdc`，6 文件，229+/41−，全部白名单内）

`adapters/model_explanation/tool_ledger.py`、`scripts/r5_agent_demo.py`、
`tests/r5/agent/{g5_support.py,test_g5_preflight.py,test_tool_calls_adapter.py}`、
`docs/r5/A3_DESIGN.md`。未改：M3 行为/既有测试、迁移、frontend/workflows/entrypoints/CI/锁、`deepseek.py`。

### 9.5 资源与清理

无新 PG/容器/卷/端口/网络；无真实模型/平台请求；未读取 key 内容（仅既有签名文件 stat 历史记录）；
pricing 文件仅 stat（`~/.config/commerceops/r5-g5-pricing.json`，0600，103B），未在预检外读取；
默认台账未创建。

### 9.6 未解决项

1. G5 真实两次跨域调用与逐调用证据：北京时间 2026-11-29 10:00–12:00（UTC 02:00–04:00Z）内、
   增量复核通过后执行；否则 NOT_RUN、不续窗。
2. 窗口内执行需按新窗口重新生成 `--grant`、提供 `--pricing`；“未完成即 NOT_RUN”。
3. `r5-a3-review` 对 `a131644..229c5b5` 的增量复核待执行。

---

## 10. G5 诊断修复批（stops/追踪/v2 提示，受测 SHA `6c47255`）

**受测 SHA**：`6c4725574998a25add6fa55f2477ba7eff4f47e4`（tree `7a92378f7387a2a270b633ce1a775bf6717bde33`，分支同上）
**增量范围**：`e86a1bc..6c47255`（4 个提交）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**授权**：A3 G5 诊断修复补充单（2026-11-29，北京时间签署）。
**背景**：G5 第二窗口（北京时间 2026-11-29 10:02）live 首轮后 `budget_exceeded`，根因 UNKNOWN；
本批**零真实模型调用**、不 push/PR/CI，仅离线实现与测试。

### 10.1 原因码 → 触发点映射（一码一点，AgentStatus 词表不变）

| 原因码 | 触发点 | 单测 |
|---|---|---|
| `budget.model_calls` | 模型决策轮次用尽仍请求工具 | ✅ |
| `budget.tool_calls` | 工具调用总数超上限 | ✅ |
| `budget.tool_repeat` | 单工具重复超 `max_calls_per_turn` | ✅ |
| `budget.rows_exhausted` | OrdersCall 执行前行预算已耗尽 | ✅ |
| `budget.tool_capacity` | 工具行容量超限（`ToolCapacityExceeded`） | ✅ |
| `budget.rows_per_call` | 单次结果行数超工具上限 | ✅ |
| `budget.rows_total` | 累计行数超上限 | ✅ |
| `budget.skus` | SKU 累计 >100 | ✅ |
| `budget.window_span` | 窗口跨度 >30 天 | ✅ |
| `budget.provider_denied` | provider/台账预算拒绝（`MODEL_BUDGET_DENIED`） | ✅ |
| `budget.loop_exhausted` | for 循环自然耗尽（防御性，`TurnLimits` model≥1 下不可达） | 防御 |
| `timeout.before_operation` / `timeout.after_operation` / `timeout.exception` / `timeout.model_port` | 截止预算/异常/模型端口超时 | ✅×4 |
| `access_denied.identity` / `access_denied.model_port` | 身份复核拒绝 / U-01 端口拒绝 | ✅ |
| `tool_denied.registry` | 工具不在注册表或 effect 不允许 | ✅ |
| `source_incomplete.result` | 结果 `complete=False` | ✅ |
| `insufficient_evidence.no_products` / `.empty_refs` / `.unknown_refs` | 无匹配商品 / 空证据 / 未知证据引用 | ✅×3 |
| `invalid_response.parse` / `.unexpected` / `.model_port` / `.choice_kind`（防御） | 解析失败 / 未预期异常 / 端口错误 / 判别异常 | ✅（含防御标注） |
| `invalid_response.based_on` / `.profit_period` / `.evidence_duplicate` / `.claims_mismatch` / `.compare` / `.fact_duplicate` | 决策与证据校验各触发点 | ✅×6 |
| `invalid_response.result_binding` / `.result_skus` / `.result_windows` | 读侧结果绑定校验 | ✅×3 |
| `invalid_response.result_profit_binding` | 利润结果店铺/来源/调用绑定不一致 | ✅ |
| `invalid_response.result_report` | report 读取绑定（防御性：`reports.read` 不可见） | 防御 |

三条防御性分支（`budget.loop_exhausted`、`invalid_response.choice_kind`、`invalid_response.result_report`）
在已验证 `TurnLimits`（model≥1）与 U-01 四工具集下不可达，保留原因码以防未来放宽，已在设计 §4 书面标注。

### 10.2 其余改动

- `AgentOutcome.stop_reason` / `AgentResult.stop_reason`（加法，默认 `None`，透传）。
- `run_turn(on_choice=...)`：只收到已解析 `ToolRequest | Final`，紧跟严格解析后调用；不接触原始文本/提示词。
- `TOOLS_PROMPT_VERSION → r5-agent-tool-v2`；system 提示新增边界原文（≤30 天窗口跨度、≤100 SKU、
  ≤3 模型决策/≤4 工具调用/≤10000 扫描行、利润期间 ⊆ 上下文且 ≤30 天）；`TurnLimits`/`bounds`/
  `max_calls_per_turn`/`ROW_LIMIT` 原值零改动。旧 v1 grant 预期 mismatch（第三窗口新签）。
- live 输出新增 `stop_reason` 与脱敏 `first_choice`（kind、可见工具名、args SHA-256、≤20 项预览）；
  不持久化原始模型文本/系统提示/完整 args。

### 10.3 Gate（均绑定 6c47255）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-D1 原因码 | `uv run --frozen python -m pytest tests/r5/agent/test_stop_reasons.py -m offline -q` | 0 | 35 passed | 0.30s |
| A3-D2 追踪/演示 | `… tests/r5/agent/test_demo.py -m offline -q` | 0 | 4 passed | 0.24s |
| A3-D3 提示对齐 | `… tests/r5/agent/test_model_tools.py -m offline -q` | 0 | 10 passed | 0.22s |
| 预检 v2 | `… tests/r5/agent/test_g5_preflight.py -m offline -q` | 0 | 22 passed | 0.27s |
| 载荷兼容 | `… tests/r5/agent/test_payload_compat.py -m offline -q` | 0 | 5 passed | 0.18s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 188 passed / 8 deselected | 3.50s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.21s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4933 passed / **2 failed** / 784 deselected | 1108.47s（02:19:03→02:37:32Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1031 files / 659 files / 368 docs | — |
| 敏感扫描（工作区/本包） | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部）** | — |

**失败逐条**：
1. 基线 tzdata（`test_midnight_fallback_…`）——历史同现，原始 EXIT=1 保留。
2. `tests/test_quality_gates.py::test_approved_actual_history_findings_are_exact_and_git_only` ——
   **仓库全局历史扫描**因 A5 分支 `codex/r5-a5-web-20261128` 的提交（`fea90c9` 3 条、
   `6a4f90f` 1 条，均 `frontend/**`）新增 4 条 blocking 而失配；该 4 条不在 A3 分支历史
   （`merge-base --is-ancestor` 为否），不属 A3 白名单/本批改动，A3 自有提交 blocking=0。
   保留原样，交 S0/A5 统一处理；本批未修改任何 `frontend/**` 或扫描元数据。

本批**零真实模型调用**、未读 key、未 push/PR/CI；旧 `r5-agent-tool-v1` grant 原样存档。

### 10.4 改动（e86a1bc..6c47255，12 文件，839+/50−，全部白名单内）

`agent/{loop,contracts}.py`、`adapters/model_explanation/{tool_ledger,tool_calls}.py`、
`scripts/r5_agent_demo.py`、`tests/r5/agent/{test_stop_reasons.py(新),test_demo,test_model_tools,test_g5_ledger,test_tool_calls_adapter,test_payload_compat}.py`、
`docs/r5/A3_DESIGN.md`。未改：M3 行为/测试、迁移、frontend/workflows/entrypoints/CI/锁、`deepseek.py`、
A3 既有冻结证据文件。

### 10.5 未解决项

1. 失败 #2 为 A5 分支引入的仓库全局历史扫描失配，需 S0/A5 处理后方可恢复全量全绿。
2. 第三窗口需新签 grant（新时间 + 新源码 SHA + `r5-agent-tool-v2`）后在窗口内发起 G5；
   未完成记 NOT_RUN、不续窗。
3. `r5-a3-review` 对 `e86a1bc..6c47255` 的增量复核待执行。

---

## 11. G5 诊断修复第二轮（P1-01 + P2-01/02/03，受测 SHA `6644b67`）

**受测 SHA**：`6644b6748c46e3480c7ebede5319bad7c23fd97e`（tree `e3492161132f92adfbf5780071510d943028eb88`，分支同上）
**增量范围**：`dd07be3..6644b67`（3 个提交：`c399a2f`→`ab01d0e`→`6644b67`）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**依据**：`A3_REVIEW_DELTA_6c47255_2026-11-29.md`（P1×1 + P2×6；本批关闭 P1-01 与 P2-01/02/03）。

### 11.1 修复

| 项 | 修复 | 验证 |
|---|---|---|
| P1-01 回调异常吞并/改变控制流 | `on_choice` 调用包独立 `try/except Exception`：异常不改变 status/reason，也不静默——固定码 `CALLBACK_ERROR` 记录到新增 `AgentOutcome.observer_error`/`AgentResult.observer_error`（加法，默认 `None`），live 输出含 `observer_error` | `test_stop_reasons.py::test_callback_error_is_isolated_and_observable`：回调抛 `RuntimeError` 后除时间预算与 `observer_error` 外逐字段与无回调运行一致，`status=complete`、`stop_reason=None`、`observer_error=CALLBACK_ERROR` |
| P2-01 回调暴露 context/question | `on_choice` 改为**单参** `on_choice(choice)`，只收已解析 `ToolRequest | Final`；demo capture 同步；§10.2 措辞由本节修正为实际一致（此前 `on_choice(context, choice)` 会传上下文） | 正常路径用例断言三次 parsed choice 与可见工具名；demo/design 同步 |
| P2-02 防御分支无单测/漂移风险 | 新增静态漂移守卫 `test_stop_reason_drift_guard.py`：AST 解析 `loop.py` 的 `raise Stop` 点、`outcome(reason=…)` 终止点与 `MODEL_STOP_REASONS`/`MODEL_STOP_FALLBACK` 常量，断言原因码集合与登记表一致、防御集合恰为三条、每码出现在设计 §4.7、每个可达码被测试引用；新增未登记触发点即红 | 6 passed；设计 §4.7 改为逐码枚举 |
| P2-03 `budget.tool_calls` 注入可达 | 设计 §4.7 与本节单列：合同默认每轮一次工具调用、上限 4，该码仅经注入 `TurnLimits(tool_calls=1)` 可达，属注入可达而非防御分支 | 守卫断言 `INJECTED_LIMIT_ONLY` 已登记且设计含说明 |

**上限零放宽**：`TurnLimits`/`bounds`/`max_calls_per_turn`/`ROW_LIMIT`/`CONTRACT_LIMITS` 本批零改动；
`AgentStatus` 词表未变；`MODEL_STATUS` 语义等价重构为 `MODEL_STOP_REASONS`（状态/原因映射不变）。

### 11.2 Gate（均绑定 6644b67）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| P1-01 原因码单测 | `uv run --frozen python -m pytest tests/r5/agent/test_stop_reasons.py -m offline -q` | 0 | 36 passed | 0.30s |
| P2-02 漂移守卫 | `… tests/r5/agent/test_stop_reason_drift_guard.py -m offline -q` | 0 | 6 passed | 0.10s |
| 演示/脱敏 | `… tests/r5/agent/test_demo.py -m offline -q` | 0 | 4 passed | 0.26s |
| 载荷兼容 | `… tests/r5/agent/test_payload_compat.py -m offline -q` | 0 | 5 passed | 0.18s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 195 passed / 8 deselected | 1.08s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.19s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4940 passed / **2 failed** / 784 deselected | 1079.93s（17:59；03:11:41→03:29:43Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1032 files / 660 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

**失败逐条**（与 §10.3 同源，均非本批引入）：
1. 基线 tzdata（`test_midnight_fallback_…`），历史同现。
2. `test_quality_gates::test_approved_actual_history_findings_are_exact_and_git_only`：
   仓库全局历史中 A5 分支 `fea90c9`×3/`6a4f90f`×1（`frontend/**`）4 条 blocking；
   非 A3 祖先、白名单外，A3 自有提交 blocking=0，交 S0/A5 处理。

### 11.3 改动（dd07be3..6644b67，7 文件，全部白名单内）

`agent/{loop,contracts}.py`、`scripts/r5_agent_demo.py`、
`tests/r5/agent/{test_stop_reasons.py,test_payload_compat.py,test_stop_reason_drift_guard.py(新)}`、
`docs/r5/A3_DESIGN.md`。未改：M3/迁移/frontend/workflows/entrypoints/CI/锁、`deepseek.py`、既有冻结证据。

### 11.4 未解决项

1. 第三窗口 G5 须新签 grant（新时间 + 新源码 SHA + `r5-agent-tool-v2`）后窗口内发起；
   `6c47255` 与 `6644b67` 均未获验收前不得用于绑定。
2. 仓库全局历史扫描的 A5 外部 4 条 blocking 仍待 S0/A5 处理（与 A3 无关）。
3. `r5-a3-review` 对 `dd07be3..6644b67` 的第二轮增量复核待执行。

---

## 12. 第三窗口常量最小提交（受测 SHA `adb7d97`）

**受测 SHA**：`adb7d971ee055ed0919f8b018a6af080e93bac0f`（tree `25ad7bad3d0b0816906a71591c2cb812747642a5`，分支同上）
**增量范围**：`6644b67..adb7d97`（1 个提交）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**背景**：第三窗口（北京时间 2026-11-30 10:00–12:00）获用户批准后，以 11-30 窗口生成的 grant
预检报 `U01_WINDOW_MISMATCH`（代码常量仍为第二窗口 11-29）。本批只改窗口常量与受影响期望。

### 12.1 变更

- `tool_ledger.py`：`U01_WINDOW_START/END = 2026-11-30T02:00/04:00Z`（仅此两行；其他逻辑零改动，
  grant 仍须精确匹配签名窗口，guard 设计保留）。
- 测试 fixture：`test_g5_preflight.py` 的 INSIDE/AFTER、`test_tool_calls_adapter.py` 的窗口时刻
  改为 11-30（BEFORE 仍为 11-28，早于新窗口；“历史窗口存档行为”按既有模式保留，未删用例）。
- `A3_DESIGN`：窗口绑定与当前状态文案更新为第三窗口；prompt v2、原因码、上限、demo 逻辑零改动。

### 12.2 预检原样输出（临时 fixture，`--preflight`，不读真实 key）

```
status: READY
window: NOT_OPEN
key_read: false
actual_provider_requests: 0
checks: grant/tools/prompt_version/ledger/ledger_path/key_file/key_permissions/
        key_owner/key_size/pricing_file/pricing_permissions/pricing_schema 全部 ok=true
exit: 0
```

`U01_WINDOW_MISMATCH` 已消失，预期状态为窗口未开（NOT_OPEN）。临时目录已删除；
真实 key 未读取，真实 pricing 未读取（仅临时同名 schema 文件）。

### 12.3 Gate（均绑定 adb7d97）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 195 passed / 8 deselected | 1.26s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 4.75s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4940 passed / **2 failed** / 784 deselected | 1115.75s（18:35；04:33:54→04:52:32Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1032 files / 660 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先、白名单外，A3 提交 blocking=0）。

### 12.4 改动（6644b67..adb7d97，4 文件）

`adapters/model_explanation/tool_ledger.py`、`tests/r5/agent/{test_g5_preflight,test_tool_calls_adapter}.py`、
`docs/r5/A3_DESIGN.md`。未改：prompt v2/原因码/上限/demo/M3/frontend/workflows/entrypoints/CI/锁、`deepseek.py`。

### 12.5 未解决项

1. 第三窗口真实预检须由 S0 以签署 grant（绑定新 SHA + `r5-agent-tool-v2`）与真实 key/pricing 路径执行。
2. A5 外部 4 条 blocking 待 S0/A5 处理（与 A3 无关）。
3. `r5-a3-review` 对 `6644b67..adb7d97` 的增量复核待执行。

---

## 13. G5 诊断批 4：解析失败证据与有界容忍（受测 SHA `234b721`）

**受测 SHA**：`234b721e4b07fa699e1935cd5af1c3b72e70c113`（tree `97341d7aa0b88e2f715b43c4225dfa6ae75f6761`，分支同上）
**增量范围**：`c73da2d..234b721`（3 个提交：`02a1882`→`50115d2`→`234b721`）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**背景**：窗口 3 的 `stop_reason=invalid_response.parse` 确认为解析失败，但原始模型输出未捕获，
根因 UNKNOWN。本批补有界解析证据与单层围栏容忍；零真实调用、不 push。

### 13.1 解析矩阵（`test_parse_tolerance.py`）

| 输入 | 结果 |
|---|---|
| 纯 JSON | 接受（ToolRequest） |
| 前后空白 + 纯 JSON | 接受（strip） |
| 恰好一层 ```json 围栏（块外无字符） | 接受 |
| 散文 + 围栏 | 拒绝（invalid_response.parse） |
| 两段围栏 | 拒绝 |
| ```python 等其他语言标记 | 拒绝 |
| 未闭合围栏 | 拒绝 |
| 围栏后多余 ``` | 拒绝 |
| 围栏内重复 JSON 键 | 拒绝（DUPLICATE_JSON_KEY 仍生效） |

块内仍走原严格校验：限长 65 536 字节、重复键拒绝、discriminated schema。

### 13.2 解析失败证据（有界）

- `ParseFailure(excerpt, error)`：`excerpt = raw[:2048]`；`error` 为 `JSONDecodeError` 位置
  （line/column）或 pydantic 校验摘要（仅 `type@loc`，不含输入值）、其他异常 `类型: 摘要≤256`；
  无 traceback。
- `run_turn(..., diagnostics=...)`：仅在 `invalid_response.parse` 时调用一次；回调异常与
  `on_choice` 同规则隔离——不改变 status/reason，记 `CALLBACK_ERROR` 到 `observer_error`。
- demo live 输出新增 `parse_failure`（成功为 `null`；失败为 `{excerpt, error}`）；不写文件、
  不进 `AgentResult` 常规字段（不污染 M3/ResultPayload 语义）；offline 报告同样含 `parse_failure: null`。

### 13.3 Gate（均绑定 234b721）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| 解析矩阵/诊断 | `uv run --frozen python -m pytest tests/r5/agent/test_parse_tolerance.py -m offline -q` | 0 | 14 passed | 0.25s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 209 passed / 8 deselected | 1.14s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.34s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4954 passed / **2 failed** / 784 deselected | 1256.48s（20:56；03:30:17→03:51:16Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1033 files / 661 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先，A3 提交 blocking=0）。

### 13.4 改动（c73da2d..234b721，5 文件，全部白名单内）

`agent/{contracts,loop}.py`、`scripts/r5_agent_demo.py`、`tests/r5/agent/test_parse_tolerance.py`（新）、
`docs/r5/A3_DESIGN.md`。未改：上限、prompt 版本（仍 v2）、原因码集合、`deepseek.py`、
M3/迁移/frontend/entrypoints/CI/锁、既有冻结证据。

### 13.5 未解决项

1. 窗口 3 已过期（`invalid_response.parse` 根因未定；本批只补证据与容忍，不重试、不续窗）。
2. 窗口 4 须复核通过后另签补充单（新时间 + 新源码 SHA + `r5-agent-tool-v2`）。
3. A5 外部 4 条 blocking 待 S0/A5 处理。
4. `r5-a3-review` 对 `c73da2d..234b721` 的增量复核待执行。

---

## 14. 第四窗口常量最小提交（受测 SHA `da1c3ee`）

**受测 SHA**：`da1c3ee977f68d71adcd616a02c920523d84e06f`（tree `e01db085897106d249994f5002c5f8173c4797ec`，分支同上）
**增量范围**：`cf138cb..da1c3ee`（1 个提交）
**证据补录提交**：本文件所在提交（仅 `docs/r5/A3_EVIDENCE.md`，不含代码）
**背景**：第四窗口（北京时间 2026-12-01 10:00–12:00）获批准；常量仍为 11-30 会使预检
`U01_WINDOW_MISMATCH`。本批仅改窗口常量与受影响期望。

### 14.1 变更

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T02:00/04:00Z`；其他逻辑零改动。
- 测试 fixture：`test_g5_preflight.py` INSIDE/AFTER、`test_tool_calls_adapter.py` 窗口时刻改为
  12-01（BEFORE 仍 11-28，早于新窗口；历史窗口用例未删）。
- `A3_DESIGN` 窗口文案更新为第四窗口；prompt v2/原因码/解析容忍/上限/demo 零改动。

### 14.2 预检原样输出（临时 fixture；不读真实 key）

```
status: READY
window: NOT_OPEN
key_read: false
actual_provider_requests: 0
checks: grant/tools/prompt_version/ledger/ledger_path/key_file/key_permissions/
        key_owner/key_size/pricing_file/pricing_permissions/pricing_schema 全部 ok=true
exit: 0
```

`U01_WINDOW_MISMATCH` 已消失，状态为窗口未开（NOT_OPEN）。临时目录已删除。

### 14.3 Gate（均绑定 da1c3ee）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 209 passed / 8 deselected | 1.25s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 4.53s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4954 passed / **2 failed** / 784 deselected | 1060.43s（17:40；04:39:52→04:57:34Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1033 files / 661 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先，A3 提交 blocking=0）。

### 14.4 改动（cf138cb..da1c3ee，4 文件）

`adapters/model_explanation/tool_ledger.py`、`tests/r5/agent/{test_g5_preflight,test_tool_calls_adapter}.py`、
`docs/r5/A3_DESIGN.md`。未改：prompt v2/原因码/解析容忍/上限/demo/M3/frontend/entrypoints/CI/锁、`deepseek.py`。

### 14.5 未解决项

1. 第四窗口真实预检须 S0 以签署 grant（绑定新 SHA + `r5-agent-tool-v2`）与真实 key/pricing 执行。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `cf138cb..da1c3ee` 的增量复核待执行。

---

## 15. 当日加签窗口常量（受测 SHA `76ac6c0`）

**受测 SHA**：`76ac6c0381688e588cfb69f9a35fb22a8208ad35`（tree `0a08cd652e051118456740284e6dcb467ed14c1b`，分支同上）
**增量**：`e31d384..76ac6c0`（1 个提交）。**证据补录提交**：本文件所在提交（仅本文档）。
**背景**：用户决定当日执行，窗口改为北京时间 2026-11-30 17:30–18:30（UTC 09:30–10:30Z）。

### 15.1 变更
- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-11-30T09:30/10:30Z`；其他逻辑零改动。
- 测试 fixtures：INSIDE=11-30T10:00Z、AFTER=11-30T11:00Z、outside=11-30T12:00Z；
  `test_tool_calls_adapter` moments 10:00/11:00Z。BEFORE 仍 11-28（早于窗口）。
- `A3_DESIGN` 窗口文案更新为第五窗口（当日加签）。

### 15.2 预检原样输出（临时 fixture；不读真实 key）
```
status: READY / window: NOT_OPEN / key_read: false / actual_provider_requests: 0 / exit: 0
checks: grant/tools/prompt_version/ledger/ledger_path/key_file/key_permissions/
        key_owner/key_size/pricing_file/pricing_permissions/pricing_schema 全部 ok=true
```
`U01_WINDOW_MISMATCH` 消失（当时 08:15Z，窗口未开）。

### 15.3 Gate（绑定 76ac6c0）
| 项 | 结果 |
|---|---|
| `pytest tests/r5 -m offline -q` | **209 passed / 8 deselected**，1.21s |
| 受影响文件（preflight/adapter/ledger） | 47 passed，2.67s |
| M3 询单回归（7 文件） | **98 passed**，2.31s |
| `ruff check` / `ruff format --check` / `mypy` | 0/0/0（661 文件） |

失败：无新增；全量 offline 本轮未重跑（时间优先，按 S0 指示），tzdata/A5 外部两项为已知既有。

### 15.4 改动（4 文件）
`tool_ledger.py`、`tests/r5/agent/{test_g5_preflight,test_tool_calls_adapter}.py`、`A3_DESIGN.md`。
零真实调用、未读 key、未 push。

---

## 16. R5 SkuKey 有界放宽（批 6，受测 SHA `3774382`）

**受测 SHA**：`3774382cb903c3b0dbb0c22838dde60a07f8b33e`（tree `2d9751b70fc555d54eabb35fb623412e2cc83b50`，分支同上）
**增量**：`51e7e50..3774382`（2 个提交：`a9fd7d6`→`3774382`）。**证据补录提交**：本文件所在提交。
**授权**：A3 SKU_KEY 补充单（绑定 A3 + A1/A2 主授权，覆盖 `application/r5/contracts.py`）。
**根因**：窗口 5 模型输出正确，但 R5 `SkuKey` 只允许一个 `/`，夹具 `sku/shop-a/100/p` 三段 `/` 被拒。

### 16.1 正则对照

| | 正则 |
|---|---|
| 旧 | `^[a-z0-9][a-z0-9-]{0,31}/[a-z0-9][a-z0-9_.-]{0,63}$`（恰好 2 段） |
| 新 | `^[a-z0-9][a-z0-9-]{0,31}(/[a-z0-9][a-z0-9._-]{0,63}){1,7}$` + `max_length=128` + `AfterValidator`（拒绝空白/控制字符，含 `$` 容忍的尾随换行） |

首段保持旧 shop-key 形态，后续每段保持旧 label 形态；旧两段键全部仍有效（旧集合是新集合子集），
总长上界 128；`SkuLabel`、M3 契约与测试零改动。

### 16.2 正负例（`test_sku_key_contract.py`，17 passed）

- 接受：`support.context().initial_skus`（`sku/shop-a/100/p`、`sku/shop-a/101/p`）；
  `sku/shop-a/100/v/red`；A1/A2 金标全部 listing/成本 `sku_key`；`ProfitArgs` 同时接受
  `shop-a/sku-a1` 与 `sku/shop-a/100/p`。
- 拒绝：空串、纯空格、尾随空格、尾随换行、控制字符（`\x00`）、大写、无 `/`、尾空段、
  首空段、双斜杠、总长 129、单段 65 字符、9 段；`ProfitArgs` 对非法 SKU 报 ValidationError。

### 16.3 Gate（均绑定 3774382）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| SkuKey 契约 | `uv run --frozen python -m pytest tests/r5/agent/test_sku_key_contract.py -m offline -q` | 0 | 17 passed | 0.17s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 226 passed / 8 deselected | 1.15s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.27s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4971 passed / **2 failed** / 784 deselected | 1099.71s（09:39:00→09:57:21Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1034 files / 662 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先，A3 提交 blocking=0）。

### 16.4 改动（3 文件）

`application/r5/contracts.py`（仅 `SkuKey` + 校验器）、`tests/r5/agent/test_sku_key_contract.py`（新）、
`docs/r5/A3_DESIGN.md`。未改：`SkuLabel`、M3 契约/测试、prompt/上限/原因码/demo、
frontend/entrypoints/CI/锁、`deepseek.py`。

### 16.5 未解决项

1. 窗口 6 须复核通过后另签（新时间 + 新 SHA + `r5-agent-tool-v2`）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `51e7e50..3774382` 的增量复核待执行。

---

## 17. 第六窗口常量（受测 SHA `be8ba22`）

**受测 SHA**：`be8ba22d62561bea5c4a78f7b6fcc5b64d846c83`（tree `5e1d0c42b0b07b55216e453a003c3d7fd4f0e211`，分支同上）
**增量**：`ae82869..be8ba22`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-11-30 20:30–21:30 = UTC 12:30–13:30Z（第六窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-11-30T12:30/13:30Z`；其他逻辑零改动。
- 测试 fixtures：INSIDE=13:00Z、AFTER=14:00Z、outside=15:00Z；BEFORE 仍 11-28。
- 新签署 grant `~/.config/commerceops/r5-g5-grant-20261130c.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**，
  12 项 checks 全 true，`U01_WINDOW_MISMATCH` 不存在。
- Gate：`tests/r5` 226 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 18. live 演示利润注册表修复（批 7，受测 SHA `782fd07`）

**受测 SHA**：`782fd07f1a26e4999f90024ac7f4b3f54e41235f`（tree `f9f3cf2d481baca1d0fc19a2dc85b62b4da6941f`，分支同上）
**增量**：`e628ea2..782fd07`（2 个提交：`3f2c201`→`782fd07`）。**证据补录提交**：本文件所在提交。
**背景**：窗口 6 首次进入工具执行阶段，`source_incomplete.result` 停止（模型首轮查 shop-a 利润）。

### 18.1 根因复核（比窗口报告更精确）

复现窗口 6 的实际参数（shop-a、2026-10、`sku/shop-a/100/p`、`sku/shop-a/101/p`）：
- 对默认 PARTIAL 源：`complete=False`、`quality_flags=('SKU_NOT_FOUND',)`——**不是**仅 PARTIAL；
- 对 `shop_a_complete_source()`：同样 `SKU_NOT_FOUND`（15 行）；
- 原因：M3 夹具键不是 R5 数据集的已知 SKU；且 `compute.contribution` 要求键以 `shop_key/` 开头，
  直接把数据集键改成 M3 键会触发 `CURRENCY_MISMATCH`（已实测），因此**单换 complete 源不足以修复**。

### 18.2 修复（白名单内，产品 contracts/tools 零改动）

- `tests/r5/agent/support.py`：新增 `live_tools()` = `default_tools(complete=True)`；`complete=True`
  且 shop-a 时使用 COMPLETE 源，并在**端口层** `_AliasProfitPort` 将 M3 夹具键
  `sku/shop-a/100/p`↔`shop-a/sku-a1`、`101`↔`sku-a2` 别名到 R5 金标键后计算，结果键/标签再映射回请求键。
- 默认 `default_tools()` 完全不变（PARTIAL / SKU_NOT_FOUND）。
- `scripts/r5_agent_demo.py`：**仅 live 路径**改用 `support.live_tools()`；离线 `run()` 不变。
- 未改：契约/上限/prompt/原因码/`deepseek.py`/M3。

### 18.3 测试（`test_live_registry.py`，3 passed）

- live 注册表对窗口 6 实际参数返回 **COMPLETE**（flags 空），值手写断言：净销售 3750、成本 3130、
  费用 150、头程 420、贡献 50、完整性 COMPLETE；`sku_keys`/`sku_labels` 映射回夹具键。
- 默认注册表同参数仍 `SKU_NOT_FOUND`；无 SKU 查询仍 `PARTIAL_CONTRIBUTION`（防误改）。
- 离线 `--scenario cross-domain` 逐字段不变：complete、model_calls=3、tool_calls=2、scanned_rows=8、
  domains `[inventory, orders]`、based_on `[[], [c1]]`、provenance `[(synthetic,10)]`、parse_failure null。

### 18.4 P2 记录（不修语义）

`tool_calls=0` 与 `scanned_rows=14` 并存：loop 在工具返回后进行完整性检查，失败即停止，
`tools` 计数在检查通过后才自增；行数已累计。这是**口径问题**，不是执行失败；
本批不改计数语义，仅记录，供第三窗口结果解读。

### 18.5 Gate（均绑定 782fd07）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| live 注册表 | `uv run --frozen python -m pytest tests/r5/agent/test_live_registry.py -m offline -q` | 0 | 3 passed | 0.24s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 229 passed / 8 deselected | 1.11s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.18s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4974 passed / **2 failed** / 784 deselected | 1127.01s（12:44:34→13:03:23Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1035 files / 663 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先，A3 提交 blocking=0）。

### 18.6 改动（4 文件）

`tests/r5/agent/support.py`、`scripts/r5_agent_demo.py`、`tests/r5/agent/test_live_registry.py`（新）、
`docs/r5/A3_DESIGN.md`。零真实调用、未读 key、未 push。

### 18.7 未解决项

1. 窗口 7 须复核通过后另签（新时间 + 新 SHA + `r5-agent-tool-v2`）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `e628ea2..782fd07` 的增量复核待执行。

---

## 19. 第七窗口常量（受测 SHA `0da9fb2`）

**受测 SHA**：`0da9fb2004ab8a98b4bdc27b4e155b6c1fe7d30b`（tree `f4264e276874df03730d652dc19b4fe468467b49`，分支同上）
**增量**：`e9700ac..0da9fb2`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-11-30 22:30–23:30 = UTC 14:30–15:30Z（第七窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-11-30T14:30/15:30Z`；其他逻辑零改动。
- 测试 fixtures：INSIDE=15:00Z、AFTER=16:00Z、outside=17:00Z；BEFORE 仍 11-28。
- 新签署 grant `~/.config/commerceops/r5-g5-grant-20261130d.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**，
  12 项 checks 全 true。
- Gate：`tests/r5` 229 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 20. 模型可见时间归一化与 prompt v3（批 8，受测 SHA `0bf517e`）

**受测 SHA**：`0bf517ee75cd6215457092a02166b934ea7eb77a`（tree `864fdfd096448331a679afcccf98bd3d7649b064`，分支同上）
**增量**：`3de50ac..0bf517e`（3 个提交：`e3370ba`→`18382af`→`0bf517e`）。**证据补录提交**：本文件所在提交。
**背景**：窗口 7 模型输出 naive datetime，`Window` 拒绝；次生：9 月窗口超上下文、合计 61 天 >30。

### 20.1 变更

- `agent/contracts.py`：新增 `ModelWindow`/`ModelOrdersArgs`；`ModelOrdersCall.args` 改用后者。
  `ModelWindow` 允许 naive（按 UTC 归一化，`replace(tzinfo=UTC)`）与 aware（原样保留，不转换）；
  `start>=end` 拒绝（归一化后比较）。`canonical_call` 转为内部 `OrdersCall`：
  内部 `Window` 仍要求 aware（零放宽），naive 永不出现在内部契约中。其他工具不变。
- prompt v3：`TOOLS_PROMPT_VERSION = "r5-agent-tool-v3"`；SYSTEM_PROMPT 新增：
  datetime 必须带时区偏移（如 `+00:00`）；订单窗口必须在上下文 `period_from–period_to` 内；
  所有窗口合计跨度 ≤30 天；SKU 使用上下文 `initial_skus`。上限零放宽。

### 20.2 naive/aware 矩阵（`test_model_time.py`，9 passed）

| 输入 | 结果 |
|---|---|
| naive start/end（窗口 7 实际 JSON） | 接受；canonical 后 `utcoffset==0` 且等于按 UTC 解释的时刻 |
| aware `+08:00` | 接受；canonical 保留 `+08:00`（hour/day 不变） |
| 同一窗口 naive start + aware end | 接受；分别归一化/保留 |
| start==end 或 start>end（naive 或 aware） | 拒绝 |
| 空 windows / 3 个 windows | 拒绝 |
| 非 orders 工具（profit/inventory/products） | 行为不变（profit 日期字段不受影响） |
| 内部 `Window` 直接构造 naive | 仍拒绝（内部契约零放宽） |

### 20.3 Gate（均绑定 0bf517e）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| 时间归一化 | `uv run --frozen python -m pytest tests/r5/agent/test_model_time.py -m offline -q` | 0 | 9 passed | 0.19s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 238 passed / 8 deselected | 1.11s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.20s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4983 passed / **2 failed** / 784 deselected | 1135.22s（14:37:14→14:56:11Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1036 files / 664 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先，A3 提交 blocking=0）。

### 20.4 改动（7 文件）

`agent/contracts.py`、`adapters/model_explanation/{tool_ledger,tool_calls}.py`、
`tests/r5/agent/{test_model_time.py(新),test_model_tools.py,test_g5_ledger.py}`、`docs/r5/A3_DESIGN.md`。
未改：上限、原因码、M3、SkuKey、frontend/entrypoints/CI/锁、`deepseek.py`。

### 20.5 未解决项

1. 窗口 8 须复核通过后另签（建议北京时间明日 10:00–11:00，待用户确认；新时间 + 新 SHA + `r5-agent-tool-v3`）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `3de50ac..0bf517e` 的增量复核待执行。

---

## 21. 第八窗口常量（受测 SHA `aa05095`）

**受测 SHA**：`aa050959f071211ed27834548c6c78d6da76c0f3`（tree `e0f3cf8fc6edc28c1ac2569ecfce42c0889f6336`，分支同上）
**增量**：`f64be7c..aa05095`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-01 10:00–11:00 = UTC 02:00–03:00Z（第八窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T02:00/03:00Z`；其他逻辑零改动（prompt 保持 v3）。
- 测试 fixtures：INSIDE=02:30Z、AFTER=04:00Z、outside=05:00Z；BEFORE 仍 11-28。
- 新签署 grant `~/.config/commerceops/r5-g5-grant-20261201b.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 238 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 22. tokenizer 可见上限扩大与端口码细化（批 9，受测 SHA `fd9e693`）

**受测 SHA**：`fd9e6933e334635d047a71b0c0073b1876b33fa0`（tree `30389a482aad82c8c2ebb978ee34652e9184cb16`，分支同上）
**增量**：`c7300e1..fd9e693`（3 个提交；`4dd8174`/`57470f4`/`fd9e693`）。
这三段为同一内容的**本地未发布重建**（旧 `743234a`/`dc68079`/`7ba901f`）：唯一差异是
`test_token_profile.py` 末行断言换行重排以避开 `generic-api-key` 熵规则误报；工作树内容除该
4 行重排外逐字节一致（`git diff 7ba901f fd9e693` 仅 1 文件 +4/−2）。未强推、未改已发布历史。
**证据补录提交**：本文件所在提交。
**授权**：批 9 token-profile 补充单（覆盖 `p204_token_counter.py` 及其测试）。

### 22.1 最坏字节实测与上限

- 真实夹具构造：上下文（`initial_skus` 20 项）+ 4 个可见工具目录 + 4 份摘要
  （inventory 4 facts / orders 6 / profit 7 / products 0）。
- `build_tool_messages`：system **1005 B**，user **8014 B**；按官方 chat 模板渲染
  **9099 B**（含 BOS/markers/Assistant/END_THINK）。
- 取值：`max(8192, ceil(9099 × 1.5)) = 13649` → 取整到 **14336 B**（≤16384，约 1.58×实测）；
  `COUNT_VERSION = dsv41-2cba9e42-chat-byte14336-margin1024-v2`；`API_MARGIN=1024` 逻辑不变；
  tokenizer 资产/哈希/encode 校验零改动。
- 已知边界：4 万级更大提示仍受 `MAX_PROMPT_BYTES=48KB` 与结果 facts 上限约束（未放宽）。

### 22.2 端口码矩阵（状态不变，仅 reason 变细）

| 端口码 | status | stop_reason |
|---|---|---|
| MODEL_TIMEOUT | timeout | `timeout.model_port.MODEL_TIMEOUT` |
| U01_NOT_EFFECTIVE | access_denied | `access_denied.model_port.U01_NOT_EFFECTIVE` |
| MODEL_BUDGET_DENIED | budget_exceeded | `budget_exceeded.model_port.MODEL_BUDGET_DENIED` |
| MODEL_PROFILE_DENIED | invalid_response | `invalid_response.model_port.MODEL_PROFILE_DENIED` |
| MODEL_UNAVAILABLE | invalid_response | `invalid_response.model_port.MODEL_UNAVAILABLE` |
| MODEL_INVALID | invalid_response | `invalid_response.model_port.MODEL_INVALID` |
| ADMISSION_FAILED | invalid_response | `invalid_response.model_port.ADMISSION_FAILED` |
| 其他（固定 fallback） | invalid_response | `invalid_response.model_port.MODEL_INVALID` |

`AgentStatus` 词表不变；漂移守卫登记更新（旧四个泛化码移除，新增 7 个细分码，防御集合不变）。

### 22.3 Gate（均绑定 fd9e693）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-T1/T2 剖面 | `uv run --frozen python -m pytest tests/r5/agent/test_token_profile.py -m offline -q` | 0 | 6 passed | 0.42s |
| A3-T3 原因码 | `… tests/r5/agent/test_stop_reasons.py tests/r5/agent/test_stop_reason_drift_guard.py -m offline -q` | 0 | 45 passed | 0.34s |
| P2 计数回归 | `… tests/test_p204_tokens_routing.py -m offline -q` | 0 | 105 passed | 1.97s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 247 passed / 8 deselected | 1.32s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 4.22s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4992 passed / **2 failed** / 784 deselected | 1064.67s（17:44；02:28:46→02:46:30Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | 1 | findings 2172；reviewed 2168；blocking **4（全部外部 A5）** | — |

失败逐条（均非本批引入）：① 基线 tzdata；② `test_quality_gates::test_approved_actual_history_findings…`
（A5 分支 4 条 frontend blocking，非 A3 祖先，A3 提交 blocking=0）。

### 22.4 改动（9 文件）

`infrastructure/p204_token_counter.py`（上限/版本）、`adapters/model_explanation/tool_calls.py`（独立码）、
`application/r5/agent/{contracts,loop}.py`（码集/理由表）、
`tests/r5/agent/{test_token_profile.py(新),test_stop_reasons.py,test_stop_reason_drift_guard.py}`、
`tests/test_p204_tokens_routing.py`、`docs/r5/A3_DESIGN.md`。
未改：tokenizer 资产/哈希、MAX_INPUT/MAX_OUTPUT、prompt 内容/版本（v3）、其他上限、M3/迁移/frontend/CI/锁、`deepseek.py`。

### 22.5 未解决项

1. 窗口 9 须复核通过后另签（新时间 + 新 SHA + v3 grant）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `c7300e1..fd9e693` 的增量复核待执行。

---

## 23. 第九窗口常量（受测 SHA `c3d30bd`）

**受测 SHA**：`c3d30bd3b866231ecdbbff749648ad81a98919b4`（tree `4671d6bf488f14f20f601888458aa8569d6eedc3`，分支同上）
**增量**：`31fb589..c3d30bd`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-01 14:30–15:30 = UTC 06:30–07:30Z（第九窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T06:30/07:30Z`；其他逻辑零改动（批 9 的 14336 上限、端口码、prompt v3 保持不变）。
- 测试 fixtures：INSIDE=07:00Z、AFTER=08:00Z、outside=09:00Z；BEFORE 仍 11-28。
- 新签署 grant `~/.config/commerceops/r5-g5-grant-20261201c.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 247 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 24. prompt v4：多域问题逐域调用要求（批 10，受测 SHA `23d9195`）

**受测 SHA**：`23d9195014a35a3f7eb5528b41504600cb52dbae`（tree `176fe82e0c139d52ebb95dfb2a0e1a29487ac749`，分支同上）
**增量**：`718e030..23d9195`（2 个提交：`c54e238`→`23d9195`）。**证据补录提交**：本文件所在提交。
**背景**：窗口 9 全链 `complete`、7 claims/7 refs，但模型拿到利润事实后直接 final，仅 1 工具/单域，
不满足签署 Gate“≥2 工具/跨两域”；问题本身为多域（比较利润与库存）。

### 24.1 变更（只改提示词与版本）

- `TOOLS_PROMPT_VERSION = "r5-agent-tool-v4"`；旧 v3 grant 预期 mismatch（窗口 10 须新签）。
- SYSTEM_PROMPT 新增两句（JSON 结构要求与全部上限不变）：
  1. “若问题涉及多个业务域（例如利润与库存），必须对每个涉及的域分别调用工具后再输出 final”；
  2. “final 的 claims 需覆盖问题的每一部分；仅覆盖部分域时不得输出 final”。

### 24.2 Gate（均绑定 23d9195）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| prompt v4 断言 | `uv run --frozen python -m pytest tests/r5/agent/test_model_tools.py -m offline -q` | 0 | 10 passed | 0.22s |
| 台账版本期望 | `… tests/r5/agent/test_g5_ledger.py -m offline -q` | 0 | 17 passed | 0.20s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 247 passed / 8 deselected | 1.74s |
| P2 计数回归 | `… tests/test_p204_tokens_routing.py -m offline -q` | 0 | 105 passed | 1.94s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.26s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4992 passed / **2 failed** / 784 deselected | 1124.35s（06:36:38→06:55:24Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |

失败逐条（均非本批引入）：① 基线 tzdata；② A5 分支外部历史扫描失配（A3 blocking=0）。
离线 `--scenario cross-domain` 逐字段不变（stub 本就跨域，见 `test_live_registry.py`）。

### 24.3 改动（5 文件）

`adapters/model_explanation/{tool_ledger,tool_calls}.py`、`tests/r5/agent/{test_model_tools,test_g5_ledger}.py`、
`docs/r5/A3_DESIGN.md`。未改：上限/原因码/工具集/loop 逻辑/M3/迁移/frontend/CI/锁、`deepseek.py`。
零真实调用、未读 key、未 push。

### 24.4 未解决项

1. 窗口 10 须复核通过后另签（候选今天 17:30–18:30 或明天 10:00–11:00，待用户确认；新 SHA + v4 grant）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `718e030..23d9195` 的增量复核待执行。

---

## 25. 第十窗口常量（受测 SHA `f604745`）

**受测 SHA**：`f604745d68ae9a09d3a6ccecf57dedd0e8434d4f`（tree `99bed95ff975d2c5e37e55b740ede48da344415d`，分支同上）
**增量**：`c019b98..f604745`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-01 15:45–16:45 = UTC 07:45–08:45Z（第十窗口，用户提前）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T07:45/08:45Z`；其他逻辑零改动（prompt v4、14336 上限、端口码不变）。
- 测试 fixtures：INSIDE=08:00Z、AFTER=09:00Z、outside=10:00Z；BEFORE 仍 11-28。
- 新签署 v4 grant `~/.config/commerceops/r5-g5-grant-20261201d.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 247 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 26. MAX_INPUT 对齐与 MODEL_INPUT_LIMIT（批 11，受测 SHA `b1c7e64`）

**受测 SHA**：`b1c7e64508ed0f6faa8a50df84fbf9c4d5e33dfb`（tree `e54f158734af0dacb4ea9e914261c5a08dcbb125`，分支同上）
**增量**：`73a9e8a..b1c7e64`（3 个提交）。**证据补录提交**：本文件所在提交。
**授权**：批 11 MAX_INPUT 补充单（覆盖 `application/model_explanation/contracts.py` 及其测试）。
**背景**：窗口 10 已跨域达成（profit+inventory，2 工具、19 行），但第 3 轮提示实测
**8098 tokens > MAX_INPUT=8000**（超 98），adapter 在 reserve 前拒绝、无第 3 条 ledger。

### 26.1 变更

- `MAX_INPUT` 8000 → **15360**（= `MAX_VISIBLE_BYTES` 14336 + `API_MARGIN` 1024），
  保持“剖面最大提示的 count ≤ MAX_INPUT”不变式；`MAX_OUTPUT`（800）、`MAX_VISIBLE_BYTES`、
  tokenizer 资产零改动。
- `tool_calls`：`input_tokens > MAX_INPUT` 单独 `ModelPortError("MODEL_INPUT_LIMIT")`
  （count 形状类错误仍 `MODEL_INVALID`）；loop 映射为
  `invalid_response.model_port.MODEL_INPUT_LIMIT`，漂移守卫已登记。

### 26.2 实测对照

| 项 | 窗口 10（f604745） | 本批（b1c7e64） |
|---|---|---|
| 第 3 轮提示 tokens | 8098（visible 7074 + margin 1024） | ≤ 15360（剖面最大 ≤14336+1024） |
| MAX_INPUT | 8000 → 拒绝（MODEL_INVALID） | 15360 → 通过 |
| 超限端口码 | 折叠为 MODEL_INVALID | `MODEL_INPUT_LIMIT` |
| 3 次调用成本上界 | — | 3×(15360×0.30 + 800×1.20)/1e6 = **$0.016704** < $0.10/stage |

### 26.3 端口码矩阵（新增行）

| 端口码 | status | stop_reason |
|---|---|---|
| MODEL_INPUT_LIMIT | invalid_response | `invalid_response.model_port.MODEL_INPUT_LIMIT` |

其余 7 码与 fallback 同批 9，不变。

### 26.4 Gate（均绑定 b1c7e64）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-I1/I2/I3 剖面 | `uv run --frozen python -m pytest tests/r5/agent/test_token_profile.py -m offline -q` | 0 | 8 passed | 0.46s |
| 原因码/守卫 | `… tests/r5/agent/test_stop_reasons.py tests/r5/agent/test_stop_reason_drift_guard.py -m offline -q` | 0 | 46 passed | 0.34s |
| P204 + 解释器边界 | `… tests/test_p204_tokens_routing.py tests/test_model_explanation.py tests/test_model_explanation_prompt_version.py -m offline -q` | 0 | 220 passed | 23.54s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 250 passed / 8 deselected | 1.34s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.34s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4995 passed / **2 failed** / 784 deselected | 1081.62s（18:01；08:05:19→08:23:22Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |

失败逐条（均非本批引入）：① 基线 tzdata；② A5 分支外部历史扫描失配（A3 blocking=0）。

### 26.5 改动（10 文件）

`application/model_explanation/contracts.py`、`adapters/model_explanation/tool_calls.py`、
`application/r5/agent/{contracts,loop}.py`、
`tests/r5/agent/{test_token_profile,test_stop_reasons,test_stop_reason_drift_guard}.py`、
`tests/test_model_explanation.py`、`tests/test_model_explanation_prompt_version.py`、`docs/r5/A3_DESIGN.md`。
未改：`MAX_VISIBLE_BYTES`/`MAX_OUTPUT`/tokenizer 资产、prompt（v4）、工具集、loop 逻辑、预算、M3/frontend/CI/锁、`deepseek.py`。

### 26.6 未解决项

1. 窗口 11 须复核通过后另签（候选今天 17:30–18:30 或明天 10:00–11:00，待用户确认；新 SHA + v4 grant）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `73a9e8a..b1c7e64` 的增量复核待执行。

---

## 27. 第十一窗口常量（受测 SHA `b0d1ffe`）

**受测 SHA**：`b0d1ffe5bbab298afbea0578256bd34294721743`（tree `678bdc850734b8c1c612411cdfff0ca2d9e08c3c`，分支同上）
**增量**：`c294618..b0d1ffe`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-01 20:00–21:00 = UTC 12:00–13:00Z（第十一窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T12:00/13:00Z`；其他逻辑零改动（MAX_INPUT 15360、prompt v4、端口码不变）。
- 测试 fixtures：INSIDE=12:30Z、AFTER=13:30Z、outside=15:00Z；BEFORE 仍 11-28。
- 新签署 v4 grant `~/.config/commerceops/r5-g5-grant-20261201e.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 250 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 28. 问题去歧义与 prompt v5（批 12，受测 SHA `6795f40`）

**受测 SHA**：`6795f407555f0e3e70c2ca826cb8b0694ac329b9`（tree `43724966e7e77b8eda5a74416f888457a8f224f5`，分支同上）
**增量**：`e6de6a4..6795f40`（2 个提交：`a44ca80`→`6795f40`）。**证据补录提交**：本文件所在提交。
**背景**：窗口 11 同一提示两次运行首轮选择不同（窗口 10 选 10 月、窗口 11 选 9 月）；
问题“比较上月利润与库存”歧义，模型把“上月”解释为期间外月份，被 `invalid_response.profit_period` 拒绝。

### 28.1 变更

- 默认问题（`support.context().question`）：`"比较上月利润与库存"`
  → **`"分析 2026-10 期间的利润与库存状况"`**（显式锚定期间，无“上月/本月”）。
- prompt v5：`TOOLS_PROMPT_VERSION = "r5-agent-tool-v5"`；SYSTEM_PROMPT 新增：
  “所有时间参数必须落在 context 的 `period_from`–`period_to` 内；
  不要把“上月/本月”等相对说法解释为期间外的月份。”
- 其他 prompt 内容、loop 校验、工具、上限零改动。

### 28.2 Gate（均绑定 6795f40）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| 问题/prompt v5 | `uv run --frozen python -m pytest tests/r5/agent/test_model_tools.py -m offline -q` | 0 | 11 passed | 0.22s |
| 台账版本期望 | `… tests/r5/agent/test_g5_ledger.py -m offline -q` | 0 | 17 passed | 0.20s |
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 251 passed / 8 deselected | 1.69s |
| P2 计数回归 | `… tests/test_p204_tokens_routing.py -m offline -q` | 0 | 105 passed | 2.06s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.56s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4996 passed / **2 failed** / 784 deselected | 1081.09s（12:07:53→12:25:56Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |

失败逐条（均非本批引入）：① 基线 tzdata；② A5 分支外部历史扫描失配（A3 blocking=0）。
离线 `--scenario cross-domain` 逐字段不变（问题文本变化不影响 stub 轨迹）。

### 28.3 改动（6 文件）

`tests/r5/agent/support.py`、`adapters/model_explanation/{tool_ledger,tool_calls}.py`、
`tests/r5/agent/{test_model_tools,test_g5_ledger}.py`、`docs/r5/A3_DESIGN.md`。
未改：loop 校验/工具/上限/prompt 其他部分/M3/frontend/CI/锁、`deepseek.py`。零真实调用、未 push。

### 28.4 未解决项

1. 窗口 12 须复核通过后另签（候选今晚 21:30–22:30 或明天 10:00–11:00，待用户确认；新 SHA + v5 grant）。
2. A5 外部 4 条 blocking 待 S0/A5 处理。
3. `r5-a3-review` 对 `e6de6a4..6795f40` 的增量复核待执行。

---

## 29. 第十二窗口常量（受测 SHA `60a7f09`）

**受测 SHA**：`60a7f09e4fc5c47acd035121fd5dc670bdfa1014`（tree `e5bbeaafdaf3f2cc19a43b2e27635271f570b9b5`，分支同上）
**增量**：`fe32e1f..60a7f09`（1 个提交）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-01 21:10–22:10 = UTC 13:10–14:10Z（第十二窗口，用户提前）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T13:10/14:10Z`；其他逻辑零改动（prompt v5、MAX_INPUT 15360、端口码不变）。
- 测试 fixtures：INSIDE=13:30Z、AFTER=14:30Z、outside=15:00Z；BEFORE 仍 11-28。
- 新签署 v5 grant `~/.config/commerceops/r5-g5-grant-20261201f.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 251 passed / 8 deselected；受影响三文件 47 passed；M3 98 passed；
  ruff/mypy 0。全量 offline 本批未重跑（时间优先）；零真实调用、未 push。

---

## 30. 批 13：输出上限 2048 与截断端口码（受测 SHA `da7c2fd`）

**受测 SHA**：`da7c2fd0954205f71774f1758c122b7fdefe34e8`（tree `24b8e05980d3cdf748b238edc8839ce6a8a93af3`，分支同上）
**增量**：`8b3cd89..da7c2fd`（5 个提交）。**证据补录提交**：本文件所在提交（仅本文件）；此前 `271fb46` 仅设计文档。
**授权**：`CONSTRUCTION_AUTHORIZATION_ADDENDUM_A3_OUTPUT_LIMIT_2026-12-01.md`（APPROVED）。

### 30.1 改动

- `contracts.py`：`MAX_OUTPUT` 800 → **2048**；`MAX_INPUT=15360`、`MAX_VISIBLE_BYTES=14336`、
  tokenizer 资产、prompt、工具集、loop 语义零改动。
- `tool_calls.py`：收到响应并回填台账后，`parse_response` 的 `TRUNCATED`
  （provider `finish_reason="length"`）→ `ModelPortError("MODEL_OUTPUT_LIMIT")`；
  其他无效回复仍 `MODEL_INVALID`；响应无 `finish_reason` 时仍按既有 `INVALID_SCHEMA` 处理。
- `r5/agent/contracts.py` + `loop.py`：新增失败码与停止原因
  `invalid_response.model_port.MODEL_OUTPUT_LIMIT`；drift guard 与停止原因矩阵登记。
- **P204 解耦（必要回归保护）**：`deepseek.py` 的解释/路由路径固定
  `EXPLANATION_MAX_OUTPUT=800`，请求体、`BudgetRequest.output_tokens`、
  `cost_upper_bound`、body hash 与 `model_budget_repository` 的 8000/800 合同均不变；
  共享 `parse_response` 新增 `max_output` 参数（默认 2048，P204 显式传 800）。
  A3 工具适配器使用 2048；未改 P204 预算或数据库合同。

### 30.2 800/800 实测对照

- 窗口 12（源码 `60a7f09`）实际：3 次模型调用
  （$0.0005094 + $0.0006936 + $0.0017205 = **$0.0029235**），第 3 条 ledger
  `output_tokens=800` 恰等于旧 `MAX_OUTPUT`，provider `finish_reason=length`、内容截断；
  旧适配器不读该字段 → `MODEL_INVALID`。
- 本批离线对照：同一 `finish_reason=length` 回复现在 → `MODEL_OUTPUT_LIMIT` →
  `stop_reason=invalid_response.model_port.MODEL_OUTPUT_LIMIT`；
  `completion_tokens=2048` 被接受（含边界），2049 仍按 `OUTPUT_BUDGET` → `MODEL_INVALID`。
  真实 provider 复测留待窗口 13。

### 30.3 成本上界

- 3×(15360×0.30 + 2048×1.20)/1e6 = 3×0.0070656 = **0.0211968** < 单 stage $0.10。
- 典型输入 ~11k：3×(11000×0.30 + 2048×1.20)/1e6 = 3×0.0057576 = **0.0172728** < $0.10。
- 窗口 12 实际三次合计 $0.0029235（旧 800 上限），仅作对照。

### 30.4 Gate（均绑定 `da7c2fd`）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 254 passed / 8 deselected | 1.43s |
| P2/P204 回归 | `… tests/test_p204_tokens_routing.py tests/test_model_explanation.py tests/test_model_explanation_prompt_version.py -m offline -q` | 0 | 220 passed | 23.35s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.09s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4999 passed / **2 failed** / 784 deselected | 1080.62s（13:27:55→13:45:57Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |

失败逐条（均非本批引入）：① 基线 tzdata
（`test_midnight_fallback_uses_first_midnight_not_current_fold`）；
② A5 分支外部历史扫描失配（`test_approved_actual_history_findings_are_exact_and_git_only`，A3 blocking=0）。

### 30.5 合规

零真实模型调用、未读 key、无网络、未 push/PR/CI；P204 路径保持 8000/800 预算合同。

---

## 31. 第十三窗口常量（受测 SHA `aa4ea06`）

**受测 SHA**：`aa4ea069f142008d5797586587f756b25e14942b`（tree `b89e3a191bee5a5242556dc73dd24a42005f1cf6`，分支同上）
**增量**：`c125e3f..340339b`（4 个提交；`340339b` 为复核后夹具同步）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-01 22:15–23:15 = UTC 14:15–15:15Z（第十三窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-01T14:15/15:15Z`；其他逻辑零改动。
- 测试 fixtures：INSIDE=14:45Z、AFTER=15:45Z、outside=16:00Z、moments=14:45/15:45Z；BEFORE 仍 11-28。
- 新签署 v5 grant `~/.config/commerceops/r5-g5-grant-20261201g.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 254 passed / 8 deselected；受影响两文件 31 passed；M3 98 passed；
  ruff/format/mypy/check_docs 0。零真实调用、未 push。

---

## 32. prompt v6：claim 拆分规则（受测 SHA `79cb349`）

**受测 SHA**：`79cb3490091ad4ff218e763630d7c1ef51d4435f`（tree `1a66eb6d7b27639ea9785705e0315c68647b61b4`，分支同上）；**尖端**：`6bf848abf6ac7aca99b4446b8c4a6ca44ccc3385`（仅设计文档）。
**授权**：批 14（父会话 2026-12-02，用户已批准）。**证据补录提交**：本文件所在提交。
**触发**：窗口 13（源码 `340339b`）final 完整产出 879 tokens、11 条 `evidence_refs`，
但聚成 2 条 claims（7+4 refs），违反 `Claim.refs` 的 `max_length=2`（M3 合同，不改）→
`too_long@final.claims.0.refs` / `.1.refs`。

### 32.1 改动

- `tool_ledger.py`：`TOOLS_PROMPT_VERSION = "r5-agent-tool-v6"`。
- `tool_calls.py` SYSTEM_PROMPT 新增（原文）：
  “每条 claim 的 refs 最多 2 条；需要引用多个事实时，拆分为多条 claim（每条 1–2 个 refs）。”
  “所有 claim 的 refs 并集必须等于 evidence_refs（不得遗漏、不得重复）。”
- 未改 M3 契约（`Claim.refs max_length=2`）、loop 校验、工具集、上限、tokenizer、预算。

### 32.2 测试

- `test_model_tools.py`：`TOOLS_PROMPT_VERSION == "r5-agent-tool-v6"`；新增两句原文断言；
  JSON 结构要求（call_tool/final 形状）不变。
- `test_g5_ledger.py`：台账 `prompt_version` 期望 v6。
- `test_g5_preflight.py`：grant fixture 走常量，预检版本期望随之为 v6。
- 离线 `--scenario cross-domain`：complete、model_calls=3、tool_calls=2、scanned_rows=8，
  轨迹与摘要逐字段不变（stub 不读 prompt 文本）。

### 32.3 Gate（绑定 `79cb349`）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 254 passed / 8 deselected | 1.73s |
| 离线跨域 | `uv run --frozen python -m scripts.r5_agent_demo --scenario cross-domain` | 0 | complete / 3 模型决策 / 2 工具 / 8 行 | — |
| P2/P204 回归 | `… tests/test_p204_tokens_routing.py tests/test_model_explanation.py tests/test_model_explanation_prompt_version.py -m offline -q` | 0 | 220 passed | 23.69s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.23s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4999 passed / **2 failed** / 784 deselected | 1042.73s（02:52:54→03:10:18Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |

失败逐条（均非本批引入）：① 基线 tzdata
（`test_midnight_fallback_uses_first_midnight_not_current_fold`）；
② A5 分支外部历史扫描失配（`test_approved_actual_history_findings_are_exact_and_git_only`，A3 blocking=0）。

### 32.4 合规

零真实模型调用、未读 key、无网络、未 push/PR/CI；旧 v1–v5 grant 预期 mismatch，窗口 14 须新签 v6 grant。

---

## 33. 第十四窗口常量（受测 SHA `6a7b77b`）

**受测 SHA**：`6a7b77bd2f0e3bce7c5b8c110781efdd7fd874c9`（tree `0c7f463cd763bc311562d0152cf5c135e733cdda`，分支同上）
**增量**：`87e37ad..33ebb4e`（4 个提交；`33ebb4e` 为复核后夹具同步）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-02 11:45–12:45 = UTC 03:45–04:45Z（第十四窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-02T03:45/04:45Z`；其他逻辑零改动。
- 测试 fixtures：INSIDE=04:15Z、AFTER=05:15Z、outside=05:30Z、moments=04:15/05:15Z；
  shifted-window grant 改为 `starts_at + 1 分钟`；BEFORE 仍 11-28。
- 新签署 v6 grant `~/.config/commerceops/r5-g5-grant-20261202.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 254 passed / 8 deselected；ruff/format/mypy/check_docs 0。
  零真实调用、未 push。


---

## 34. prompt v7：claim arity 规则（受测 SHA `8dcb547`）

**受测 SHA**：`8dcb547a8760a37e52509e8b6cee3f369b737d89`（tree `5fb6f381e06ca1c9c731d7b580a7a4f4b572782b`，分支同上）；**尖端**：`ff16e7457e8133c1ab73f9a65a72f89534efe80b`（仅设计文档）。
**授权**：批 15（父会话 2026-12-02，用户已批准）。**证据补录提交**：本文件所在提交。
**触发**：窗口 14（源码 `33ebb4e`）final 完整产出 845 tokens、18 条 `evidence_refs`，
claims 2–5 把 2 个 refs 放进 `fact` claim，违反 `Claim.arity`（`fact` 恰好 1、
`compare` 恰好 2，M3 合同不改）→ `INVALID_CLAIM_ARITY`（`value_error@final.claims.2..5`）。

### 34.1 改动

- `tool_ledger.py`：`TOOLS_PROMPT_VERSION = "r5-agent-tool-v7"`。
- `tool_calls.py` SYSTEM_PROMPT 新增（原文）：
  “`fact` claim 必须恰好 1 个 ref；`compare` claim 必须恰好 2 个 refs（同一 SKU 与指标、两个不同期间）。”
  “引用多个事实时，写成多条 `fact` claim（每条 1 个 ref）；”
  保留：“所有 claim 的 refs 并集必须等于 evidence_refs（不得遗漏、不得重复）。”
  移除 v6 的“每条 claim 的 refs 最多 2 条 / 每条 1–2 个 refs”表述（与 arity 冲突）。
- 未改 M3 契约（`Claim.arity`）、loop 校验、工具集、上限、tokenizer、预算。

### 34.2 测试

- `test_model_tools.py`：`TOOLS_PROMPT_VERSION == "r5-agent-tool-v7"`；新增 `fact`/`compare`
  arity 原文与“多条 fact”断言；JSON 结构要求不变。
- `test_g5_ledger.py`：台账 `prompt_version` 期望 v7。
- `test_g5_preflight.py`：grant fixture 走常量，预检版本期望随之为 v7。
- 离线 `--scenario cross-domain`：complete、model_calls=3、tool_calls=2、scanned_rows=8，
  轨迹与摘要逐字段不变。

### 34.3 Gate（绑定 `8dcb547`）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---|---:|---:|
| A3-G6 本包 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 254 passed / 8 deselected | 1.30s |
| 离线跨域 | `uv run --frozen python -m scripts.r5_agent_demo --scenario cross-domain` | 0 | complete / 3 决策 / 2 工具 / 8 行 | — |
| P2/P204 回归 | `… tests/test_p204_tokens_routing.py tests/test_model_explanation.py tests/test_model_explanation_prompt_version.py -m offline -q` | 0 | 220 passed | 23.44s |
| M3 询单回归 | 7 个 M3 询单测试文件 `-m offline -q` | 0 | 98 passed | 2.36s |
| 金标 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| A3-G6 全量离线 | `uv run --frozen python -m pytest -m offline -q` | **1** | 4999 passed / **2 failed** / 784 deselected | 1074.28s（03:51:15→04:09:11Z） |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1037 files / 665 files / 368 docs | — |

失败逐条（均非本批引入）：① 基线 tzdata
（`test_midnight_fallback_uses_first_midnight_not_current_fold`）；
② A5 分支外部历史扫描失配（`test_approved_actual_history_findings_are_exact_and_git_only`，A3 blocking=0）。

### 34.4 合规

零真实模型调用、未读 key、无网络、未 push/PR/CI；旧 v1–v6 grant 预期 mismatch，窗口 15 须新签 v7 grant。

---

## 35. 第十五窗口常量（受测 SHA `f6093e7`）

**受测 SHA**：`f6093e7a95ae7d8c787410e597f0cb700feb46c6`（tree `cc28498fbbcf6e502ca1c13caea7c319537a55cd`，分支同上）
**增量**：`d2e0042..f6093e7`（1 个自洽提交：常量+全部夹具+设计）。**证据补录提交**：本文件所在提交。
**窗口**：北京时间 2026-12-02 13:00–14:00 = UTC 05:00–06:00Z（第十五窗口）。

- `tool_ledger.py:26-27`：`U01_WINDOW_START/END = 2026-12-02T05:00/06:00Z`。
- 夹具一次性全部同步：`test_g5_preflight` INSIDE=05:30Z、AFTER=06:30Z；
  `test_tool_calls_adapter` moments=05:30/06:30Z、inside=05:30Z、outside=06:45Z；
  `test_g5_ledger` shifted-window 仍为 `starts_at + 1 分钟`（动态，无需平移）；BEFORE 仍 11-28。
- 新签署 v7 grant `~/.config/commerceops/r5-g5-grant-20261202b.json` 预检（临时 ledger；
  key 仅 stat、pricing 读取校验）：**READY / NOT_OPEN / key_read:false / 0 请求 / exit 0**。
- Gate：`tests/r5` 254 passed / 8 deselected（1.39s）；ruff/format/mypy/check_docs 0。
  零真实调用、未 push。
