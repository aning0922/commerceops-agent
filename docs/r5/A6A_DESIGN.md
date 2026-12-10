# R5 A6a 设计与证据：SKU 成本与头程批次导入

**分支**：`claude/r5-a6-import-ledger-recon-a138fe`（独立 worktree）
**基线**：`main = 35e3fba`（tag `r5-amin-20261203`）
**授权**：A6 施工授权（2026-12-05，已签署）；本文件只覆盖 **A6a**。
**迁移**：`0028_r5_cost_freight_recon`（唯一新增；head 由 `0027_r5_actions` 前进到 0028；未改写 ≤0027）。

---

## 1. 范围

| 能力 | 本包 |
|---|---|
| 导入种类 | `settlement_transactions`（既有）、`sku_cost`（新）、`freight_batch`（新） |
| 流程 | 统一 `preview → confirm → 回执`；每类独立 digest、请求键幂等、文件级与行级防重 |
| 来源 | 逐项 `provenance ∈ {imported, reference, manual}`（D-Q03），缺成本时贡献为 `PARTIAL` |
| 复用 | `CostBasis` / `CostRecord` / `FreightLine` / `ShipmentRecord` / `FreightAllocation` / `ProfitContribution` 与 `compute.py` |
| 不做 | A6b 四种分摊/对账计算、A6c 前端、A6d 证据包；真实平台/模型/Secret/旧库 |

## 2. 合同扩展（`application/r5/contracts.py`）

- `ImportKind = settlement_transactions | sku_cost | freight_batch`。
- `Provenance = imported | reference | manual`；`FreightProvenance = imported | manual`
  （D-Q03 允许的头程来源只有“合成批次文件”，参考费率不适用于头程；文件内声明 `reference`
  会被拒绝为 `INVALID_PROVENANCE`）。
- **provenance → basis 映射**（固定）：
  | provenance | basis | `CostSourceRef.kind` |
  |---|---|---|
  | `imported` | `imported_synthetic` | `imported_synthetic`（job/file/row 绑定） |
  | `reference` | `reference_rate` | `reference_rate`（reference_id/source_url/retrieved_at/生效期/policy_version） |
  | `manual` | `manual`（新增 Basis 值） | `manual`（reference_id + retrieved_at） |
- `manual` 是 A6a 对 D-Q03 词表的增量：人工录入成本必须与导入实绩、参考费率区分，不能借用
  `synthetic`（该值在既有合同里要求 golden fixture 身份，语义不符）。`compute.TIER` 将 `manual`
  与 `imported_synthetic/synthetic` 置于同层（人工实绩与导入实绩同权），同层多值不同金额仍是
  显式 `EQUAL_PRIORITY` 冲突 → `PARTIAL`，不静默取值。Agent 侧 `BASIS_TO_SOURCE` 映射
  `manual → internal_runtime`（合法的既有 `ProvenanceKind`）。
- **`CostRecord.basis` 有意收窄**为 `CostRecordBasis = imported_synthetic | reference_rate | manual`
  （原为全部 `Basis`）。调用方核查：仓内 `CostRecord` 生产者只有 ledger store 读回与 golden/测试
  夹具，均只产出这三个值（fixtures 的 costs CSV 也仅 `imported_synthetic`/`reference_rate`），
  无 `synthetic`/`allocated` 生产者；收窄使台账行不可能冒用 `synthetic`（该值要求 golden
  fixture 身份）或 `allocated`（分摊派生值）。若未来出现合法生产者，需连同来源绑定一起扩回。
- 新预览合同：`SkuCostPreview`、`FreightBatchPreview`；`SettlementPreview` 仅新增带默认值的
  `kind` 字段（旧 canonical preview 仍可解析，settlement digest 材料未变）。
- 新预览 issue 码：成本 `INVALID_PROVENANCE/INVALID_DATE/EFFECTIVE_WINDOW_*/REFERENCE_FIELDS_MISSING/
  MANUAL_FIELDS_MISSING/HISTORICAL_WINDOW_FORBIDDEN/DUPLICATE_COST_KEY/COST_KEY_EXISTS`；
  头程 `INVALID_SHIPMENT_ID/INVALID_MODE/SHIPMENT_CONFLICT/DUPLICATE_FREIGHT_LINE/FREIGHT_LINE_EXISTS` 等。
- `LedgerIssueCode` 新增 `KIND_MISMATCH` 与 `SHIPMENT_TOO_LARGE`；确认策略复用
  `DUPLICATE_LEDGER_ROW` / `LEDGER_CONFLICT`。两个“kind”错误码语义不同：
  - `IDEMPOTENCY_CONFLICT`：`save_preview` 复用同一 `(shop_id, request_key)` 但 `job_digest`
    或 `kind` 与既有 job 不同（同请求键异内容/换 kind 的实际返回码）；
  - `KIND_MISMATCH`：仅用于确认时 DB 行 `kind` 与 canonical preview 的 `kind` 不符（篡改/未知
    kind 行），或行 kind 不在三类之内。

## 3. 导入语义（`application/r5/ledger.py`）

- 复用 `v41.imports.parse_file`（2 MB / 500 行 / 24 列 / 拒绝公式与外部引用）与既有
  `_canonical_amount`、`_timestamp`、危险前缀检查。
- `sku_cost` 列：`sku, unit_cost, currency, provenance` 必填；`effective_from/effective_to,
  reference_id, source_url, retrieved_at, policy_version` 可选映射。规则：
  - SKU 必须店内可解析（跨店/未知拒绝）；币种必须等于登记币种；金额非负且 ≤5 位小数
    （超过 5 位在入库前拒绝，避免 `numeric(25,5)` 静默舍入）。
  - `imported`/`manual` 禁止生效期（`HISTORICAL_WINDOW_FORBIDDEN`，与 `CostRecord` 一致）；
    `reference` 必须带完整生效期与出处字段。
  - 行级幂等键 `cost_key = sku_key|basis|effective_from|effective_to`（导入/人工无窗口；
    参考费率按窗口分版本）。文件内重复 `DUPLICATE_COST_KEY`；与已入账重复 `COST_KEY_EXISTS`。
- `freight_batch` 列：`shipment_id, sku, quantity, weight_kg, volume_m3, goods_value,
  freight_total, currency, occurred_at, allocation_basis, provenance` 必填。
  - 同一 `shipment_id` 的 `currency/freight_total/allocation_basis/occurred_at` 在文件内
    与跨任务都必须一致（`SHIPMENT_CONFLICT` / `LEDGER_CONFLICT`）。
  - 行级幂等键 `freight_key = shipment_id|sku_key`；文件内/已入账重复分别
    `DUPLICATE_FREIGHT_LINE` / `FREIGHT_LINE_EXISTS`。
- 每类预览的 `job_digest` 材料各自包含 `kind`、`import_schema_version`（`r5-cost-1` /
  `r5-freight-1`）与映射/表头/行/问题；settlement 材料保持不变以兼容旧任务。
- 确认策略：`confirm_cost_policy` / `confirm_freight_policy` 与既有 `confirm_policy` 共用
  状态/摘要/期限/重复文件检查，再做本类行键重复与重叠检查。
- 并发：`store.py` 的 `_confirm_freight` 在跨任务批次一致性预检前，按
  `r5-freight:<shop>:<shipment>` 获取 `pg_advisory_xact_lock`（与仓库既有 advisory lock 用法一致），
  使同一批次的并发确认串行；否则两个不同 SKU 的追加导入可能各自通过预检。延迟触发器仍是最终兜底。
- 单 shipment 有效不同 SKU 数上限 100（`ledger.MAX_SHIPMENT_SKUS`），与
  `ShipmentRecord.lines` / `FreightAllocation.allocations` 的 100 行上限对齐：预览阶段超限报
  `SHIPMENT_TOO_LARGE`，确认阶段（跨 job 累计，只计新增 key）拒绝 `SHIPMENT_TOO_LARGE`，
  `group_shipments` 对坏 DB 状态抛同一领域错误而不是 pydantic `ValidationError`。

## 4. 持久化（`application/r5/store.py` + 0028）

- `r5_import_jobs.kind` 的 CHECK 扩展为三类；job/receipt 表结构不变，回执仍按
  `(shop_id, request_key)` 幂等，`(shop_id, file_digest) WHERE state='COMMITTED'` 阻断同文件二次入账。
- 新表：
  - `business.r5_sku_costs`：`job_id,row_number,organization_id,shop_id,sku,sku_key,unit_cost,
    currency,provenance,basis,cost_key,effective_from,effective_to,version,supersedes_job_id,
    source_ref`；`UNIQUE(shop_id,cost_key,version)`。
  - `business.r5_freight_lines`：`... shipment_id,quantity,weight_kg,volume_m3,goods_value,
    freight_total,currency,allocation_basis,provenance,occurred_at,freight_key,version,
    supersedes_job_id,source_ref`；`UNIQUE(shop_id,freight_key,version)`。
  - `version/supersedes_job_id` 为 A6b 的历史修正预留：新版本插入新行（version+1，指向旧版本
    所在 job），旧版本原样保留；本包只写 version=1。
- 守卫（0028，沿用 0027 风格，不触碰历史迁移）：
  - `r5_cost_guard` / `r5_freight_guard`：行不可 UPDATE/DELETE；`source_ref.kind/job_id/
    file_digest/row` 必须与导入 job 一致；reference/manual 必须带各自的出处字段。
  - `r5_freight_batch_commit_guard`（延迟约束触发器）：同批同 shipment 的
    `currency/freight_total/allocation_basis/occurred_at` 必须一致，且与既有行一致。
  - `r5_receipt_commit_guard` 改为按 `job.kind` 统计对应行表；settlement 分支语义逐字保留。
  - `commerceops_app` 仅 `SELECT, INSERT` 两张新表；无 UPDATE/DELETE/TRUNCATE。
  - `entrypoints.database.grant_runtime` 同步条件授权（legacy revision 下安全跳过）。
- 读回：`R5LedgerStore.cost_records(shop_id)` 取每个 `cost_key` 的最新版本为 `CostRecord`；
  `shipments(shop_id)` 取每条 freight_key 最新版本并按 shipment 分组为 `ShipmentRecord`，
  可直接交给既有 `compute.allocate_freight` / `compute.contribution`。

## 5. 与既有版本的簿记同步

新增迁移使下列“当前 head/表集合”断言从 0027 前进到 0028（只改版本簿记，不改业务断言）：
`infrastructure/v41_security.py`、`infrastructure/v4_demo_seed.py`、`entrypoints/database.py`
（grant）、`tests/test_p4_read_reply_pg.py`、`tests/test_p4_first_create_negatives_pg.py`、
`tests/test_p4_history_pg.py`、`tests/test_p4_f02_pg.py`、`tests/test_p5_m2_backup_pg.py`、
`tests/test_postgres.py`、`tests/v41/backend/gc_fixture.py`、`tests/test_p4_migration_diagnostic.py`
（新增 `0028_` 到 d97 固定闭包排除元组，沿用 0026/0027 的逐迁移维护方式）。0028 的两张新表同时进入
`test_p4_first_create_negatives_pg` / `test_p4_history_pg` 的精确表差集与“新表为空”断言，
以及 diagnostic 假仓库的 snapshot 列表；这些仍是簿记同步，业务断言未改。

## 6. 测试与实际结果（本机，2026-12-05）

自有 PG：容器 `r5a6-20261205-pg`（镜像 `commerceops-m3-pgvector:8ee1df0-v1`，PostgreSQL 17），
`127.0.0.1:55442`，卷 `r5a6-20261205-pgdata`；测试每次新建/删除 `r5_a6_<hex>` 数据库。

| 命令 | 结果 |
|---|---|
| `uv run --frozen python -m pytest tests/r5 -m offline -q` | 294 passed / 54 deselected |
| `COMMERCEOPS_DB_*=<owned> pytest tests/r5 -m integration -q` | 54 passed / 294 deselected（143.05s，含新增 8 例） |
| `pytest tests/r5/backend/test_import_ledger_pg.py -m integration -q` | 8 passed（新增：成本两类流程/幂等/重叠键/跨类请求键/头程分组/同批冲突/ACL+来源绑定） |
| `pytest tests/test_postgres.py::test_revision_and_schema -q` | 1 passed（head=0028、业务表集合含两张新表） |
| P3/P4/P5 簿记 pin 套件（owned ambient 0028：read_reply/first_create/history/f02/m2_backup/test_postgres） | 74 passed（536.66s；首轮 1 例因表差集失败，修复后整组复跑 74/74） |
| `pytest tests/test_p4_migration_diagnostic.py -q` | 33 passed（假仓库同步 0028 两张表后） |
| `pytest tests/test_m3_scan_compat.py -q`（须先 `python -m scripts.bootstrap_tools`） | 108 passed（306.55s） |
| `uv run --frozen ruff check .` / `ruff format --check .` | 通过 / 1070 files formatted |
| `uv run --frozen mypy` | Success（690 files） |
| `python -m scripts.r5_golden verify --out tests/fixtures/r5` | 通过（新增 imports 夹具不在既有 manifest 内，manifest 未变） |
| `python -m scripts.scan_secrets` | blocking_findings=0 |
| 全量 `pytest -m offline`（首轮） | 4811 passed / 226 failed / 8 errors；失败全部定位：196 例为 `.tools` 未 bootstrap 的扫描器用例、~23 例为 Node/browser e2e 工具链缺失、1 例为 Havana/tzdata 本机既有失败（前包已记录）、6 例为本包 diagnostic 假件未补 0028（已修复，33 passed） |
| 全量 `pytest -m offline`（修复后复跑） | 5027 passed / 18 failed / 830 deselected（1430.18s）；18 例均为环境：17 例 e2e 需 `frontend/node_modules`（`Cannot find module ajv`），1 例为上述 Havana/tzdata 既有失败；扫描器块全部通过 |

新增夹具：`tests/fixtures/r5/imports/shop-a-costs-2026-10.csv`（3 行：imported/reference/manual）、
`shop-a-freight-2026-10.csv`（4 行、2 批次、quantity/billed_weight 两种模式、含 manual 行）。

## 7. 未完成 / 边界

- A6b（四种分摊模式、sources→allocated→contribution 对账链、versioned supersede 历史修正）已在
  后续提交实现，见 `docs/r5/A6B_DESIGN.md`。A6a 原语义保留：不带 `supersede` 的 confirm 对已存在的
  `cost_key`/`freight_key` 一律 `LEDGER_CONFLICT`；带 `supersede=True` 时按版本链追加（0028 预留的
  `version/supersedes_job_id`）。
- A6c（只读对账页）与 A6d（Gate、负例与证据）已实现，分别见 `docs/r5/A6C_DESIGN.md` 和
  `docs/r5/A6_ACCEPTANCE.md`。
- 未 push、未开 PR、未触发 CI、未合并 main；无真实平台/模型/Secret/旧库访问。
- `tests/test_p4_first_create_negatives_pg.py` 的 emit 字段 `new_tables_empty=43` 为 0025 时点
  遗留的硬编码诊断值（0026/0027 也未更新），与本包断言无关，保持原样。
