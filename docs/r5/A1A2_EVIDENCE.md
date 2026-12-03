# R5 A1 + A2 证据记录

**受测 SHA**：`a95cf6109a52100663e802fd061208406ecad576`（tree `cb20780c21fb6003d4b8e55251809f7415399587`）
**分支**：`codex/r5-amin-data-20261127`
**基线**：`origin/main = bf77e9a20a103791df96d5c8f65dffa4019cfd79`（2026-11-27T04:44:12Z 首次重查；2026-11-27T05:40Z 前再次确认未前进）
**证据时点**：2026-11-27，UTC。
本文件是代码冻结后的证据补录提交；受测代码 SHA 仍为 `a95cf61`，不含本文件自身。

---

## 1. Gate 结果

| Gate | 命令 | 退出码 | 计数 | 耗时 | 结论 |
|---|---|---|---:|---:|---|
| G-A1-1/2/3、G-A2-2/3/4 与 A2 离线面 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 44 passed / 8 deselected | 2.47s（进程 4s） | 通过 |
| 金标校验 | `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 6 文件 + manifest 全部一致 | 0.04s | 通过 |
| G-A2-1（PG 持久化/原子/幂等） | `COMMERCEOPS_DB_*=<owned> uv run --frozen python -m pytest tests/r5/backend -m integration -q` | 0 | 8 passed / 44 deselected | 4.73s（06:02:29–06:02:34Z） | 通过 |
| G-REG（全量离线） | `uv run --frozen python -m pytest -m offline -q` | 1 | 4790 passed / **1 failed** / 784 deselected | 1316.16s | **未全通过**：唯一失败为基线同现的 tzdata 环境项（见 §2.1） |
| 统一检查 | `uv run --frozen python -m scripts.check` | 1 | 前 10 个 CHECK 阶段通过；第 11 阶段（内嵌离线 pytest）以上述 1 failed/4790 passed 结束；第 12–14 阶段未执行 | 06:03–06:27Z（内嵌离线 1320.28s） | **未全通过**，原因同 §2.1；见 §2.4 补充 |

Gate 映射：`test_golden.py`→G-A1-1；`test_identity.py`→G-A1-2/G-A1-3；`test_settlement_preview.py`+`test_ledger_policy.py`→G-A2-1（离线面）；`test_compute.py`→G-A2-2/G-A2-3/G-A2-4；`test_ledger_pg.py`→G-A2-1（PG 面）。

## 2. 失败与 NOT_RUN（逐条）

### 2.1 tzdata（环境性，基线同现，不计本次代码失败）

- 失败：`tests/test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold`
  —— `America/Havana` 2026-11-01 `fold` 期望 1、本机 tzdata 返回 0。
- 差分：在独立基线 worktree（`bf77e9a`，detached）运行同一测试 → **同样失败**；与独立审查基线记录的 1 项 tzdata 失败一致。
- 处置：不改环境、不重跑求绿；G-REG/`scripts.check` 均因该项以退出码 1 结束，**未写成全绿**。

### 2.2 e2e 环境（已消除，不计代码失败）

- 冻结前全量离线首跑（commit `578d1db`）17 项 `tests/e2e/{v4,v41,web}` 失败，原因是本 worktree 未安装前端依赖（`.tools/node/bin/node` 校验脚本缺模块）。
- 以固定工具链执行 `PATH=.tools/node/bin:$PATH npm --prefix frontend ci --ignore-scripts`（node 24.21.0 / npm 11.19.0；系统 node20/npm10 因 engines 不符先失败一次，保留记录）后：
  `pytest tests/e2e/v4 tests/e2e/v41 tests/e2e/web -m offline -q` → **679 passed / 3 deselected，23.47s，退出 0**。
- 冻结 SHA 的最终全量离线运行中此 17 项全部通过。

### 2.3 d97 迁移闭包（代码导致，已按补充授权修复，同 SHA 单列）

- `tests/test_p4_migration_diagnostic.py::test_fixed_d97_closure_hashes_and_isolated_imports_are_offline`
  把当前迁移文件名集合与冻结 d97 快照比对，排除元组原只到 `"0025_"`；新增 `0026_r5_ledger.py` 使其失败（基线同测试通过，差分确认唯一原因）。
- 处置：按产品 owner 补充授权（`CONSTRUCTION_AUTHORIZATION_ADDENDUM_0026_2026-11-27.md`）仅在该文件加一行 `"0026_"`；该文件无其他改动，历史迁移与其余排除项未动。修复与 0026 同处受测 SHA `a95cf61`。
- 修复后该测试通过；未再出现其他由 0026 导致的白名单外失败。

### 2.4 `scripts.check` 后段（NOT_RUN，补充单独执行）

`scripts.check` 在首个失败阶段即停止，后续三项**未在该命令内执行**；为补充证据单独运行（不计为 Gate 通过）：

| 补充项 | 结果 |
|---|---|
| `npm --prefix frontend run typecheck` | 退出 0（1.3s） |
| `npm --prefix frontend audit --audit-level=low` | 退出 1：`next` 1 项 moderate（GHSA-mfr8-8qww-v76h）；锁文件与基线逐字节相同 |
| `pip-audit`（check.py 同参数） | 退出 1：`opentelemetry-api 1.45.1` CVE-2026-126360（修复版 1.45.2）；`uv.lock` 与基线相同 |

两项审计命中为依赖公告随时间变化所致，与本次改动无关（`uv.lock`、`frontend/package-lock.json` 在 `bf77e9a..a95cf61` 零差异）；锁文件按授权禁止修改，未处理。

### 2.5 明确 NOT_RUN

- Hosted CI、push、PR、merge：未授权，未执行。
- A3 及以后、模型调用、真实平台/数据：未授权，未执行。
- XLSX 的 PG 确认链路：未单独运行；离线已验证 XLSX 与 CSV 归一化行一致，PG 确认使用同一规范化行（设计同路径）。
- 并发双确认压力测试：未运行；已实现锁后回执重查与唯一约束兜底，顺序重放已测。

## 3. 资源与清理证据

| 项 | 值 |
|---|---|
| 容器 | `r5a1a2-20261127-pg`，镜像 `commerceops-m3-pgvector:8ee1df0-v1`（固定基础 digest `sha256:3645…3826`）；2026-11-27T06:02:57Z `docker stop`，状态 Exited (0) |
| 首次尝试 | 纯 `postgres:17.11` 镜像迁移因缺 `knowledge_ext`/vector 扩展失败（0020 迁移），未改环境；改用仓库已固定的 pgvector 镜像后通过；失败现场与首次卷保留 |
| 端口 | `127.0.0.1:55433` → 容器停止后已无监听（`lsof` 无输出） |
| 卷（保留） | `r5a1a2-20261127-pgdata`（首次纯镜像尝试）、`r5a1a2-20261127-pgdata-v2`（pgvector 运行，保留证据） |
| 网络 | 仅默认 bridge，无新建网络 |
| 集成测试数据库 | 每用例新建 `r5_ledger_<uuid>` 并在 fixture `finally` 中 `DROP DATABASE … WITH (FORCE)`；卷内仅余模板库 |
| 凭据 | `/private/tmp/r5-a1a2-20261127/pg`（0600）在停止后整体删除，报告不含秘密 |
| 时间窗 | 首次启动 05:10:37Z；pgvector 就绪 05:11:16Z；集成 Gate 06:02:29–06:02:34Z；停止 06:02:57Z |

## 4. 改动文件对照白名单（`git diff --name-status bf77e9a..a95cf61`）

全部 27 个文件均在 A1/A2 授权范围：

- `backend/src/commerceops/application/r5/**`（6 个新模块）——白名单；
- `backend/migrations/versions/0026_r5_ledger.py`——白名单（确需新表）；
- `scripts/r5_golden.py`、`tests/fixtures/r5/**`（7）、`tests/r5/**`（10）、`docs/r5/**`——白名单；
- `tests/test_p4_migration_diagnostic.py`（+1 行）——**补充授权单唯一例外**。

未修改：`v41/imports.py`（复用 `parse_file`，无需扩展）、`frontend/**`、`workflows/**`、`replenishment/**`、审批/回执表、`0001–0025` 迁移、CI/Compose、锁文件、`.gitleaks.toml`、`AGENTS.md`、`docs/STATUS.md`。
敏感扫描：`scripts.scan_secrets` 0 阻断（2168 条历史 reviewed false positive 不变）；文档检查 365 份 0 错误；ruff/format/mypy strict 0 问题。

## 5. 未解决项

1. tzdata 环境项与两项依赖公告为仓库既有环境状态，需 Root/审查统一记账，不在本包权限内处理。
2. 独立审查（`r5-a1a2-review`）尚未进行；本报告不代替审查。
3. A3 及后续依赖 A1/A2 通过独立审查后另行授权。

---

## 6. 独立审查修订增量（5 项必改，受测 SHA `c63f277`）

**受测 SHA**：`c63f2770c75651e8e89854edd223017d0e63f69d`（tree `a45942e77f337da8ba9e8eab9b1193c68c48a51e`，分支同上）。
本节为修复后的增量证据；§1–§5 绑定 `a95cf61` 的历史结果保持不变。

| 修订 | 内容 | 对应测试/文档 |
|---|---|---|
| P2-02 时区 | `contribution` 显式接收店铺时区（IANA），按本地日期归属期间与头程；不用 UTC 日期、不由币种推断。边界：`2026-11-01T00:30+08:00`（`10-31T16:30Z`）计入 11 月；`11-30T16:00Z`（12-01 00:00+08）不计入 11 月 | `test_period_attribution_uses_explicit_shop_timezone`、`test_period_boundary_at_local_midnight`、`test_freight_period_uses_shop_timezone`；设计 §3.6 |
| P2-05 汇总口径 | `provenance_summary` 只统计 `cost_basis_refs` 成本组件；收入行不混入。shop-a `{allocated:6, imported_synthetic:2, settlement_row:2}`；shop-b `{imported_synthetic:2, settlement_row:1}` | `test_golden_shop_a_contribution_is_partial_with_missing_cost`、`test_golden_shop_b_contribution_is_complete` |
| P2-06 错误码 | 异店行 `SHOP_MISMATCH`；行/成本/头程/参数币种冲突统一 `LedgerRejected("CURRENCY_MISMATCH")`（不再经 Pydantic ValidationError）；非法时区 `INVALID_TIMEZONE` | `test_foreign_shop_lines_are_shop_mismatch`、`test_cost_currency_mismatch_is_ledger_rejection`、`test_invalid_timezone_is_rejected` |
| P2-13 小计语义 | `known_subtotal` 固定为分量级已知小计：未知分量整项剔除；COMPLETE 时等于 `contribution`；shop-a PARTIAL 期望 `3500`（不再含部分已知 cogs） | DTO 字段注释；设计 §3.6；黄金用例断言 |
| P2-10 表述 | 本文件 §1 阶段计数更正为“前 10 个 CHECK 阶段通过”（第 11 阶段为失败的离线 pytest） | §1 表 |

**修复后 Gate（均绑定 `c63f277`）**

| 命令 | 退出码 | 计数 | 耗时 |
|---|---|---:|---:|
| `uv run --frozen python -m pytest tests/r5 -m offline -q` | 0 | 50 passed / 8 deselected | 0.88s |
| `uv run --frozen python -m scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 文件+manifest 一致 | 0.04s |
| `COMMERCEOPS_DB_*=<owned> uv run --frozen python -m pytest tests/r5/backend -m integration -q` | 0 | 8 passed / 50 deselected | 4.83s（07:04:39–07:04:45Z） |
| `uv run --frozen python -m pytest -m offline -q` | **1** | 4796 passed / **1 failed** / 784 deselected | 1365.90s（07:04:52–约 07:27:38Z） |
| `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0 / 0 / 0 / 0 | — / — / 635 文件无问题 / 366 份 0 错误 | — |

唯一失败仍为基线同现的 `test_midnight_fallback_uses_first_midnight_not_current_fold`（America/Havana tzdata），差分结论不变；未修环境、未重跑求绿，原始 exit 1 保留。

**第二轮资源（2026-11-27）**：容器以固定 pgvector 镜像重启，使用全新自有卷 `r5a1a2-20261127-pgdata-v3`；07:04:36Z 就绪，07:04:52Z 停止（Exited 0），端口 55433 已释放，凭据目录已删除；保留卷 `…-pgdata`、`…-pgdata-v2`、`…-pgdata-v3`。
