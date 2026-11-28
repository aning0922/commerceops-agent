# R5 A4 · ActionDraft / 确认 / 内部工作项设计

**分支**：`codex/r5-a4-actions-20261128` ｜ **起点**：`e86a1bc`（A3 尖端）
**授权**：A4 主单 + `CONSTRUCTION_AUTHORIZATION_ADDENDUM_A4_M1_EVIDENCE_2026-11-28.md`（B 方案）
**M1 证据路径细节**：见 [A4_M1_EVIDENCE_DESIGN.md](A4_M1_EVIDENCE_DESIGN.md)

## 1. 合同（C-07/C-08）

- `ActionDraft`：`draft_id/shop_id/principal_id/kind=internal_task/title/reason/facts_hash/
  plan_version/payload/item/source_refs/demo_tenant/status/approval_ref/expires_at`。
  `payload.item` 为唯一内部工作项草案（`sku_key/stock_pool_key/quantity`）；
  `payload_digest=sha256(canonical payload)`，确认时重算比对。
- `ConfirmRequest`：`draft_id/request_key/expected_facts_hash/expected_version/
  decision∈{confirm,reject}/reason`；拒绝必须给原因。
- 确认后：`business_tasks(r5_action)` → `p3_task_sources(new_cycle,self)` →
  `replenishment_plans(evidence_kind='r5_action')` → `approvals(approved, decision=人工确认)` →
  `r5_action_evidence` → `executions` → 1 个 `replenishment_items`；回执落
  `r5_action_confirmations`（原键回执），不写 `v41_action_receipts`。
- 服务端复核：当前会话/身份（`actor_guard`）、店铺 operator 角色（`role_scope`）、
  创建人本人、草稿未过期、`facts_hash`/`plan_version` 一致、payload 摘要、请求键未消费。
  模型不能调用 confirm/decision/resolve（A4 无模型端口；HTTP 仅人工会话）。

## 2. 状态与幂等

| 场景 | 结果 |
|---|---|
| 同 `request_key` 重放（同主体/同内容） | 返回原回执 `duplicate=true` |
| 同 `request_key` 异内容/异草稿 | `IDEMPOTENCY_CONFLICT` |
| 同草稿第二次裁决（任意新键） | `DRAFT_ALREADY_DECIDED`；`r5_action_confirmations.draft_id` PK 兜底 |
| 十并发同键 | 排序 advisory lock + 唯一约束 → 一份工作项 |
| 旧版本/旧事实 | `VERSION_CONFLICT` / `STALE_SOURCE` |
| 过期 | `DRAFT_EXPIRED`（失败事务不改状态） |
| 撤权/换 auth_version | `SESSION_INVALID`（0005 scope 触发器撤权即递增 auth_version） |
| 跨店/他人草稿 | `RESOURCE_NOT_FOUND`（不泄露存在性）；跨店建草稿 `ACCESS_DENIED` |
| 同店已有同 `stock_pool_key` 的 open 项 | `OPEN_ITEM_CONFLICT`（M1 `p3_one_open_pool`） |
| 死锁/序列化失败 | `CONCURRENT_CONFLICT` |

## 3. HTTP（`/api/v5/r5`，显式开关 `COMMERCEOPS_R5_ACTIONS_ENABLED`）

| 方法/路径 | 说明 |
|---|---|
| `GET /actions/context` | 当前 principal + 店铺授权（Gate0） |
| `POST /actions/drafts` | 创建草稿（operator） |
| `GET /actions/drafts/{draft_id}` | 读取草稿（创建人 operator 或同店 approver） |
| `POST /actions/drafts/{draft_id}/confirm` | 确认/拒绝（创建人 operator） |
| `GET /actions/confirmations/{request_key}` | 原键回执查询（`UNKNOWN/CONFIRMED/REJECTED`） |

边界：现有 `commerceops_session` Cookie、Origin 白名单、`X-CSRF-Token`、角色 capability；
POST 无 CSRF/Origin 一律 403；请求体严格 JSON（重复键/NaN/超长拒绝）。

## 4. Demo 与回执分域（C-08/D-Q02）

- `demo_tenant` 在创建草稿时由服务端按 `business.v4_demo_tenants.organization_id` 判定并持久化到
  draft/evidence/confirmation；查询/报表可按该标记分离 demo 与真实数据。
- demo 租户是独立 `business.organizations` 行；跨组织访问返回 404。
- R5 内部任务不使用 `v41_action_receipts`/`v41_action_events`；业务回执在
  `business.approvals` + `executions` + `r5_action_confirmations`。
- 未做 demo reset 代码；既有 V4 `v4_demo_seed.gc_tenant` 在组织存在 business_tasks 时拒绝
  （`V4_GC_BUSINESS_DEPENDENCY`），因此 R5 任务不会被 demo reset 误删。

## 5. 边界与未做

- R5 不实现 M1 工作项的完成/关闭 UI（`ItemStore.visible_task` 只认 M1 kind）；A5 再接线。
- 不校验 `sku_key` 前缀与 `shop_id` 的跨域映射（A1 身份映射是文本店铺键；无 DB 级映射）。
- 无真实模型/平台/数据调用；无 push/PR/CI。
