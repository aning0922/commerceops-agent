# R5 A4 Gate0 设计与证据

**分支**：`codex/r5-a4-actions-20261128` ｜ **起点**：`e86a1bc`（A3 尖端，源码 `229c5b5`）
**基线**：`origin/main = bf77e9a`（2026-11-28T08:11:43Z 重查未前进）
**范围**：Gate0 七项 A4 前置 P2；不含 A4 主体（等主体设计裁定后另片提交）。

## 1. 逐项设计

| ID | 修复 | 位置 | 正例/负例 |
|---|---|---|---|
| G0-1 / P2-12 | 新 `/api/v5/` 边界复用现有 `commerceops_session` 会话、Origin 白名单、`X-CSRF-Token`、principal 与 shop 角色；显式 `r5_actions_enabled` 开关，默认关闭 | `entrypoints/r5_http.py`、`entrypoints/api.py`（窄接线 + env `COMMERCEOPS_R5_ACTIONS_ENABLED`） | `tests/r5/actions/test_http_auth_pg.py`：无会话 401、未信任 Origin 403、无 CSRF 403、admin-only 403、撤销会话 401、正常 200 |
| G0-2 / P2-R7 | `AgentIdentityPort` 增加 `permits(context, permission)`；`run_turn` 在注册表/效果检查后、执行前按 `ToolSpec.permission` 服务端复核，失败 `tool_denied` | `application/r5/agent/contracts.py`、`agent/loop.py` | `test_gate0_guards.py`：缺 `r5.profit.read` → `tool_denied`/0 调用；只给利润权限时跨域首工具被拒 |
| G0-3 / P2-03 | 确认时从 `canonical_preview` 重算 `job_digest`（`ledger.preview_digest`），与库内摘要及 `file_digest` 比对；解析失败也归为 `PREVIEW_TAMPERED` | `application/r5/ledger.py`、`store.py` | `test_gate0_pg.py`：owner 篡改 canonical_preview → `PREVIEW_TAMPERED`、0 回执/0 行；原正常确认回归通过 |
| G0-4 / P2-08 | 死锁/序列化失败/锁不可用统一映射 `CONCURRENT_CONFLICT`（可重试冲突码），`UniqueViolation` 原分类保留 | `application/r5/store.py`、`contracts.py` | `test_gate0_guards.py`：三类错误映射 + monkeypatch 确认路径归类；`UniqueViolation` 不误判 |
| G0-5 / P2-01 | 0027 将 `r5_settlement_rows.amount` 放宽为 `numeric(25,5)`，与 DTO 20 位整数上限一致 | `migrations/versions/0027_r5_actions.py` | `test_gate0_pg.py`：20 位金额经预览→确认落库回读一致；DTO 21 位仍拒绝 |
| G0-6 / P2-R2 | `ProfitDataset` 新增必填 `shop_id`；`r5.read_profit` 要求参数/上下文/数据集三者同店同 ID | `application/r5/tools.py` | `test_gate0_guards.py`：空 `shop_id` 拒绝；数据集 `shop_id` 与上下文不符 → `invalid_response`/0 调用；原 shop-a/shop-b 用例回归通过 |
| G0-7 / P2-09 | 0027 按 0025 模式新增 R5 行不变量触发器：job 身份不可变且只能提交一次；receipt 必须匹配 job（org/shop/file/job digest/row_count/state）；settlement 行必须匹配 job 与 `source_ref`、满足 fee 符号规则；receipt 延迟提交触发器校验行数与 job=COMMITTED；receipt/行拒绝 UPDATE/DELETE | `migrations/versions/0027_r5_actions.py` | `test_gate0_pg.py`：app 角色（`SET ROLE commerceops_app`）合法直插通过；符号/来源/摘要/行数/提交缺行五个负例均拒绝；job 身份改写对 app 为权限拒绝、对 owner 为触发器拒绝；过期夹具改为显式绕过触发器（`test_ledger_pg.py` 一处） |

## 2. Gate0 证据（本机，绑定工作区当前 HEAD 之前未提交改动；提交 SHA 见报告）

| 命令 | 退出码 | 计数 | 耗时 |
|---|---:|---|---:|
| `pytest tests/r5 -m offline -q` | 0 | 158 passed / 19 deselected | 1.68s |
| `COMMERCEOPS_DB_*=<owned> pytest tests/r5 -m integration -q` | 0 | 19 passed / 158 deselected | 19.55s |
| M3 七文件 `-m offline -q` | 0 | 98 passed | 4.07s |
| `scripts.r5_golden verify --out tests/fixtures/r5` | 0 | 一致 | — |
| `ruff check` / `ruff format --check` / `mypy` | 0/0/0 | 664 files / 260 files | — |

自有 PG：容器 `r5a4-20261128-pg`（镜像 `commerceops-m3-pgvector:8ee1df0-v1`，PostgreSQL 17.11），
`127.0.0.1:55441`，卷 `r5a4-20261128-pgdata`；测试自建/自删数据库，角色 `commerceops_app` 仅存在于该自有库。

## 3. 边界与说明

1. `tests/r5/agent/{support.py,test_access_guards.py}` 的两处改动是 G0-2/G0-6 的必然结果
   （身份端口新增方法、`ProfitDataset` 新增必填字段；仓内仅这两个实现/构造点）。
   该路径不在 A4 白名单字面清单内，作为窄测试夹具同步在报告中标出，等 S0/审查确认。
2. 0027 触发器只做数据库侧不变量，不改 0001–0026 历史迁移；应用层校验语义不变。
3. A4 主体（ActionDraft/ConfirmRequest/内部工作项/回执分域）尚未实现；
   其与 M1 审批表的最小链设计待裁定后另片提交，不在本文件范围内。
4. 未 push、未建 PR、未触发 CI；未调用真实模型/平台/数据。
