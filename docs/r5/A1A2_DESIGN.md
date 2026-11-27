# R5 A1 + A2 设计与合同记录

**基线**：`origin/main = bf77e9a20a103791df96d5c8f65dffa4019cfd79`，2026-11-27T04:44:12Z 重查确认未前进。
**分支**：`codex/r5-amin-data-20261127`（worktree `commerceops-agent-r5-a1a2`）。
**授权**：施工授权 A1+A2（签署版 2026-11-27，绑定原件 SHA256 `329d2b4b…0888c0`，已核对相符）。
**范围**：只覆盖 A1 合成金标/商品身份与 A2 最小结算导入/核算 DTO。A3 及以后不在本包。

---

## 1. 白名单与越界说明

修改只落在授权单第 2 节白名单：

| 路径 | 本包用途 |
|---|---|
| `backend/src/commerceops/application/r5/**` | 新增合同、身份、导入、核算与 PG 存储 |
| `backend/migrations/versions/0026_r5_ledger.py` | 确需新表：导入任务/回执/结算行 |
| `tests/r5/**`、`tests/fixtures/r5/**` | 离线与集成测试、固定金标 |
| `scripts/r5_golden.py` | 金标生成/校验 |
| `docs/r5/**` | 本文档 |

未修改：`v41/imports.py`（复用其 `parse_file` 即可，无需窄扩展）、`frontend/**`、
`workflows/**`、`application/replenishment/**`、审批/回执表、`0001–0025` 迁移、
`.github/workflows/**`、锁文件、`.gitleaks.toml`、`AGENTS.md`、`docs/STATUS.md`、CI/Compose。

**经产品 owner 书面授权的唯一白名单外改动**（2026-11-27，回答“授权加一行排除”）：
`tests/test_p4_migration_diagnostic.py` 的 d97 冻结闭包排除元组新增 `"0026_"`。该测试按既有
逐迁移维护方式，把当前迁移文件名集合与冻结快照比对；不加此行时新增 0026 会使离线回归
G-REG 失败（基线 bf77e9a 上该测试通过，差分确认由新增迁移唯一导致）。改动仅一行，不触碰
快照、断言逻辑或其他历史迁移。

分层注意：基建层 `infrastructure/**` 不在白名单，因此 0026 的读写适配器放在
`application/r5/store.py`（使用现有 `infrastructure.database.connect`），仅导入/回执
持久化使用，不含业务规则；业务规则在 `ledger.py`/`compute.py` 纯函数中。

## 2. A1 商品身份（`application/r5/identity.py`）

身份键：`sku_key = "<shop_key>/<sku.casefold()>"`，店铺内唯一、跨店永不合并。

| 场景 | 行为 |
|---|---|
| 同一 (`shop_key`, `listing_id`) 登记同一 SKU 两次 | 构建失败 `DUPLICATE_LISTING` |
| 同一 (`shop_key`, `listing_id`) 对应两个不同 SKU | 允许登记；解析时拒绝 `MAPPING_AMBIGUOUS`，附排序候选 |
| 同一 SKU 名在两个店铺登记 | 两个独立身份，`sku_key` 不同，绝不合并 |
| 请求店铺 A 的 SKU 只存在于店铺 B | 拒绝 `CROSS_SHOP_SKU`，附实际店铺列表 |
| Listing 只登记在别的店铺 | 拒绝 `CROSS_SHOP_LISTING` |
| 同一 `sku_key` 币种不一致 | 构建失败 `CURRENCY_CONFLICT` |

`IdentityRejected` 只携带固定码与可核对候选/店铺，不回显原始文件内容。

## 3. A2 结算导入（`application/r5/ledger.py` + `store.py`）

### 3.1 文件与映射

- 复用 `v41.imports.parse_file` 的受限 CSV/XLSX 解析（2 MB、500 行、24 列、无公式/外部引用）。
- `SettlementColumnMapping`：`transaction_id, sku, fee_code, amount, currency, occurred_at`
  必填，`quantity` 可选；列名重复拒绝。
- `fee_code ∈ {sale, refund, commission, fulfillment}`；`sale/refund` 必须带非零数量，
  `refund` 数量与金额必须为负；费用行数量必须为 0。
- 金额为最多 5 位小数的十进制字符串，禁止 float；币种必须等于该 SKU 的登记币种。
- 每行必须能通过身份解析（`UNKNOWN_SKU` / `CROSS_SHOP_SKU`），否则整份预览 `INVALID`。
- 行级幂等键：`(shop_id, transaction_id, fee_code)`；文件内重复直接拒绝
  `DUPLICATE_LEDGER_KEY`，与已入账数据重复拒绝 `LEDGER_KEY_EXISTS`。预览即报，确认时复核。

### 3.2 预览 → 确认 → 回执（`store.py`，0026）

- `r5_import_jobs`：预览任务（READY/INVALID/COMMITTED/SUPERSEDED），`preview_key` 幂等，
  10 分钟过期，`job_digest` 为规范化预览的 SHA-256 承诺。
- `r5_import_receipts`：确认回执；`UNIQUE(shop_id, request_key)`，同键同任务重放返回原回执，
  同键不同内容 `IDEMPOTENCY_CONFLICT`。
- `r5_settlement_rows`：结算行；`UNIQUE(shop_id, transaction_id, fee_code)` 从数据库层阻断重复入账。
- 部分唯一索引 `(shop_id, file_digest) WHERE state='COMMITTED'`：同一文件第二次导入被
  `DUPLICATE_IMPORT` 阻断（同 `request_key` 重放除外）。
- 确认全过程单事务：`SELECT … FOR UPDATE` 任务行 → 复核状态/期限/摘要/重复 →
  插入回执与结算行 → 任务置 COMMITTED。任一失败整体回滚（原子）。

### 3.3 核算 DTO（`application/r5/contracts.py` + `compute.py`）

- `CostBasis`：`sku_key, cost_kind, amount, currency, basis, source_ref, effective_from/to,
  formula_inputs`；`basis == source_ref.kind`；`reference_rate` 必填生效期与出处字段。
- `FreightAllocation`：`shipment_id, mode(quantity|billed_weight|billed_volume|value),
  total_amount, currency, allocations[], residual, source_ref, occurred_at`；
  构造时校验 `Σallocations + residual == total`。
- `ProfitContribution`：期间、单币种；`net_sales/cogs/marketplace_fees/inbound_freight_allocated`、
  `contribution`、`known_subtotal`、`completeness`、`unknown_components`、`cost_basis_refs`、
  `provenance_summary`、`conflicts`、`rules_version="r5-rules-1"`。
  广告域 A-min 未配置，字段固定 `None` 并列入 `out_of_scope_components=("advertising",)`，
  不写零、不虚假标 UNKNOWN。

### 3.4 D-Q03 混合来源

- 优先级：`settlement_row > imported_synthetic/synthetic > reference_rate`；同层多值不同金额
  视为未解决冲突 → 该 SKU 成本记未知（`PARTIAL`），冲突列表保留两来源。
- 低优先级且金额不同的来源记为 `ignored` 冲突，逐条可见。
- `reference_rate` 仅可显式 `simulation=True` 且在实际生效期内使用；历史实绩出现即
  `REFERENCE_RATE_HISTORICAL`（记未知原因），绝不反推历史。
- 每条成本/费用/头程输出均带 `source_ref`；`provenance_summary` 按来源计数。
- 缺成本 SKU：`cogs` 为 `None`、`contribution` 为 `None`、`unknown_components` 列明
  `cogs:<sku_key>`、`known_subtotal` 只汇总已知部分；不补零。

### 3.5 头程分摊

数量/计费重量/计费体积/货值四种模式；按 5 位小数最大余数分摊，Σ=总额、`residual="0"`；
分母为 0 拒绝 `ALLOCATION_DENOMINATOR`。金标两批次分别用数量与重量模式，可手算复核。

### 3.6 期间归属、汇总口径与错误码（独立审查修订，2026-11-27）

- **期间归属**：`contribution` 必须显式传入店铺时区（IANA 名，如 `Asia/Taipei`），
  按 `occurred_at` 在该时区的本地日期判断是否落入 `[period_from, period_to]`；
  不使用 UTC 日期、不由币种推断时区。头程批次同样按本地日期归属。
  边界示例：`2026-11-01T00:30+08:00`（= `2026-10-31T16:30Z`）计入 2026 年 11 月；
  `2026-11-30T16:00Z`（= 12-01 00:00+08:00）不计入 11 月。
- **`provenance_summary`**：只统计 `cost_basis_refs`（成本组件）按 `basis` 的计数；
  结算收入行不混入该汇总。
- **`known_subtotal`**：分量级已知小计——只汇总完整已知的成本分量；某分量（如 cogs）任一 SKU
  未知时整项剔除，不混入其部分已知值；COMPLETE 时等于 `contribution`。
- **错误码**：异店行 `SHOP_MISMATCH`；币种冲突（结算行/成本/头程/贡献参数）一律
  `LedgerRejected("CURRENCY_MISMATCH")`，不以 Pydantic ValidationError 暴露；
  非法时区 `INVALID_TIMEZONE`。

## 4. 金标（`scripts/r5_golden.py`、`tests/fixtures/r5/**`）

- 固定种子 `51001`，脚本内自实现线性同余发生器（不依赖 `random` 实现细节），
  同种子两次生成逐字节一致；`manifest.json` 记录每文件 SHA-256 与 bundle SHA-256。
- 金标内容不由被测实现反算：期望值在测试中手工固定（手算复核），
  生成器只产出输入文件；`verify` 校验提交件与清单一致。
- 文件：
  - `listings.csv`：两店铺、含跨店同名 `SKU-SHARED`、歧义 Listing `L-AMB`、仅 B 店 `SKU-X`。
  - `settlement/shop-a-2026-10.csv`、`settlement/shop-b-2026-10.csv`：可导入；
  - `settlement/shop-a-cross-shop.csv`：引用仅存在于 B 店的 SKU，用于跨店拒绝。
  - `costs/purchase-costs.csv`：含 `SKU-A3` 无成本（PARTIAL 用例）、
    `SKU-A1` 合成成本 + 参考费率并存（优先级冲突用例）。
  - `shipments/shipments-2026-10.csv`：两批次、数量与重量两种模式。

## 5. Gate 对应

| Gate | 落点 |
|---|---|
| G-A1-1 | `tests/r5/backend/test_golden.py` 两次生成哈希一致 + 提交件与清单一致 |
| G-A1-2 | `test_identity.py` 跨店同名/跨店 SKU/Listing 拒绝且不合并 |
| G-A1-3 | `test_identity.py` 歧义 Listing 拒绝并给出排序候选 |
| G-A2-1 | 预览/确认原子（PG 集成）、非法与重复阻断（离线 + PG） |
| G-A2-2 | `test_compute.py` 四种模式合计=总额、残差 0、手算分摊值 |
| G-A2-3 | `test_compute.py` 缺成本 `PARTIAL` + `unknown_components`，不补零 |
| G-A2-4 | `test_compute.py` 逐项 `source_ref`、优先级、冲突可见、费率历史拒绝 |
| G-REG | `uv run --frozen python -m pytest -m offline` 全通过 |

## 6. 未纳入本包

- 真实文件、真实平台、真实模型、Hosted CI、PR、merge：未授权，全部 NOT_RUN。
- 成本文件的 DB 导入、SKU 成本/头程三类文件统一导入（A-full A6）。
- 参考费率准入人流程（D-Q04 属 A-full F-03）。
