# R5 A6b 设计与证据：四种分摊、对账链与历史修正

**分支**：`claude/r5-a6-import-ledger-recon-a138fe`（独立 worktree）
**基线**：`main = 35e3fba`（tag `r5-amin-20261203`）；接续 A6a 与其修复批 `ae31765`。
**授权**：A6 施工授权（2026-12-05）+ 独立审查修复批指示；本文件只覆盖 **A6b**。
**迁移**：仍只有 `0028_r5_cost_freight_recon`（A6a 已建）；A6b 未新增迁移、未改写 ≤0027。

---

## 1. 范围

| 能力 | 本包 |
|---|---|
| 四种分摊 | `quantity / billed_weight / billed_volume / value`，由导入文件 `allocation_basis` 列**显式声明**，不推断 |
| 对账链 | `sources → allocated → contribution`：每个 SKU 行带可定位 source locator，未解释差额可定位，未知量保持 `None` |
| 历史修正 | `ConfirmLedgerImport.supersede=True` 的显式 versioned confirm（成本与头程行级追加新版本） |
| 不可分摊 | 全零分母批次按 shipment 单行解释，不计入任何 SKU 的 0 成本 |
| 不做 | A6c 前端、A6d 证据包；不新增迁移/表；真实平台/模型/Secret/旧库 |

## 2. 历史修正（versioned confirm）

- 合同：`ConfirmLedgerImport.supersede: bool = False`。新错误码 `SUPERSEDE_UNSUPPORTED`。
- 预览：`preview_sku_cost(..., supersede=True)` / `preview_freight_batch(..., supersede=True)`
  对已存在行键不再报 `COST_KEY_EXISTS` / `FREIGHT_LINE_EXISTS`；默认（False）行为不变。
  幂等摘要含 `supersede` 影响下的 issue 集合，纠正候选与原候选摘要不同。
- 确认：确认事务内对候选行键取**每个键的最新版本**（`DISTINCT ON ... ORDER BY version DESC`），
  新行写 `version = 最新版本 + 1`、`supersedes_job_id = 最新版本所在 job`；不存在的键仍写
  `version=1 / supersedes_job_id=NULL`。同一文件可混合“新键 + 纠正键”。
- 旧版本行原样保留（0028 守卫禁止 UPDATE/DELETE）；旧 job 状态保持 `COMMITTED`，版本链在行级
  追溯，不把整个 job 标成 `SUPERSEDED`（一个 job 可能只有部分键被纠正）。
- 读回 `cost_records` / `shipments` 取每键最新版本，因此纠正后核算自动使用新版本。
- 并发：两个并发纠正都读到版本 N 时，`UNIQUE(shop_id, key, version)` 使后到者整体回滚为
  `LEDGER_CONFLICT`，重试后读到 N+1 再写 N+2；不会产生分叉版本。确认侧的版本、配额计数与批次
  签名查询都 join `r5_import_jobs.state='COMMITTED'`，与读回过滤对齐。
- **P3-1 评估：`supersede` 不绑定预览摘要（2026-12-10，明确不绑定）**。现状：预览摘要是
  `facts_hash(shop_key / file_digest / mapping / headers / row_count / issues / lines)`；
  `supersede` 只影响“既有键是否计入 issues”，标志本身不在摘要中。因此当预览时没有既有键，
  `supersede=False` 与 `True` 的摘要相同；若预览后、确认前其他 job 提交了同键，确认时翻转
  `supersede=True` 可为该键追加版本，而预览材料未披露“纠正”意图。不绑定的理由：①确认事务仍
  重放全部不变量（job digest、文件防重、批次签名、100 SKU 上限），supersede 只放宽“键必须
  不存在”；②写入是不可变新版本，旧版本保留且可引用，读回取最新版本，失败仍有 `LEDGER_CONFLICT`
  兜底；③A6c 对账页只读，当前没有任何 UI/审批流暴露 supersede，只有直接 API 调用者可构造；
  ④绑定需把 `supersede` 加入预览合同与摘要材料并改确认侧合同，超出修复批与 A6d 范围。残余风险
  是跨预览-确认窗口的意图未披露（TOCTOU），不是静默改写。**触发条件**：任何操作员 UI 或审批流
  开始暴露 supersede 前，必须把 `supersede: bool` 加入预览合同与摘要材料，并由确认侧要求
  `command.supersede == preview.supersede`，届时按新合同评审。
- 边界：
  - `settlement_transactions` 不支持 supersede → `SUPERSEDE_UNSUPPORTED`（结算行是流水事实，无版本语义）。
  - 头程**批次头字段**（currency/freight_total/allocation_basis/occurred_at）参与跨 job 一致性预检；
    纠正只允许行级字段（quantity/weight/volume/value）。改批次头必须换新 `shipment_id`，
    否则确认报 `LEDGER_CONFLICT`（0028 延迟触发器仍是最终兜底）。
  - 同一 `request_key` 重放仍返回原回执；对已 `COMMITTED` job 用新请求键再确认 → `NOT_CONFIRMABLE`。

## 3. 四种分摊模式

- 导入列 `allocation_basis` 必填且只接受四个值；空值/未知值/拼写错误报 `INVALID_MODE`，
  预览 INVALID，不落入默认模式（`test_blank_allocation_mode_is_rejected_not_inferred`）。
- `group_shipments` 把同一批次的行组装为 `ShipmentRecord(mode=allocation_basis, ...)`；
  同批次该列不一致仍是 `SHIPMENT_CONFLICT`。
- `compute.allocate_freight` 按模式取权重：数量 `quantity`、重量 `weight_kg`、体积 `volume_m3`、
  货值 `goods_value`；整数最小单位（1e-5）最大余数法分配，`residual="0"`，
  `sum(allocations) == freight_total` 由 `FreightAllocation.balanced` 校验。
- 全零分母（所选模式权重合计为 0）抛 `ALLOCATION_DENOMINATOR`；对账层按 shipment 单行解释。

## 4. 对账链（`compute.reconcile`）

新合同（`contracts.py`）：

- `ReconciliationSource`：`component ∈ {net_sales, marketplace_fees, cogs, inbound_freight}`、
  `amount`、`basis`、`locator`。
- `ReconciliationRow`：按 SKU 的四分量（未知为 `None`）、`contribution`、排序去重的
  `sources` 与 `unexplained`；`state ∈ {COMPLETE, PARTIAL, UNKNOWN}`。
  行级校验：COMPLETE ⇒ 四分量齐全、`contribution = net − fees − cogs − freight`、无 unexplained；
  PARTIAL/UNKNOWN ⇒ `contribution=None` 且 unexplained 非空；PARTIAL 必须有收入；
  UNKNOWN 必须无收入。
- `ReconciliationUnallocated`：`shipment_id / mode / reason=ALLOCATION_DENOMINATOR / sku_keys /
  amount / currency / occurred_at / locator`，每个不可分摊批次**一行**。
- `ReconciliationReport`：`rows / unallocated / unexplained / contribution`（完整
  `ProfitContribution`）+ `state`。校验：行按 SKU 唯一有序、`unexplained` 恰为行级与
  批次级 locator 的并集；COMPLETE ⇔ contribution COMPLETE 且无批次阻塞且所有行 COMPLETE；
  COMPLETE 时逐分量与 `contribution` 对账相等；UNKNOWN 时 freight 必须整体未知。

- 报告规模上限一律以领域码 `REPORT_TOO_LARGE` 拒绝，不冒泡 pydantic `ValidationError`：
  每行 `sources` ≤1000、每行 `unexplained` ≤100、`rows` ≤500、`unallocated` ≤100、报告级
  `unexplained` ≤500；`rows`/`unallocated` 在调用 `contribution()` **之前**预检，
  `ProfitContribution` 的嵌套上限（`unknown_components`≤500、`cost_basis_refs`≤1000、
  `conflicts`≤500）在构造时精确计数，`reconcile` 只把 `too_long` 型校验错误映射为
  `REPORT_TOO_LARGE`，其余校验错误保持原样。边界 100/101、500/501、1000/1001 与
  “1001 条累积 fee 引用 / 501 个无成本 SKU”均有测试。

locator 词表（模式 `^(revenue|fee|cogs|cost|freight|allocated|unallocated):...$`）：

| 来源 | locator |
|---|---|
| 收入行 | `revenue:<transaction_id>:<fee_code>` |
| 平台费行 | `fee:<transaction_id>:<fee_code>` |
| 成本行（导入） | `cost:imported_synthetic:<job_id 或 file_digest>:<row>` |
| 成本行（参考费率） | `cost:reference_rate:<reference_id>:<from>:<to>` |
| 成本行（人工） | `cost:manual:<reference_id>` |
| 头程分摊 | `freight:<shipment_id>:<sku_key>` |
| 不可分摊批次 | `unallocated:<shipment_id>` |
| 缺成本 | `cogs:<sku_key>`（与 `unknown_components` 同词表） |

`contribution` 扩展：新增 `unallocated_shipments: Sequence[str] = ()`。有不可分摊批次在期间内时，
`inbound_freight` 进入 `unknown_components`、`inbound_freight_allocated=None`、
`known_subtotal` 整项剔除 freight、`contribution=None`、`completeness="PARTIAL"`。
无该参数时行为与 A6a 完全一致。

对账语义：

- 有收入 SKU：net/fees 已知；成本解析失败（含 `EQUAL_PRIORITY` 等）⇒ cogs `None`、
  unexplained 含 `cogs:<sku>`；其 SKU 所在批次不可分摊 ⇒ freight `None`、unexplained 含
  `unallocated:<shipment>`。
- 有分摊但无收入 SKU（跨期或未售）：整行 UNKNOWN，收入/成本/贡献为 `None`，
  所有 source locator 进 unexplained；`UNKNOWN` 不当 0。
- 期间外的批次不参与报告（含不可分摊批次），避免把其他期间的问题带入本期。
- 报告 COMPLETE 时逐分量与 `contribution` 相等；非 COMPLETE 时已知行仍给出可核对金额，
  但不强求行合计等于 `known_subtotal`（未知分量按整项剔除的既有语义）。

## 5. 测试与实际结果（本机，2026-12-05；修复批 2 行于 2026-12-06 更新）

自有 PG：容器 `r5a6-20261205-pg`（PostgreSQL 17），`127.0.0.1:55442`，卷
`r5a6-20261205-pgdata`；每例新建/删除 `r5_a6_<hex>` 数据库。

| 命令 | 结果 |
|---|---|
| `uv run --frozen python -m pytest tests/r5 -m offline -q` | 320 passed / 61 deselected |
| `COMMERCEOPS_DB_*=<owned> pytest tests/r5 -m integration -q` | 61 passed / 320 deselected（147.45s） |
| `pytest tests/r5/backend/test_import_ledger_pg.py -m integration -q` | 15 passed（含成本 supersede/结算拒绝 supersede/头程行级 supersede+头改动拒绝/读回对账/100 存量键上纠正 1 键/并发 supersede 无分叉） |
| `pytest tests/r5/backend/test_reconciliation.py -m offline -q` | 17 passed（四模式参数化、全零分母单行、无收入 UNKNOWN、期间外批次、固定种子双跑哈希、行/报告诚实性负例、shop-a 缺成本解释、规模上限 100/101·500/501·1000/1001 负例） |
| `pytest tests/r5/backend/test_freight_import.py -m offline -q` | 17 passed（四模式导入→分组→分摊、空模式拒绝、既有键 supersede 预览） |
| `uv run --frozen ruff check .` / `ruff format --check .` | 通过 / 1072 files formatted |
| `uv run --frozen mypy` | Success（691 files） |
| P3/P4/P5 簿记 pin 套件（owned ambient 0028：read_reply/first_create/history/f02/m2_backup/test_postgres） | 74 passed（515.60s） |

A6d/修复批 3 最终 head 复跑（2026-12-10）：R5 offline **324 passed / 67 deselected（2.03s）**、
R5 integration **67 passed / 324 deselected（161.43s）**；Gate 映射与负例矩阵见
`docs/r5/A6_ACCEPTANCE.md`。
| 全量 `pytest -m offline`（修复批 2 之后） | 5053 passed / 18 failed / 837 deselected（1450.50s）。18 例均为环境项：套件运行期间 `frontend/node_modules` 尚不存在（`npm ci` 在套件运行期间完成），17 例 e2e 因此失败；安装完成后重跑四个受影响文件 **164 passed**。余 1 例 `test_midnight_fallback_uses_first_midnight_not_current_fold` 为 Havana/tzdata 本机既有失败（`fold 0 ≠ 1`），与 A6a/A6b 基线一致，不归因本包 |
| `python -m scripts.r5_golden verify --out tests/fixtures/r5` | 通过（未改金标与 manifest） |
| `python -m scripts.scan_secrets` | blocking_findings=0（reviewed 误报 2172 保持既有分类） |

固定种子金标：`test_fixed_seed_two_runs_give_identical_hashes` 用 `scripts.r5_golden.Lcg(51001)`
洗牌 lines/costs/shipments 两次，报告对象相等且 `canonical_bytes` SHA-256 一致；该测试只证明
“同输入同输出”，期望金额由用例手写，不由被测代码反算。

## 6. 未完成 / 边界

- A6c 已实现（`docs/r5/A6C_DESIGN.md`）；A6d Gate 证据包未实现。
- 结算流水不提供版本纠正；如未来需要，必须以独立设计新增（本包显式拒绝）。
- 头程批次头字段修正需要新 `shipment_id`；同一批次内“拆行/合行”的纠正未提供专门工具。
- 对账规模上限：每行 sources ≤1000 / 每行 unexplained ≤100 / rows ≤500 / unallocated ≤100 /
  报告 unexplained ≤500；超出抛 `REPORT_TOO_LARGE`，需要缩小期间或分批查询。
- 未 push、未开 PR、未触发 CI、未合并 main；无真实平台/模型/Secret/旧库访问。
