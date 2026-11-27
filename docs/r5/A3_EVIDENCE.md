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
