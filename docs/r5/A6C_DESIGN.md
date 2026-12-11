# R5 A6c 设计与证据：只读对账视图

**分支**：`claude/r5-a6-import-ledger-recon-a138fe`（独立 worktree）
**基线**：`main = 35e3fba`（tag `r5-amin-20261203`）；接续 A6b `64e79fb` 与修复批 2 `bd7a376`。
**授权**：第二次独立审查 PASS 后的 A6c 指示（2026-12-06）；本文件只覆盖 **A6c**。
**迁移**：仍只有 `0028_r5_cost_freight_recon`；A6c 未新增迁移、未改写 ≤0027。
**写入**：A6c 不新增任何业务写入路径；确认/纠正仍只走既有 `ConfirmLedgerImport`。

---

## 1. 范围

| 能力 | 本包 |
|---|---|
| 只读对账端点 | `GET /api/v5/r5/ledger/reconciliation`，返回完整 `ReconciliationReport` |
| `/r5` 工作区只读对账面板 | 期间选择 → 来源行 → 分摊结果 → 未解释差额与定位 |
| 金额权威 | **只渲染后端报告**，前端不重算任何金额 |
| 未知语义 | `PARTIAL/UNKNOWN` 显式展示；`null` 显示为 `UNKNOWN（不按 0 计）`，不显示为 0 |
| 空态/错误态 | 空期间、无已提交数据、`REPORT_TOO_LARGE`、权限/会话错误均有显式文案 |
| 不做 | M1 工作台页面、B04 预览、无关组件；任何写操作；导出；分页（按上限拒绝，见 §4） |

## 2. 后端只读端点

- 路由（`backend/src/commerceops/entrypoints/r5_http.py`）：
  `GET /api/v5/r5/ledger/reconciliation?shop_key=<key>&period_from=YYYY-MM-DD&period_to=YYYY-MM-DD`
- 响应：既有 `r5-action-v1` 信封，`reconciliation` 字段为
  `ReconciliationReport.model_dump(mode="json")`，`server_time` 取数据库时钟。
- 参数校验：三个参数缺一或日期不能按 ISO 解析、`period_from > period_to` → `INVALID_REQUEST`（422）。
- 身份/店铺边界与既有 r5 端点一致：会话 Cookie → `request.state.r5_actor`；
  `_agent_shop` 按 organization + `external_shop_key` + `adapter_kind='mock'` 查店铺，
  不存在 404 `RESOURCE_NOT_FOUND`，存在但当前角色无 `operator/approver` 授权 403 `ACCESS_DENIED`；
  无会话 401 `SESSION_INVALID`。GET 只读，不要求 CSRF。
- 读模型：`R5LedgerStore.settlement_lines(shop_id)` 新增，读取
  `business.r5_settlement_rows JOIN r5_import_jobs ON state='COMMITTED'`；
  与 `cost_records` / `shipments` 读回及修复批 2 的确认侧过滤保持一致。
  之后调用未改动的 `compute.reconcile(...)` 组装报告。
- 错误映射：`_rejected` 增加捕获 `contracts.LedgerRejected`，因此 `compute.reconcile`
  的规模预检 `REPORT_TOO_LARGE` 映射为 422（`SAFE_MESSAGES` 给出中文提示），
  不再以 pydantic `ValidationError` 冒泡为 503。`reconcile` 在调用 `contribution()` **之前**
  预检不可分摊批次数与“收入/批次”已知 SKU 行数；`ProfitContribution` 的嵌套上限
  （`unknown_components`≤500、`cost_basis_refs`≤1000、`conflicts`≤500）只有在构造时才能
  精确计数，`reconcile` 仅把 pydantic 的 `too_long` 校验错误映射为 `REPORT_TOO_LARGE`，
  其余校验错误保持原样（仍为 503），避免把合同缺陷误报成规模超限。
- 只读性：端点不打开确认事务、不写台账/回执/审计表；`HEADERS` 保持 `no-store`。

## 3. 前端页面

新增 `frontend/components/v4/r5-reconciliation.tsx`（`R5ReconciliationPanel`），
挂载在 `/r5` 工作区左列「回执/查单」面板之后：

- `frontend/lib/r5-reconciliation.mjs`：严格的报告校验与展示工具（无 React 依赖，可被
  `node --test` 直接加载）。逐字段精确键集合、金额正则与后端 `AMOUNT_PATTERN` 相同、
  locator 词表与后端 `LOCATOR_PATTERN` 相同、SKU/店铺键/日期模式、全部规模上限与后端常量一致；
  未知键、重复行、重复 source locator、被篡改的金额/状态/定位一律 fail closed。
- `frontend/lib/r5-types.ts`：追加 `R5Reconciliation*` 类型与空表单常量。
- `frontend/lib/r5-client.ts`：新增只读方法 `reconciliation(input)`；GET，携带会话 Cookie，
  `Content-Type` 非 JSON、信封不符、报告不符合同均抛 `INVALID_RESPONSE`，不半渲染。
- `frontend/components/v4/r5-reconciliation.tsx`：表单先做客户端预检（与服务端同规则），
  失败显示 `REPORT_TOO_LARGE` 等显式文案、trace 与错误码；成功后：
  - 报告状态徽标（`COMPLETE / PARTIAL / UNKNOWN` + 中文标签）；
  - 贡献摘要逐项直接取 `report.contribution`，`null` 一律 `UNKNOWN（不按 0 计）`；
  - 报告级未解释差额 locator 列表；每 SKU 行的 KF 金额、本行未解释差额与来源行
    （component / amount / basis / locator）；
  - 不可分摊批次单列（shipment、mode、原因、金额、locator、涉及 SKU），并注明
    “金额未摊入任何 SKU”；
  - 空态明确“不表示 0 成本”；页脚注明本页不提供确认、纠正或任何写操作。
- 接线：`r5-workspace.tsx` 增加 `origin` 属性并渲染面板；`r5-app.tsx` 传入 `origin`。
  未修改 M1 工作台既有页面、B04 预览或无关组件。

## 4. 契约与规模上限对齐

前端常量 `R5_RECONCILIATION_LIMITS` 与后端一致：

| 项 | 上限 |
|---|---|
| `rows` | 500 |
| 每行 `sources` | 1000 |
| 每行 `unexplained` | 100 |
| `unallocated` | 100 |
| 报告级 `unexplained` | 500 |
| `ProfitContribution.unknown_components` | 500 |
| `ProfitContribution.cost_basis_refs` | 1000 |
| `ProfitContribution.conflicts` | 500 |

超限由后端 `compute.reconcile` 拒绝为 `REPORT_TOO_LARGE`（422）：`rows`/`unallocated` 在
`contribution()` 之前预检，其余（含 `ProfitContribution` 嵌套上限）在构造时精确计数。
典型案例：多份 ≤500 行的已提交结算累积出 1001 条 commission 引用、或 501 个无成本 SKU，
均返回 `REPORT_TOO_LARGE` 而非 503（离线单测与真实 HTTP 路由均有覆盖）。
前端对成功响应再次执行同值上限校验，防止未来后端放宽时页面静默接受超限报告。分页仍不作为
本包范围：需要更大期间时由用户缩小期间或分批查询（显式错误文案）。

## 5. 测试与证据

实际命令与结果（2026-12-06，本 worktree）：

| 检查 | 命令 | 结果 |
|---|---|---|
| Node 契约测试 | `.tools/node/bin/node --test frontend/v41-tests/r5-reconciliation.test.mjs` | **7 passed / 0 failed**（68.8ms） |
| 工具链 | `npm run check:toolchain`（Node 24.21.0 / npm 11.19.0） | `Node 24.21.0: project toolchain verified` |
| TypeScript | `npm run typecheck` | 通过（首轮 2 处 TS2345：`validateReconciliationInput` 缺少判别类型；补 JSDoc 返回类型后通过） |
| 构建 | `npm run build` | `Compiled successfully`；`/r5/[[...path]]` 正常产出 |
| 后端 HTTP 集成 | `uv run --frozen python -m pytest tests/r5/actions/test_reconciliation_http_pg.py -q` | **5 passed**（11.58s；覆盖 COMMITTED 读回、非法期间 422、未授权 403/未知 404、无会话 401、`REPORT_TOO_LARGE`→422） |
| R5 离线 | `uv run --frozen python -m pytest tests/r5 -m offline -q` | **320 passed, 66 deselected**（修复批 3 后为 324，见 `A6_ACCEPTANCE.md`） |
| Ruff | `uv run --frozen ruff check .` / `ruff format --check .` | `All checks passed!` / `1073 files already formatted` |
| mypy | `uv run --frozen mypy` | 通过（strict，files=backend/src + migrations + scripts + tests） |

Node 契约测试覆盖：合法报告接受；未知键/非法状态/非法金额拒绝；重复行、重复 source locator、
不合词表 locator、不可分摊 locator 与 shipment 不匹配拒绝；500/501 行、100/101 行未解释、
500/501 报告未解释上限；表单预检（小写店铺键、日期、起止顺序）；查询串编码；
`null → UNKNOWN（不按 0 计）`；`REPORT_TOO_LARGE` 文案。

未运行项（边界）：浏览器级 Playwright e2e 未运行（需要安装浏览器并启动 API/Web 服务）；
本包以 Node 契约测试 + typecheck + build 作为 Web/contract 证据，组件行为未做真实浏览器点击验证。

## 6. 遗留问题与建议

已记录、本包不处理：

- P3-1：`supersede` 布尔未绑定摘要，评估见 A6d。
- P3-4：金标 canonical SHA 写入 manifest，A6d 做。
- P3-1：`supersede` 不绑定预览摘要的评估结论见 `docs/r5/A6B_DESIGN.md` §2；本对账页只读，
  不发送 `supersede`，也不存在从本页触发确认/纠正的入口。
- P3-4：金标 canonical SHA 已固定于 `scripts/r5_golden.RECONCILIATION_REPORT_SHA256` 并写入
  `tests/fixtures/r5/manifest.json`，`scripts.r5_golden verify` 校验 manifest 未被改写；
  实现与金标的比对由固定种子测试完成（A6d）。
- P3-5：行键退役边界（只追加版本，不删除旧键）。
- P3-3（记录，不处理）：对账端点分三次连接读取 settlement/cost/shipment（`settlement_lines`、
  `cost_records`、`shipments`），不是同一数据库快照，过滤与组装在内存完成；当前只读且各读取
  独立提交，未引入跨表快照事务，记录为已知边界。
- P3-4（记录，不处理）：前端 `SHOP_KEY`/`SKU_KEY` 正则按两段键（`shop/sku`）校验，与后端当前
  合同一致；若后端未来允许更多段，前端校验需同步更新。
- P3-5 日期格式（记录，不处理）：前端仅按 `YYYY-MM-DD` 形状预检，日历合法性由服务端
  `date.fromisoformat` 最终校验（非法日期服务端 422 `INVALID_REQUEST`）。
- P3-6：预览看不到跨 job 配额（UX 记录）。
- 对账端点一次性返回整份报告，无分页/流式；期间过大时依赖 `REPORT_TOO_LARGE`
  提示缩小期间。若后续需要大期间导出，另立写读分离的导出任务，不在只读端点内做。

## 7. 文件清单

新增：

- `frontend/lib/r5-reconciliation.mjs`
- `frontend/components/v4/r5-reconciliation.tsx`
- `frontend/v41-tests/r5-reconciliation.test.mjs`
- `tests/r5/actions/test_reconciliation_http_pg.py`
- `docs/r5/A6C_DESIGN.md`

修改：

- `backend/src/commerceops/application/r5/store.py`（`settlement_lines` 读模型）
- `backend/src/commerceops/entrypoints/r5_http.py`（GET 路由、`REPORT_TOO_LARGE` 映射、`LedgerRejected` 捕获）
- `frontend/lib/r5-types.ts`、`frontend/lib/r5-client.ts`
- `frontend/components/v4/r5-workspace.tsx`、`frontend/components/v4/r5-app.tsx`（传入 origin 并挂载面板）
