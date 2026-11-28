# R5 A4 · M1 证据路径设计（0027，B 方案）

**状态**：设计稿（实现与测试随本文件同批提交）
**授权**：`CONSTRUCTION_AUTHORIZATION_ADDENDUM_A4_M1_EVIDENCE_2026-11-28.md`（APPROVED）
**约束**：只改 0027；不改 0001–0026；现有 M1 kind（`p2_original`/`p3_observation`）的
NOT NULL/CHECK/行语义不变；R5 路径不插入 `p3_observations`/`analysis_reports`/`commerce_snapshots`。

---

## 1. 目标与链路

A4 确认一份 `ActionDraft` 后，在**同一事务**内创建完整内部工作项链：

```
business_tasks(kind='r5_action', state='queued'→'completed')
  → p3_task_sources(mode='new_cycle', source_task_id=self)
  → replenishment_plans(version=1, evidence_kind='r5_action', r5_draft_id)
  → approvals(status='approved', decision 字段即人工确认, r5_draft_id)
  → r5_action_evidence(draft_id, task/plan/approval, facts/payload/source_refs)
  → executions(evidence_kind='r5_action', r5_evidence_id, status='building'→'completed')
  → replenishment_items(evidence_kind='r5_action', r5_evidence_id, status='open')
  → tasks.active_plan_id / plans.status='executed' / approvals.consumed_at 收口
```

“人工确认”即 `approvals.decision_*`（`decision_source='web'`，`decision_request_key` 为确认请求键）；
不新建审批/任务状态机，不写 `v41_action_receipts`。

## 2. 新表（均为 R5 证据/回执域，全部新建于 0027）

### 2.1 `business.r5_action_drafts`

| 列 | 类型/约束 |
|---|---|
| `draft_id` | uuid PK |
| `organization_id`,`shop_id`,`principal_id` | NOT NULL；FK `(org,shop)`→shops、`(org,principal)`→principals |
| `kind` | text NOT NULL CHECK(`kind='internal_task'`) |
| `title` / `reason` | text，1–200 / 1–1000 |
| `facts_hash` | text 64hex |
| `plan_version` | integer >0 |
| `payload` | jsonb object（`{schema_version,item:{sku_key,stock_pool_key,quantity}}`） |
| `payload_digest` | text 64hex；确认时按 `payload` 重算比对（防篡改，语义同 G0-3） |
| `source_refs` | jsonb array，≤20 项 |
| `demo_tenant` | boolean NOT NULL（D-Q02 持久标记） |
| `status` | CHECK IN (`draft`,`confirmed`,`rejected`,`expired`) |
| `approval_ref` | uuid NULL；确认后回填 |
| `created_at`,`expires_at` | NOT NULL；CHECK `expires_at > created_at` |

触发器：身份列不可变；`status` 只能 `draft→confirmed/rejected/expired` 单向；拒绝 DELETE/TRUNCATE。
索引：`(organization_id,shop_id,status,created_at)` 供 A5 列表。

### 2.2 `business.r5_action_confirmations`（原键回执）

| 列 | 类型/约束 |
|---|---|
| `draft_id` | uuid **PK** → 一份草稿最多一次裁决/一个内部工作项 |
| `organization_id`,`shop_id` | NOT NULL，FK shops |
| `principal_id` | 确认人，FK principals |
| `request_key` | uuid；**UNIQUE(principal_id,request_key)** → 同键唯一 |
| `request_hash` | text 64hex（同键异内容 → IDEMPOTENCY_CONFLICT） |
| `decision` | CHECK IN (`confirm`,`reject`) |
| `expected_facts_hash`,`expected_version` | 复核请求前提 |
| `reason` | text NULL ≤1000 |
| `evidence_id` | uuid NULL UNIQUE → r5_action_evidence；CHECK：`confirm` ⇒ NOT NULL，`reject` ⇒ NULL |
| `demo_tenant` | boolean NOT NULL |
| `created_at` | NOT NULL |

触发器：整行不可变（拒绝 UPDATE/DELETE/TRUNCATE）。

### 2.3 `business.r5_action_evidence`

| 列 | 类型/约束 |
|---|---|
| `evidence_id` | uuid PK |
| `draft_id` | uuid UNIQUE NOT NULL → drafts |
| `organization_id`,`shop_id`,`principal_id` | NOT NULL |
| `task_id`,`plan_id`,`approval_id` | uuid UNIQUE NOT NULL；FK 到 `(org,shop,task[,plan/approval])` |
| `facts_hash`,`payload_digest` | text 64hex |
| `plan_version` | integer >0 |
| `source_refs` | jsonb array ≤20 |
| `demo_tenant` | boolean NOT NULL |
| `created_at`,`expires_at` | NOT NULL，CHECK 顺序 |

触发器：不可变。

## 3. 对 M1 表的窄扩展（仅 0027）

### 3.1 新列/可空/CHECK

| 表 | 变更 | 现有 kind 语义 |
|---|---|---|
| `replenishment_plans` | 新增 `r5_draft_id uuid NULL` FK→drafts；`report_id`/`snapshot_id` DROP NOT NULL；证据 CHECK 增第三支 `r5_action`（要求 report/snapshot/p2/p3 均 NULL、`r5_draft_id` NOT NULL、version=1），现有两支追加 `r5_draft_id IS NULL` | p2/p3 行仍要求原 NOT NULL 组合 |
| `approvals` | 新增 `r5_draft_id uuid NULL` FK→drafts | 无行为变化 |
| `executions` | 新增 `evidence_kind text NOT NULL DEFAULT 'p3_observation'` CHECK IN (`p3_observation`,`r5_action`)；新增 `r5_evidence_id uuid NULL` FK→evidence；`revalidation_snapshot_id` DROP NOT NULL；新 CHECK：p3 ⇔ snapshot NOT NULL 且 r5_evidence NULL；r5 ⇔ 二者相反 | p3 行保持 snapshot NOT NULL、r5 证据 NULL |
| `replenishment_items` | 同上（`source_snapshot_id`、`r5_evidence_id`、`evidence_kind`） | 同上 |
| `business_tasks` | `p3_active_plan_only` CHECK 扩为允许 `r5_action`+`r5-action-v1` 持 `active_plan_id` | `inventory_replenishment` 条件不变 |

### 3.2 被替换的 M1 触发器函数（CREATE OR REPLACE，原分支逐字保留）

| 函数 | 现有行为 | R5 分支 |
|---|---|---|
| `bind_p3_source()` | 要求 task/source 都是 P3 inventory kind | `mode='new_cycle'` 且 task 为 `r5_action`/`r5-action-v1`、`source_task_id=self`、report/snapshot/facts 全 NULL → 放行；否则走原逻辑 |
| `p3_plan_evidence()` | 要求 plan 来源精确等于 p2/p3 证据 | `evidence_kind='r5_action'` 且 `r5_draft_id` 非空、report/snapshot/p2/p3 全 NULL、task_source 为 self/new_cycle → 放行；UPDATE 时 `r5_draft_id` 加入证据判别不可变列 |
| `p3_execution_seal()` | completed 更新时校验 `valid_p3_execution` + 同店 approver | r5 行走 `valid_r5_execution`（不伪造 observation） |
| `p3_item_guard()` | INSERT 要求 execution=plan 精确项且 observation 匹配 | r5 行要求 execution `building`、`r5_evidence_id` 一致、plan.content.items 精确匹配；仍要求 `status='open'`、`source_snapshot_id IS NULL` |
| `p3_execution_committed()` | 提交时校验 execution/consume/task/audit/outbox 原子 | r5 行只校验 `valid_r5_execution` + task completed/active_plan + approval consumed（不要求 M1 outbox；R5 不外投影） |

新增 `business.valid_r5_execution(uuid)`：execution↔plan↔approval↔evidence 一致性、item 精确匹配 plan.content.items、
`operation_key='r5-action:'||draft_id`、`approval.consumed_at=execution.completed_at`、`completed_at<approval.expires_at`。
不读取 `p3_observations`/`analysis_reports`/`commerce_snapshots`。

另新增 `business.r5_demo_tenant(uuid) RETURNS boolean`（SECURITY DEFINER）：运行角色 `commerceops_app`
无 `v4_demo_tenants` 读权限，该布尔探针只暴露"组织是否 demo"，用于 D-Q02 标记；不授予表级 SELECT。

### 3.3 隔离证据（测试断言）

1. p3 行负例：`executions.evidence_kind` 默认 p3 + NULL snapshot → CHECK 拒绝；items 同。
2. p2/p3 plan 现有 NOT NULL 组合仍被 `p3_evidence_exclusive` 拒绝。
3. 现有 M1/P3 测试与 M3 98 回归通过；`tests/test_p3_execution_pg.py` 等定向 P3 集成跑通。
4. R5 链路结束后：`p3_observations`/`analysis_reports`/`commerce_snapshots`/`v41_action_receipts` 行数均为 0。

## 4. 并发与幂等

确认事务先按排序键取 `pg_advisory_xact_lock`（`r5:confirm:{principal}:{request_key}`、`r5:draft:{draft_id}`），
再检查既有回执：

- 命中 `(principal_id,request_key)` 且 `request_hash` 一致 → 返回原回执（`duplicate=true`）；
- 命中但内容不同 → `IDEMPOTENCY_CONFLICT`；
- 命中 `draft_id` 但请求键不同 → `DRAFT_ALREADY_DECIDED`（一份草稿最多一个内部项）；
- 并发唯一约束兜底（confirmation PK/唯一键、executions.task_id UNIQUE、items `(execution,sku)` 唯一）。

## 5. 回滚

项目惯例：0005/0007 等 M1 语义迁移的 downgrade 直接 `RuntimeError`（破坏式回滚禁用，需备份恢复）。
0027 因替换了上述 M1 触发器函数并新增 R5 链路，同样采用 **禁用破坏式 downgrade**；
Gate0 阶段的纯加列/触发器 DOWN 亦一并改为 `RuntimeError`，避免"半回滚"留下扩展函数。
恢复方式：从已验证备份恢复（与 M1 一致）。

## 6. 与白名单/授权的对照

| 允许项 | 落点 |
|---|---|
| 0027 新迁移 | `backend/migrations/versions/0027_r5_actions.py` |
| ActionDraft/Confirm 适配层 | `application/r5/actions.py`、`infrastructure/r5_actions.py` |
| 新端点 | `entrypoints/r5_http.py`；`entrypoints/api.py` 已窄接线 |
| 测试 | `tests/r5/actions/**`、`tests/r5/backend/**` |
| 文档 | 本文件、`docs/r5/A4_DESIGN.md`、`docs/r5/A4_EVIDENCE.md` |
| 不触 | `application/replenishment/**`、`infrastructure/replenishment_*`、`approval_decisions.py`（本设计不需要改）、0001–0026 |

## 7. 验收映射

| Gate | 证据 |
|---|---|
| A4-G1 | 同草稿唯一内部项；同键十并发一份；旧版本/撤权/跨店/过期/已在别处裁决拒绝 |
| A4-G2 | task/plan/approval/execution/item 落既有表；`v41_action_receipts` 与 `p3_observations` 等零新增 |
| A4-G3 | `demo_tenant` 持久标记；跨组织/跨店拒绝；demo/非 demo 可按标记分离（查询证据） |
| A4-G4 | `tests/r5` 全过；M3 98；全量 offline 除基线 tzdata 无新增失败 |
