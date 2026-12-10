# R5 A6 验收与 Gate 证据（T-DATA-01—04 / T-LEDGER-01—04）

**分支**：`claude/r5-a6-import-ledger-recon-a138fe`（独立 worktree）
**基线**：`main = 35e3fba`（tag `r5-amin-20261203`）
**范围**：A6a（两类新导入）→ A6b（四种分摊、对账链、版本化修正）→ A6c（只读对账页）→ A6d（本文件）。
**迁移**：仅 `0028_r5_cost_freight_recon`；未新增迁移、未改写 ≤0027。
**数据边界**：全程离线合成数据；无真实平台、模型、Secret、旧库访问。

本文件把工作包 `A6_IMPORT_LEDGER_RECON_PLAN.md` 的 8 个 Gate 映射到具体测试用例与最近一次
实测结果。状态只按实际运行证据填写；未运行项集中列在 §4。

---

## 1. Gate 映射

### T-DATA-01 三类导入各自 preview/confirm/digest/幂等

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_settlement_preview.py::test_golden_shop_a_preview_is_ready` | 结算预览 READY |
| `tests/r5/backend/test_ledger_pg.py::test_preview_confirm_receipt_and_replay` | 结算 preview→confirm→receipt→重放 |
| `tests/r5/backend/test_ledger_pg.py::test_request_key_reuse_across_jobs_conflicts` | 同请求键跨 job 冲突 |
| `tests/r5/backend/test_cost_import.py::test_golden_cost_preview_is_ready_with_per_item_provenance` | 成本预览 READY + 逐项来源 |
| `tests/r5/backend/test_cost_import.py::test_same_bytes_have_kind_independent_digests` | 类别隔离的 digest |
| `tests/r5/backend/test_import_ledger_pg.py::test_sku_cost_pipeline_readback_and_contribution` | 成本 preview→confirm→读回→贡献 |
| `tests/r5/backend/test_import_ledger_pg.py::test_same_request_key_with_different_kind_conflicts` | 跨类请求键/内容冲突 |
| `tests/r5/backend/test_freight_import.py::test_golden_freight_preview_is_ready` | 头程预览 READY |
| `tests/r5/backend/test_import_ledger_pg.py::test_freight_pipeline_grouping_and_replay` | 头程 preview→confirm→分组→重放 |

**状态：PASS**。离线 `pytest tests/r5 -m offline -q` → 324 passed / 67 deselected（2.03s，
2026-12-10）；PG `pytest tests/r5 -m integration -q` → 67 passed / 324 deselected（161.43s，
2026-12-10，见 §5）。

### T-DATA-02 缺成本 → `PARTIAL`；provenance 逐项可查

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_compute.py::test_golden_shop_a_contribution_is_partial_with_missing_cost` | 缺成本 → `completeness=PARTIAL`、`contribution=None`、`unknown_components=cogs:shop-a/sku-a3`、已知小计 3500 |
| `tests/r5/backend/test_compute.py::test_priority_prefers_historical_actual_and_records_reference_conflict` | 历史实收优先于参考费率，冲突显式记录 |
| `tests/r5/backend/test_compute.py::test_reference_only_is_unknown_for_history_but_usable_for_simulation` | 仅参考费率：历史 `UNKNOWN`、模拟可用 |
| `tests/r5/backend/test_cost_import.py::test_manual_basis_flows_into_partial_contribution` | `manual` 来源进入 `PARTIAL` |
| `tests/r5/backend/test_reconciliation.py::test_golden_shop_a_reconcile_explains_the_missing_cost` | 对账行以 `cogs:` locator 解释缺成本 |
| `tests/r5/actions/test_reconciliation_http_pg.py::test_reconciliation_reads_committed_ledger` | HTTP 读回 `PARTIAL` 报告与未解释 locator |

**状态：PASS**（离线与 PG 证据同上）。独立复算：`test_golden_shop_a_*` 与
`test_golden_shop_b_contribution_is_complete` 的期望金额为手写常量（如 shop-b：840−500−30−0=310），
不由被测代码反算。

### T-DATA-03 重复导入不重复入账；同键异内容拒绝

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_ledger_policy.py::test_committed_file_is_duplicate_import` | 已提交文件重复导入拒绝 |
| `tests/r5/backend/test_ledger_policy.py::test_overlapping_ledger_keys_are_rejected` | 行键重叠拒绝 |
| `tests/r5/backend/test_ledger_policy.py::test_duplicate_keys_inside_payload_are_rejected` | 文件内重复键拒绝 |
| `tests/r5/backend/test_ledger_pg.py::test_same_file_second_import_is_blocked` | 同文件第二次导入阻断 |
| `tests/r5/backend/test_ledger_pg.py::test_overlapping_file_is_rolled_back_atomically` | 重叠键整体回滚 |
| `tests/r5/backend/test_import_ledger_pg.py::test_duplicate_cost_file_is_blocked` | 成本文件防重 |
| `tests/r5/backend/test_import_ledger_pg.py::test_overlapping_cost_key_is_rejected_atomically` | 成本重叠键原子拒绝 |
| `tests/r5/backend/test_import_ledger_pg.py::test_duplicate_freight_file_and_changed_line_are_blocked` | 头程文件防重 + 同键异内容拒绝 |
| `tests/r5/backend/test_import_ledger_pg.py::test_shipment_group_conflict_across_jobs_is_blocked` | 跨 job 批次头冲突 |
| `tests/r5/backend/test_cost_import.py::test_existing_cost_key_is_rejected`、`test_freight_import.py::test_duplicate_and_existing_freight_keys_are_rejected` | 预览层既有键拒绝 |

**状态：PASS**。

### T-DATA-04 历史修正版本化：旧版本不可变、可引用

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_import_ledger_pg.py::test_cost_supersede_appends_a_version_and_readback_uses_it` | 成本 v1→v2，旧版本保留，读回取最新 |
| `tests/r5/backend/test_import_ledger_pg.py::test_freight_line_supersede_appends_a_version_and_readback_uses_it` | 头程行级 v1→v2 |
| `tests/r5/backend/test_import_ledger_pg.py::test_settlement_jobs_cannot_supersede` | 结算流水显式拒绝纠正 |
| `tests/r5/backend/test_import_ledger_pg.py::test_superseding_one_of_one_hundred_existing_skus_is_allowed` | 100 存量键上纠正 1 键成功 |
| `tests/r5/backend/test_import_ledger_pg.py::test_concurrent_supersedes_never_fork_the_version_chain` | 并发纠正恰好 1 成功 + 1 `LEDGER_CONFLICT`，无分叉 |
| `tests/r5/backend/test_cost_import.py::test_existing_cost_key_requires_explicit_supersede`、`test_freight_import.py::test_existing_freight_key_requires_explicit_supersede` | 预览默认拒绝，显式 supersede 放行 |

**状态：PASS**（Gate 判定是版本化与不可变性；`supersede` 是否绑定预览摘要为
**记录性不绑定**，结论与触发条件见 `docs/r5/A6B_DESIGN.md` §2 “P3-1 评估”）。

### T-LEDGER-01 四种分摊方法金标全过

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_compute.py::test_golden_freight_allocation_is_exact` | 金标分摊逐分精确 |
| `tests/r5/backend/test_compute.py::test_rounding_allocates_largest_remainder_without_loss` | 最大余数法无损失 |
| `tests/r5/backend/test_compute.py::test_value_and_volume_modes` | 货值/体积模式 |
| `tests/r5/backend/test_freight_import.py::test_each_mode_from_import_content_drives_allocation` | 导入内容显式声明驱动四种模式 |
| `tests/r5/backend/test_freight_import.py::test_blank_allocation_mode_is_rejected_not_inferred` | 空模式拒绝、不推断 |
| `tests/r5/backend/test_reconciliation.py::test_four_allocation_modes_are_explicit_and_balanced` | 四模式对账端到端平衡（参数化 quantity/billed_weight/billed_volume/value） |

**状态：PASS**。

### T-LEDGER-02 分摊合计 = 总额、残差 0、不可分摊可解释

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_compute.py::test_golden_freight_allocation_is_exact` | 合计 = 总额、`residual="0"` |
| `tests/r5/backend/test_compute.py::test_rounding_allocates_largest_remainder_without_loss` | 舍入后合计不丢失 |
| `tests/r5/backend/test_compute.py::test_zero_denominator_is_rejected` | 全零分母抛 `ALLOCATION_DENOMINATOR` |
| `tests/r5/backend/test_freight_import.py::test_grouped_shipments_feed_the_existing_allocation_contract` | 导入分组进入既有分摊合同 |
| `tests/r5/backend/test_reconciliation.py::test_zero_denominator_shipment_is_one_explained_row` | 不可分摊批次单行解释、不摊 0 |
| `tests/r5/backend/test_reconciliation.py::test_unallocatable_shipment_outside_period_is_not_reported` | 期间外批次不误报 |

**状态：PASS**。合同层 `FreightAllocation.balanced` 与 `ReconciliationReport` 的金额求和对账在
构造时强校验，测试负例见 §3。

### T-LEDGER-03 对账链路按来源可定位；未解释差额不当 0

| 测试 | 覆盖 |
|---|---|
| `tests/r5/backend/test_reconciliation.py::test_allocated_freight_without_revenue_is_unknown_not_zero` | 无收入行 `UNKNOWN` 而非 0，`freight:` locator |
| `tests/r5/backend/test_reconciliation.py::test_golden_shop_a_reconcile_explains_the_missing_cost` | 缺成本以 `cogs:` locator 解释 |
| `tests/r5/backend/test_reconciliation.py::test_complete_row_rejects_a_wrong_contribution` | 行金额求和不符拒收 |
| `tests/r5/backend/test_reconciliation.py::test_partial_row_requires_a_locator` | PARTIAL 必须有 locator |
| `tests/r5/backend/test_reconciliation.py::test_unknown_row_cannot_carry_revenue` | UNKNOWN 不得带收入 |
| `tests/r5/backend/test_import_ledger_pg.py::test_reconcile_over_ledger_readback` | 真实 PG 读回上对账 |
| `tests/r5/actions/test_reconciliation_http_pg.py::test_reconciliation_reads_committed_ledger` | HTTP 端点只读返回报告与 locator |
| `frontend/v41-tests/r5-reconciliation.test.mjs`（7 例） | 前端只渲染报告、`null → UNKNOWN（不按 0 计）`、locator 词表与上限同源 |

**状态：PASS**。

### T-LEDGER-04 固定种子两次哈希一致（金标非自证）

| 测试/命令 | 覆盖 |
|---|---|
| `tests/r5/backend/test_golden.py::test_same_seed_twice_gives_identical_hashes` | 同种子两次生成逐字节一致 |
| `tests/r5/backend/test_golden.py::test_different_seed_changes_bundle` | 不同种子不同 bundle |
| `tests/r5/backend/test_golden.py::test_committed_fixtures_verify_clean` | 提交夹具与 manifest 一致 |
| `tests/r5/backend/test_golden.py::test_committed_bytes_equal_fresh_generation` | 提交字节 = 现场生成 |
| `tests/r5/backend/test_golden.py::test_manifest_records_seed_and_version` | manifest 记录 seed/version/对账金标 SHA |
| `tests/r5/backend/test_golden.py::test_tampered_fixture_is_detected` | 夹具篡改可检出 |
| `tests/r5/backend/test_golden.py::test_tampered_reconciliation_digest_is_detected` | 对账金标 SHA 被改写可检出 |
| `tests/r5/backend/test_reconciliation.py::test_fixed_seed_two_runs_give_identical_hashes` | 固定种子双跑一致，且 canonical SHA-256 = `235e1ef5…470abf8` |
| `python -m scripts.r5_golden verify --out tests/fixtures/r5` | 退出 0（bundle `4f3b0efd…493e4312`，seed 51001） |

**状态：PASS**。P3-4 落地方式：canonical SHA-256 固定为
`scripts/r5_golden.RECONCILIATION_REPORT_SHA256` 并写入 `tests/fixtures/r5/manifest.json` 的
`reconciliation_report_sha256`（仅默认种子 51001 定义）；`verify` 校验 manifest 未被改写，
固定种子测试校验实现输出等于该常量。该哈希是“行为回归钉”，金标的非自证性来自手写期望金额与
已复核的夹具字节。

---

## 2. 证据命令总表（2026-12-10；实测于修复批 3 代码 head `bbbca28`，本文件随后仅有文档提交）

| 命令 | 结果 |
|---|---|
| `uv run --frozen python -m pytest tests/r5 -m offline -q` | **324 passed / 67 deselected（2.03s）** |
| `uv run --frozen python -m pytest tests/r5 -m integration -q`（owned PG） | **67 passed / 324 deselected（161.43s）** |
| `uv run --frozen python -m pytest tests/r5/actions/test_reconciliation_http_pg.py -q` | 6 passed（12.82s；含两条真实路由超限用例） |
| `pytest tests/r5/backend/test_compute.py -q` | 18 passed |
| `pytest tests/r5/backend/test_cost_import.py -q` | 12 passed |
| `pytest tests/r5/backend/test_freight_import.py -q` | 17 passed |
| `pytest tests/r5/backend/test_golden.py -q` | 7 passed |
| `pytest tests/r5/backend/test_identity.py -q` | 7 passed |
| `pytest tests/r5/backend/test_ledger_policy.py -q` | 8 passed |
| `pytest tests/r5/backend/test_reconciliation.py -q` | 20 passed |
| `pytest tests/r5/backend/test_settlement_preview.py -q` | 11 passed |
| `python -m scripts.r5_golden verify --out tests/fixtures/r5` | 退出 0 |
| `.tools/node/bin/node --test frontend/v41-tests/r5-reconciliation.test.mjs` | 7 passed / 0 failed（2026-12-06） |
| 全部 R5 node 测试 `.tools/node/bin/node --test frontend/v41-tests/r5-*.test.mjs` | 38 passed（2026-12-06） |
| `npm run typecheck` / `npm run build` / `npm run check:toolchain` | 通过 / 成功 / Node 24.21.0 verified（2026-12-06） |
| `ruff check .` / `ruff format --check .` / `mypy` | 通过 / 通过（1075 files）/ Success（692 files，修复批 3 head） |
| `python -m scripts.scan_secrets` | blocking_findings=0（reviewed 2172 既有分类不变） |
| 全量 `pytest -m offline`（修复批 2 之后） | 5053 passed / 18 failed / 837 deselected（1450.50s）；17 例 e2e 因运行时缺 `frontend/node_modules`，安装后重跑 164 passed；余 1 例 Havana/tzdata 本机既有失败 |

---

## 3. 负例矩阵汇总

| 类别 | 负例 | 代表性测试 |
|---|---|---|
| 导入 | 缺列/未知模式/空数据/不可解码/重复列映射 | `test_settlement_preview.py::test_mapping_absent_discovers_headers_only` 等 11 例 |
| 导入 | 既有键默认拒绝；同键异内容；同字节不同类别；请求键跨 job 冲突 | `test_cost_import.py::test_existing_cost_key_is_rejected`；`test_import_ledger_pg.py::test_same_request_key_with_different_kind_conflicts` |
| 导入 | 单 shipment >100 个不同 SKU（预览/跨 job 确认） | `test_freight_import.py::test_shipment_with_more_than_100_skus_is_rejected_at_preview`；`test_import_ledger_pg.py::test_shipment_over_100_skus_across_jobs_is_rejected` |
| 分摊 | 全零分母；舍入不整除；空 `allocation_basis` 不推断；批次头冲突 | `test_compute.py::test_zero_denominator_is_rejected`；`test_freight_import.py::test_blank_allocation_mode_is_rejected_not_inferred` |
| 修正 | 结算不可纠正；并发纠正分叉被唯一约束阻断；头程批次头改动拒绝 | `test_import_ledger_pg.py::test_settlement_jobs_cannot_supersede`；`test_concurrent_supersedes_never_fork_the_version_chain` |
| 对账 | 行/报告金额求和不符；PARTIAL 无 locator；UNKNOWN 带收入；locator 不合词表 | `test_reconciliation.py::test_complete_row_rejects_a_wrong_contribution` 等 |
| 对账上限 | rows 500/501；每行 sources 1000/1001；每行 unexplained 100/101；报告 unexplained 500/501；unallocated 100/101；累积 >1000 个 fee 引用；500 无成本 SKU + 未知头程分量（501 个未知分量） | `test_reconciliation.py::test_*_limit_is_enforced_as_a_domain_error`（5 例）；`test_fee_refs_overflow_is_report_too_large`；`test_five_hundred_one_no_cost_skus_is_report_too_large`；`test_component_limit_before_report_construction_is_report_too_large` |
| 对账上限（HTTP） | 经真实路由累积 1001 条 commission 行（500/500/1 三份文件）→ 422；501 个无成本 SKU（500/1 两份文件）→ 422 | `test_reconciliation_http_pg.py::test_report_too_large_from_accumulated_fee_refs_is_422`；`test_report_too_large_from_no_cost_skus_is_422` |
| 权限 | 跨店 SKU/上架拒绝；店铺无授权 403；未知店铺 404；无会话 401 | `test_identity.py::test_cross_shop_same_sku_is_rejected_not_merged`；`test_reconciliation_http_pg.py::test_shop_not_granted_is_403_and_unknown_is_404` |
| 权限 | 新表最小权限、来源 job 绑定 | `test_import_ledger_pg.py::test_new_tables_have_least_privilege_and_job_bound_sources` |
| 前端合同 | 非法金额/状态/未知键/重复行/超限报告/非法期间 | `frontend/v41-tests/r5-reconciliation.test.mjs`（7 例） |

---

## 4. NOT_RUN 清单

- **浏览器级 Playwright e2e**：仓库无可离线直接运行的对账页 spec；运行需 API/Web 服务与会话
  夹具，本包不新增，记为 NOT_RUN。代替证据为 Node 契约测试、`tsc --noEmit` 与 Next build。
- **真实平台**（Woo/飞书）、**真实模型/provider/embedding**、**Secret/旧库**：A6 全程离线，
  NOT_RUN，且未读取任何真实凭据或业务库。
- **Hosted CI / 远端 push / PR / main 合并**：未授权，NOT_RUN。
- **Hosted amd64 / 生产环境**：NOT_RUN。
- P3-5 行键退役：无退役机制（只追加版本），记录为边界。
- P3-6 预览看不到跨 job 配额：UX 限制，记录不处理。

---

## 5. 集成（PG）实测

- 命令：`COMMERCEOPS_DB_HOST=127.0.0.1 COMMERCEOPS_DB_PORT=55442 COMMERCEOPS_DB_NAME=r5a6
  COMMERCEOPS_DB_USER=commerceops_owner COMMERCEOPS_DB_PASSWORD_FILE=<owned>
  uv run --frozen python -m pytest tests/r5 -m integration -q`
- 结果：**67 passed / 324 deselected in 161.43s**（2026-12-10，修复批 3 head；含 A6c HTTP 6 例，
  其中 2 例经真实路由触发超限）。
- 自有 PG：容器 `r5a6-20261205-pg`，卷 `r5a6-20261205-pgdata`；本次运行后停容器、保卷。

## 6. 预算与边界（作者侧）

- A6 总 cap 4 Agent 有效日（作者 2.5 / 审查 0.75 / Root 0.25 / 缓冲 0.5，可总额内调配）。
- 作者侧 A6c+A6d 估计约 0.3 Agent 日；按主控 2026-12-06 的“已用约 3.3”基线，A6 总量估计约
  3.6 Agent 日，最终分账以主控记录为准。
- 未 push、未开 PR、未触发 CI、未合并 main；迁移仍仅 0028；PG 容器用完即停、卷保留。
