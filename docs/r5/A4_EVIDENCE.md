# R5 A4 证据（作者自检）

**分支**：`codex/r5-a4-actions-20261128`
**提交**：Gate0 `e039aeb`；A4 主体 `53322ab`；demo 探针 `d53ee47`；跨组织测试 `36227eb`（本文件随最终提交）
**基线**：`origin/main = bf77e9a`（2026-11-28T08:11:43Z 重查未前进）；起点 `e86a1bc`

## 1. Gate 证据（命令 / 退出码 / 计数 / 耗时）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---:|---|---:|
| A4-G0 | `pytest tests/r5 -m offline -q` | 0 | **158 passed / 38 deselected（196 collected）** | 1.21s（修复轮整跑；末例加入后收集数 158/196 已核对） |
| A4-G0/G1/G2/G3 | `pytest tests/r5 -m integration -q`（自有 PG） | 0 | **38 passed / 158 deselected（196 collected）**；修复轮整跑 37 passed/95.36s + 新增 `test_decided_draft_does_not_leak_state_to_peers` 单独 1 passed/5.49s；审查实测 38 | 95.36s + 5.49s |
| A4-G1 并发 | `test_actions_pg.py::test_same_key_ten_concurrent_confirms_create_one_item` | 0 | 10 线程并发 × 10 次同键 → 1 item/1 execution/1 evidence/1 confirmation | — |
| A4-G2 分域 | `test_actions_pg.py::test_confirm_creates_single_internal_chain` | 0 | approvals/items/executions 各 1；`v41_action_receipts`/`p3_observations`/`analysis_reports`/`commerce_snapshots` 均 0 | — |
| A4-G3 | `test_demo_tenant_marker_is_persisted_and_separated`、`test_cross_shop_peer_and_approver_cannot_confirm` | 0 | demo_tenant true/false 各 1；跨店/跨组织/他人草稿 404；同店无角色 403 | — |
| A4-G4 M3 | M3 七文件 `-m offline -q` | 0 | 98 passed | 3.17s |
| A4-G4 P3/M1 | `test_p3_pg.py test_p3_approval_pg.py test_p3_execution_pg.py test_p3_revalidation_pg.py -m integration` | 0 | **72 passed**（修复轮复跑） | 328.11s |
| 金标 | `scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| 静态 | `ruff check` / `ruff format --check` / `mypy` / `scripts.check_docs` | 0/0/0/0 | 1046 files / 1046 files / 670 files / 372 docs | — |
| 敏感扫描 | `scripts.scan_secrets` | 0 | findings 2168（全部 reviewed public false positive）/ blocking 0 | — |
| 全量 offline | `pytest -m offline -q`（固定工具链） | 见 §4 | 见 §4 | 见 §4 |

环境注记：修复轮首次启动 P3 时因临时运行口令文件 `app-pass` 已被上轮清理删除，fixture 断言失败产生 **72 errors / 38.79s**（非代码失败，已中止）；重建口令文件后同命令 **72 passed / 328.11s**，两次并列保留。

环境：自有容器 `r5a4-20261128-pg`（镜像 `commerceops-m3-pgvector:8ee1df0-v1`，PostgreSQL 17.11 +
pgvector 0.8.7），`127.0.0.1:55441`，卷 `r5a4-20261128-pgdata`；测试自建/自删数据库；
运行角色 `commerceops_app` 由各数据库 `grant_runtime` 创建。

## 2. 覆盖矩阵

| Gate | 证据 |
|---|---|
| A4-G0-1 | `tests/r5/actions/test_http_auth_pg.py`：无会话 401、未信任 Origin 403、无 CSRF 403、admin-only 403、撤销会话 401、正常 200 |
| A4-G0-2 | `tests/r5/backend/test_gate0_guards.py`：缺 `r5.profit.read` → `tool_denied`；跨域首工具被拒 |
| A4-G0-3 | `test_gate0_pg.py`：owner 篡改 canonical_preview → `PREVIEW_TAMPERED`、0 回执 |
| A4-G0-4 | `test_gate0_guards.py`：死锁/序列化/锁冲突 → `CONCURRENT_CONFLICT` |
| A4-G0-5 | `test_gate0_pg.py`：20 位金额落库回读一致；21 位 DTO 拒绝 |
| A4-G0-6 | `test_gate0_guards.py`：`ProfitDataset.shop_id` 必填/空值拒绝/跨店 invalid_response |
| A4-G0-7 | `test_gate0_pg.py`：app 角色合法直插通过；符号/来源/摘要/行数/缺行 5 负例拒绝；job 身份改写拒绝 |
| A4-G1 | 同草稿第二键 `DRAFT_ALREADY_DECIDED`；十并发一份；旧版本 `VERSION_CONFLICT`；旧事实 `STALE_SOURCE`；过期 `DRAFT_EXPIRED`；撤权/换版本 `SESSION_INVALID`；跨店/跨组织/他人 `RESOURCE_NOT_FOUND`；重复池 `OPEN_ITEM_CONFLICT`；UNKNOWN 查询 |
| A4-G2 | 链落 `business_tasks/p3_task_sources/replenishment_plans/approvals/r5_action_evidence/executions/replenishment_items`；`v41_action_receipts` 零写；拒绝路径零业务链 |
| A4-G3 | `demo_tenant` 持久化（draft/evidence/confirmation）；demo/非 demo 计数分离；跨组织创建/确认拒绝 |
| A4-G4 | §1 各行 |

## 3. 0027 验证

- 现有 kind 负例：p3 item 缺 `source_snapshot_id` → `executions/items_evidence_binding` 拒绝；
  p3 plan 缺 observation → `p3_evidence_exclusive`/`p3_plan_evidence` 拒绝（`test_existing_m1_kinds_still_reject_evidence_gaps`）。
- 现有 M1 kind 行语义：p2/p3 分支逐字保留；M3 98、P3 72 集成通过。
- R5 路径不插入 `p3_observations`/`analysis_reports`/`commerce_snapshots`（链测试断言 0）。
- 运行角色：`commerceops_app` 下 create→confirm 全链脚本核验通过（含 `business.r5_demo_tenant` 探针）。
- downgrade：0027 按 0005/0007 惯例禁用破坏式回滚（`RuntimeError`，需备份恢复）→ 未执行，非失败。

## 4. 全量 offline（原始结果 + 分类）

**首跑**（2026-11-28T09:14:34Z–09:38:27Z；后台，当时并发 P3 集成与 R5 集成；输出经 `tail` 管道，管道退出码为 0，pytest 原始摘要如下）：

```
PATH=".tools/node/bin:.tools:$PATH" pytest -m offline -q
3 failed, 4902 passed, 811 deselected, 4 warnings in 1431.10s (0:23:51)
```

| 失败 | 分类 | 处置 |
|---|---|---|
| `tests/test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold` | **基线同现**（America/Havana tzdata，`bf77e9a` 已有） | 保留原失败，不修环境、不重跑求绿 |
| `tests/e2e/v41/test_runner.py::test_real_process_failure_accounting[timeout-1]` | **并发负载 flake**：全量运行时与 P3 集成/R5 集成并行；单独复跑 `0.85s` 通过 | 记录两次结果；未认定为 A4 回归 |
| `tests/test_p4_migration_diagnostic.py::test_fixed_d97_closure_hashes_and_isolated_imports_are_offline` | **A4 引入的期望更新**：历史迁移闭包排除元组未含 `0027_r5_actions.py`（断言 Extra items） | 已按补充单 `CONSTRUCTION_AUTHORIZATION_ADDENDUM_A4_0027_2026-11-28` 在元组加一行 `"0027_"`（提交 `a9368f4`）；单测复跑通过（5.84s） |

**复跑**（2026-11-28T10:07:43Z–10:31:16Z；**不并发**任何 P3/integration；树 `a9368f4`）：

```
PATH=".tools/node/bin:.tools:$PATH" pytest -m offline -q
1 failed, 4904 passed, 811 deselected, 4 warnings in 1411.08s (0:23:31)
pytest_exit=1
```

| 失败 | 分类 | 处置 |
|---|---|---|
| `test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold` | **基线 tzdata 同现** | 保留原始 `pytest_exit=1`，不修环境、不重试 |

差分：首跑 3 failed / 4902 passed → 复跑 1 failed / 4904 passed（+2：诊断一行修复后的闭包测试与 e2e `timeout-1`）；
两次 selected 均为 4905、deselected 811。**首跑失败项与复跑结果并列保留，不合并为"基本通过"；复跑仅余基线 tzdata。**

**修复轮复跑**（2026-11-28T11:21:16Z–11:43:58Z；**不并发**任何 P3/integration；树 `609b388`，含 P1-01/P2 修复）：

```
PATH=".tools/node/bin:.tools:$PATH" pytest -m offline -q
1 failed, 4904 passed, 814 deselected, 4 warnings in 1360.70s (0:22:40)
pytest_exit=1
```

仅基线 tzdata；deselected 814（新增 app 角色集成测试均属 integration）。三次结果并列保留。

## 5. 失败 / NOT_RUN / 已知限制

1. 全量 offline：首跑 3 failed（基线 tzdata + e2e 并发 flake + 0027 诊断闭包）；上一轮复跑（无并发）与
   修复轮复跑（无并发，含 P1/P2）均仅余基线 tzdata（1 failed / 4904 passed，`pytest_exit=1`）；三次并列见 §4。
2. 0027 downgrade：项目惯例禁用，NOT_RUN。
3. demo reset：未实现 R5 reset；既有 `v4_demo_seed.gc_tenant` 在组织存在 business_tasks 时拒绝
   （`V4_GC_BUSINESS_DEPENDENCY`），故 R5 任务不会被 demo reset 误删；"reset 不碰非 demo"为
   代码路径推理，未执行真实 reset（V4 demo 绑定未在测试中完整构造）。
4. R5 工作项完成/关闭（`ItemStore` 只认 M1 kind）与 A5 Web 未实现。
5. `sku_key` 前缀与 DB `shop_id` 无结构映射（A1 身份是文本店铺键）。
6. 未 push/PR/CI；未调用 provider/真实平台/真实数据。

## 5b. 审查 P1-01 / 同轮 P2 修复（2026-11-28 补充单）

| 项 | 修复 | 证据 |
|---|---|---|
| P1-01 | `grant_runtime` 追加 R5 action 三表 SELECT/INSERT、drafts 仅 `UPDATE(status,approval_ref)`、`EXECUTE r5_demo_tenant(uuid)`、0026 import 三表 SELECT/INSERT + jobs `UPDATE(state,committed_at)`（存在性守卫，legacy 修订安全）。注：jobs 的 `UPDATE(state,committed_at)` 是 0026 `r5_import_jobs` 既有条件授权的镜像，不是扩权 | `tests/r5/actions/test_runtime_grants_pg.py`：fresh 顺序 migrate→setup-checkpointer→grant-runtime；`commerceops_app` create→confirm→1 item；app 角色 HTTP 401/403/404 与跨主体负例；2 passed / 6.35s |
| P2-02 | 非创建人一律 404（按草稿查询回执前校验所有权） | `test_decided_draft_does_not_leak_state_to_peers`（1 passed） |
| P2-05 | app 角色 HTTP 负例：anonymous_bootstrap 401、错误 CSRF、无 Origin、跨主体、confirm 非法 UUID | 同上 runtime 测试 |
| P2-06 | `/confirm` 非法 UUID → 404（不再 503） | 同上 |
| P2-01/03 | S0 书面追认（R5 回执表；夹具 `shop_id=shop_key`） | `docs/r5/A4_DESIGN.md` §7；P2-03 的 A5 UUID 映射义务已注明 |
| 挂账 | P2-07/08/09/10/11/12 | 记入 A4 验收/A5/A-full 清单 |
| P2-D3 | `REVOKE → grant-runtime → 断言恢复` 的授权恢复测试 | 记为 **A5 前置**（本轮保持 docs-only，不改测试） |

修复轮回归：R5 offline 158 / integration **38**（整跑 37 + 末例单独 1；收集 196）；M3 98；P3 72（最终树复跑见 §1）；
全量 offline 无并发见 §4 修复轮。

## 6. 资源清理（2026-11-28，台北）

| 项 | 状态 |
|---|---|
| 容器 `r5a4-20261128-pg` | **Exited (0)**（镜像 `commerceops-m3-pgvector:8ee1df0-v1`，PostgreSQL 17.11） |
| 卷 `r5a4-20261128-pgdata` | **保留**（未删除） |
| 端口 `127.0.0.1:55441` | 无监听 |
| 临时凭据目录 `/private/tmp/r5-a4-20261128`（`pg-pass`/`app-pass`） | 已删除 |
| 仓库外其他资源 | 无新网络/无其他容器；`.tools`/`frontend/node_modules` 为 gitignore 构建产物 |
