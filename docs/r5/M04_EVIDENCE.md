# R5 M-04 证据（作者自检）

**分支**：`codex/r5-m04-agent-http-20261202`
**受测冻结**：`13d0947126ea7d38197dda60186cc24c03665c08`（tree `971ca52a649b33614807b7aebbd08d2d0e356c27`，由本文件提交前的最后代码/测试提交构成）
**集成提交**：`acaa8fc`（A3 `370a3d6` 普通 merge）；合同/装配 `f3f6d0e`；运行时 `34524fb`；端点 `bdf5165`；测试 `13d0947`
**基线**：A4 尖端 `09b8a7a`（2026-12-02 核对为分支起点）
**工作区**：未 push / 未建 PR / 未触 CI / 未调用真实模型、平台或业务写。

## 1. Gate 证据（命令 / 退出码 / 计数 / 耗时）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---:|---|---:|
| M04-G1 | `pytest tests/r5/m04 -m integration -q`（自有 PG；含 G1/G2/G3/G4 ASGI） | 0 | **8 passed / 12 deselected**；其中 `test_m04_g1_offline_turn_complete_across_two_domains` 断言 `complete`、`tool_calls≥2`、`inventory+orders` 两域、claims 引用与 `evidence_refs` 完全一致、`evidence_mode=offline_stub`、响应字段全集 | 34.32s |
| M04-G2 | 同上（负例） | 0 | 无会话 401 `SESSION_INVALID`；无 CSRF 403 `CSRF_INVALID`；错 Origin 403 `ORIGIN_DENIED`；存在但无店铺授权 403 `ACCESS_DENIED`；未知店铺 404 `RESOURCE_NOT_FOUND`；无任何 grant 的身份 403（边界）；非法体/期间/重复 SKU 422 `INVALID_REQUEST` | 同上 |
| M04-G3 | `pytest tests/r5/m04 -m offline -q`（模型端口）+ 上述 HTTP 负例 | 0 | 12 passed / 8 deselected / 1.08s；未配置运行时 → 503 `MODEL_NOT_ENABLED`；live 缺四路径 → `LIVE_NOT_CONFIGURED`；窗口 NOT_OPEN/EXPIRED → `U01_WINDOW_NOT_ACTIVE`（先于 pricing/ledger/key）；坏 grant → `U01_CONFIG_INVALID`；HTTP 503 响应无 `status`、key 文件不存在/未读取 | 1.08s + 34.32s |
| M04-G4 只读 | `test_m04_g4_turn_does_not_write_business_tables` | 0 | 6 张业务表（business_tasks/approvals/executions/replenishment_items/r5_action_drafts/r5_action_confirmations）前后计数相等 | 同上 |
| M04-G4 M3 | M3 七文件 `-m offline -q` | 0 | **98 passed** | 2.92s |
| M04-G4 P3/M1 | `test_p3_pg.py test_p3_approval_pg.py test_p3_execution_pg.py test_p3_revalidation_pg.py -m integration`（自有 PG） | 0 | **72 passed**（冻结复跑；早期复跑同 72/398.94s） | 338.13s |
| R5 回归 offline | `pytest tests/r5 -m offline -q` | 0 | **274 passed / 46 deselected** | 2.04s |
| R5 回归 integration | `pytest tests/r5 -m integration -q`（自有 PG） | 0 | **46 passed / 274 deselected**（A4 38 + M04 8） | 136.38s |
| 静态 | `ruff check .` / `ruff format --check .` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 全仓通过 / 1064 files / 686 files / 374 docs | — |
| 敏感扫描 | `scripts.scan_secrets` | 1 | findings 2172：reviewed false positives 2168、`reviewed_public_merge_copy` 等已登记；**blocking 4 全部位于 A5 分支 `codex/r5-a5-web-20261128` 的提交 `fea90c9`/`6a4f90f`（非本分支祖先），本分支内容与历史新增 blocking 0**；dir/index 0 | — |
| 全量 offline | `PATH=".tools/node/bin:.tools:$PATH" pytest -m offline -q`（固定工具链，无并发） | 1 | **2 failed / 5019 passed / 822 deselected**，1100.73s；失败＝既有 tzdata 基线 + 共享 A5 分支 ref 触发的历史扫描质量门（见 §4） | 1100.73s |

> 敏感扫描注记：4 条 blocking 属于 A5 分支已知的页面扫描门禁问题（前页文件 `frontend/*`），
> 不在本包白名单与分支历史内；本包不修改 A5 分支，也不将其计为本包通过项。

## 2. 覆盖矩阵

| 约束 | 实现 / 证据 |
|---|---|
| 端点路径 | `POST /api/v5/r5/agent/turns`（`entrypoints/r5_http.py` `_router`） |
| 复用 A4 会话边界 | `_boundary`（cookie/Origin/CSRF/principal）；G2 负例逐项覆盖 |
| 店铺授权 | `business.shops`（本组织、mock、`external_shop_key=shop_key`）+ `role_scope(operator/approver)`；G2 覆盖 403/404 |
| 请求严格性 | `AgentTurnRequest` strict/extra=forbid；`_command` 限 64 KiB、拒重复键/NaN；G2 422 |
| `skus` 缺省 | 夹具该店全部商品键（`fixture_skus`）；`test_context_uses_fixture_identity_and_session_skus` |
| 响应字段 | `AgentTurnResponse` 全集固定，无 results/权威数值；`test_response_view_has_exact_contract_fields` |
| 模型端口默认 | `offline_stub`（`OfflineStubChooser`）；G1 complete 证据 |
| live 门禁 | 四路径显式 + `window_status=ACTIVE` + `preflight` + tokenizer 剖面；任一不满足 503 `MODEL_NOT_ENABLED`；G3 单测/HTTP 负例 |
| 不降级 | `ModelNotEnabled` 只映射 503 错误码；503 响应无 `status`；key 未创建/未读取 |
| 只读 | G4 计数断言；代码仅 SELECT/`role_scope`/`actor_guard` |
| 不写 M1–M3 语义 | M3 98、P3 72、R5 274/46 回归；未改迁移/审批/库存/权限策略 |

## 3. A3 合并冲突解决

- 唯一冲突：`application/r5/agent/loop.py` `tool_denied` 区域。
- 保留 A4 权限复核：`identity.permits(...)` 为假 → `Stop("tool_denied", "tool_denied.permission")`；
  保留 A3 注册表拒绝：未知工具/effect 不允许 → `Stop("tool_denied", "tool_denied.registry")`。
- `tool_denied.permission` 已登记 `test_stop_reason_drift_guard.py::REGISTERED`、`docs/r5/A3_DESIGN.md` §4.7，
  并新增 `test_stop_reasons.py::test_tool_denied_permission` 覆盖。
- 合并后 A3 的 G5 窗口/台账/prompt 语义未改；G5 相关离线测试全部通过。

## 4. 失败与 NOT_RUN（逐条，保留原始结论）

1. **P3 首跑 72 errors（环境，非代码）**：首次运行未设置 `COMMERCEOPS_DB_RUNTIME_PASSWORD_FILE`，
   `test_p3_pg.py` fixture 断言 `settings.runtime_password_file` 为空；创建 0600 运行口令文件后同命令
   **72 passed / 398.94s**（早期代码态），冻结复跑 **72 passed / 338.13s**。三次并列保留，不合并为“通过”。
2. **全量 offline 2 failed（均不在本包代码路径）**：
   - `tests/test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold`：
     已知 tzdata 基线（A1/A2 差分同失败、A4 三次整跑同失败），本包未改时区代码；原样保留。
   - `tests/test_quality_gates.py::test_approved_actual_history_findings_are_exact_and_git_only`：
     该测试以 `git rev-list --all` 扫描全部本地 ref；同仓共享的 A5 分支
     `codex/r5-a5-web-20261128`（`fea90c9`/`6a4f90f`）带来 4 条未登记的 `generic-api-key`
     历史行（A5 已知 P1，见 §1 注记），因此在 `--all` 下失败。**同规则仅扫 `HEAD`
     （`--log-opts=HEAD --full-history -m`）复核：1700 行、未登记 0**。本包不修改 A5 分支、
     不登记其 finding、不改扫描器；该失败保留并归因于共享 ref 环境状态。
3. **NOT_RUN**：live 真实模型调用（U-01 窗口已过期且本包未配置 live；不读 key、不触网）。
4. **NOT_RUN**：Hosted CI、push、PR、main 合并、真实平台/业务数据。
5. **环境注记**：全量 offline 依赖固定工具链与 `frontend/node_modules`
   （`scripts.bootstrap_tools` 校验下载 + `npm ci --ignore-scripts`，锁零差异）；不修改全局环境。
6. **敏感扫描 4 条 blocking 属 A5 分支**（见 §1 注记），不属本包；未登记为已审 fp，也未改扫描器。
7. **全量 offline 预跑主动中止**：首轮整跑在约 60% 时发现其后两处小修（`api.py` 复用同一
   `r5_actions_enabled`、会话撤销按 `access_denied` 收敛、测试增补严格响应视图断言），
   为避免以旧模块内存态充当最终证据而停止；该预跑不计入 Gate，最终以冻结 `13d0947`
   内容无并发重跑（§1）为准。

## 5. 资源

自有容器 `r5m04-20261202-pg`（镜像 `commerceops-m3-pgvector:8ee1df0-v1`，PostgreSQL 17.11），
`127.0.0.1:55443`，卷 `r5m04-20261202-pgdata`；测试自建/自删数据库；临时口令文件
`/tmp/r5-m04-20261202/{pg-pass,app-pass}`（0600）。未触碰其他项目容器/卷。
测试完成后容器已 `stop`（Exited 0）、卷 `r5m04-20261202-pgdata` 保留；临时口令文件已删除、
端口 55443 已关闭（容器因 bind 口令文件删除需重建后方可再启，卷数据保留）。
项目内仅 `.tools`（固定 node/gitleaks）与 `frontend/node_modules`（gitignore 构建产物）。

## 6. 未纳入 / 边界

- live 模型的 cross-source SKU 别名（A3 窗口 6 演示专用）未引入端点；live 未在本包触发。
- 一个部署配置服务一个夹具店铺（当前 `shop-a`）；无规范结算文件的店铺返回 503，不猜测。
- 端点不写审计/回执/执行链；这些仍由 A4 草稿确认路径负责。
- 本文件为作者自检，不代替独立复核。
