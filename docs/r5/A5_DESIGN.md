# R5 A5 · 最小 Web 全链设计

**分支**：`codex/r5-a5-web-20261128` ｜ **起点**：`09b8a7a`（A4 尖端；代码/测试 `609b388`）
**基线**：`origin/main = bf77e9a`（2026-11-28T12:26:05Z 重查未前进）
**授权**：A5 签署单 `CONSTRUCTION_AUTHORIZATION_A5_SIGNED_2026-11-28.md`（绑定原件 SHA256 `3cb7c68d…c041`）
**输入**：[A4 设计](A4_DESIGN.md)、`backend/src/commerceops/entrypoints/r5_http.py`、A4 证据 `A4_EVIDENCE.md`
**范围**：只做 A5 前端；不改后端、不调用真实模型（G5 独立窗口）。

---

## 1. 路由决策：独立 `/r5`，不复用 V4 Shell

| 方案 | 结论 | 理由 |
|---|---|---|
| 复用 `components/v4/shell.tsx` | 不采用 | Shell 与 `resolveV41Route` 的 14 模块导航、面包屑和“智能助手”面板强耦合；R5 需要的是真实 M3 会话（`business.principals`）与 `/api/v5`，而 V4 页面跑在独立的 V4 demo 会话上。塞进同一 Shell 会同时改动 `shell.tsx`/`v4` 业务页，违反“仅窄改、不改变 V4 业务页行为”。 |
| 新路由 `/r5` | **采用** | 与 V4 `app/v4/[[...path]]` 并列；只复用视觉 token（`globals.css`）与 origin 校验（`lib/v4-origin.mjs`），不触碰现有 V4 路由与测试。 |

路由表（`frontend/lib/r5-routes.ts`，纯函数、可单测）：

| 路径 | 页面 | 内容 |
|---|---|---|
| `/r5` | 首页 | 会话门（登录/退出）、身份与授权店铺、模型/预算状态、进入主会话 |
| `/r5/session` | Agent 主会话 | Agent 提问（M-04 只读端点）→ 轨迹/claims → 结构化业务卡 → 确认/拒绝 → 内部任务回读 |

其余路径 `notFound()`。页面为 `force-dynamic`，服务端只做 route + `approvedApiOrigin` 校验（与 `app/v4/[[...path]]/page.tsx` 同构），不下发任何业务数据。

---

## 2. 会话/身份来源：V4 demo 会话与 `/api/v5` 的关系

事实（源码核对）：

| 会话 | Cookie | Path | 存储 | 服务方 |
|---|---|---|---|---|
| V4 demo 会话 | `commerceops_v4_demo` | `/api/v4` | `infrastructure/v4_demo_sessions.py`（独立 Store） | `/api/v4/demo/*`（`v4_demo_http.py`） |
| M3 Web 会话 | `commerceops_session` | `/` | `infrastructure/web_sessions.py`（`SessionStore`） | `/api/v1/auth/*`（`replenishment_http.py`）、`/api/v5/*`（`r5_http.py`） |

- `/api/v5` 的边界用 `SessionStore.authenticate(commerceops_session)` 取 `WebActor`，再按
  `business.principal_role_shop_grants` × `business.principal_shop_scopes` 授权店铺（`r5_http.py` §`shop_grants`）。
  **V4 demo cookie 路径限定 `/api/v4`，浏览器不会把它发到 `/api/v5`，A5 也不桥接两套会话。**
- A5 使用**同一个既有身份**（C-10：`business.principals`/`shops`/grants），通过既有
  `/api/v1/auth/csrf` → `/api/v1/auth/login` → `/api/v1/auth/session` 取得 `commerceops_session`
  与 `csrf_token`；不新建身份、权限或第二套登录。
- `/r5` 的会话门只是既有 auth API 的最小客户端（账号/密码表单）；未登录时显示登录、
  401/403 时清空并回到登录。`/api/v5` 的 CSRF 用同一 `session.csrf_token`（`X-CSRF-Token`），
  Origin 必须在 `WebConfig.origins` 内（本地 `http://127.0.0.1:<web>`）。
- **缺口（记录，不作为阻塞）**：V4 demo 会话（`/api/v4/session`）不能直接调用 `/api/v5`；
  若产品要“V4 演示身份直接进 R5”，需后端桥接或新端点，A5 不自行改后端。A5 的 demo 标记
  来自 A4 服务端按 `business.v4_demo_tenants` 判定的 `draft.demo_tenant`，与 V4 demo 会话无关。

---

## 3. A4 API 调用面（只消费，不复制权威状态）

来源：`entrypoints/r5_http.py`、`application/r5/actions.py`、`infrastructure/r5_actions.py`。

| 调用 | 请求 | 成功返回（全部字段以服务端为准） |
|---|---|---|
| `GET /api/v5/r5/actions/context` | — | `principal{principal_id,organization_id,auth_version}`、`shops[{shop_id,role,timezone,currency}]`、`server_time` |
| `POST /api/v5/r5/actions/drafts` | `CreateDraftRequest{schema_version:"r5-action-draft-v1", shop_id, title(1–200, 已 trim), reason(1–1000), facts_hash(64 hex), plan_version≥1, payload{schema_version,item{sku_key,stock_pool_key(1–256),quantity 1–100000}}, source_refs≤20[{kind∈profit/inventory/orders/report/ledger/internal, ref≤300}]}` | `{draft: DraftView}`（含 `draft_id/organization_id/shop_id/principal_id/kind/title/reason/facts_hash/plan_version/payload/payload_digest/source_refs/demo_tenant/status/approval_ref/created_at/expires_at`） |
| `GET /api/v5/r5/actions/drafts/{draft_id}` | — | `{draft}`；创建人 operator 或同店 approver 可见，其余 404 |
| `POST /api/v5/r5/actions/drafts/{draft_id}/confirm` | `ConfirmRequest{schema_version, draft_id, request_key(UUID), expected_facts_hash, expected_version, decision∈confirm/reject, reason(拒绝必填, ≤1000)}` | `{receipt: ConfirmReceipt{request_key,draft_id,decision,task_id,approval_id,execution_id,item_id,duplicate,committed_at}}` |
| `GET /api/v5/r5/actions/confirmations/{request_key}` | — | `{status∈UNKNOWN/CONFIRMED/REJECTED, receipt|nil}`（原键只读核对） |

错误合同（`STATUS`/`SAFE_MESSAGES`，前端只按 `error.code` 显示**本地固定文案**，不展示服务端
`safe_message`）：`SESSION_INVALID 401`、`ACCESS_DENIED/ORIGIN_DENIED/CSRF_INVALID 403`、
`RESOURCE_NOT_FOUND 404`、`DRAFT_EXPIRED 410`、`DRAFT_ALREADY_DECIDED/DRAFT_TAMPERED/
VERSION_CONFLICT/STALE_SOURCE/IDEMPOTENCY_CONFLICT/CONCURRENT_CONFLICT/OPEN_ITEM_CONFLICT 409`、
`INVALID_REQUEST 422`、`SERVICE_UNAVAILABLE 503`。响应含 `trace_id`（UUID），页面在失败面板显示。

### 3.1 内部任务回读（A5 口径）

A4 的确认回执即内部任务回读来源：`task_id/approval_id/execution_id/item_id` 来自
`r5_action_evidence` 关联链（`r5_actions.py` `RECEIPT_SQL`），再 `GET` 一次草稿核对
`status=confirmed|rejected` 与 `approval_ref`，`GET confirmations/{request_key}` 核对回执状态。
A5 不做 M1 工作项完成/关闭（`ItemStore` 只认 M1 kind，A4 证据 §5.4），也不展示回执未提供的
工作项状态。

### 3.2 请求输入与权威值

- `facts_hash/plan_version/title/reason/payload/source_refs` 是 **CreateDraftRequest 的请求参数**
  （A4 契约要求客户端提供，服务端不自行计算事实）；A5 把它们当作“用户请求输入”，样例可预填，
  卡片上的每个值都来自 `DraftView` 回包（服务端回显），不在前端重新计算或改写。
- A4 无“创建请求键/草稿列表”端点：创建结果未知时无法原键核对，A5 如实提示“草稿可能已创建但
  不可寻址（无列表端点），可重新创建；草稿在 TTL 内未确认不会产生业务效果”，不自动重试。
- 草稿 TTL 默认 900s（`R5ActionsStore(ttl_seconds=900)`），过期由服务端在确认时判
  `DRAFT_EXPIRED`（410），不主动改状态；A5 不自行判断“已过期”，只展示 `expires_at` 并按服务端
  响应更新。

### 3.3 Agent 主会话（M-04 端点接入）

M-04（`13d0947`）提供了 `POST /api/v5/r5/agent/turns`；A5 主会话由“人工请求 + 服务端草稿”
扩展为“真实调用只读 Agent + 人工草稿/确认”。接线细节、严格解析与 Gate 见
[A5_AGENT.md](A5_AGENT.md)。要点：

- 请求 `{shop_key, question, period_from, period_to, skus?}`；会话/Origin/CSRF/店铺授权沿用 A4
  `_boundary`（`commerceops_session` cookie）。响应 `r5-agent-v1` 严格逐字段解析（未知/缺失字段
  拒绝渲染），不携带 results/权威数值。
- 默认 `offline_stub`（确定性夹具）；live 需显式配置且 U-01 窗口 ACTIVE，否则 **503
  `MODEL_NOT_ENABLED`**。页面只在 503 时显示“模型未启用”横幅；`offline_stub` 结果显示
  “离线 Agent”标识；不伪造回答。
- `shop_key` 是部署的 `external_shop_key`；A4 `/actions/context` 未下发该键，因此作为**显式请求
  输入**填写（演示样例预填），服务端按会话重新复核店铺授权；不从前端推导或写死权威映射。
- `complete` 后提供“进入草稿/确认（人工）”入口；草稿仍由人工填写，绝不用模型/Agent 结果回填。
- 失败（网络/5xx/合同不符）显示固定文案与 trace，仅提供**手动**重试，不自动重发。

真实模型调用仍受 U-01/G5 独立窗口管辖（本包零真实模型调用）。

---

## 4. 状态模型（前端不复制权威状态）

客户端只保留“读取结果 + 请求草稿 + 未决键”，字段来源如下：

| 客户端字段 | 来源 | 说明 |
|---|---|---|
| `session` | `GET /api/v1/auth/session`（或 login 回包） | `principal/principal_id/organization_id/auth_version/csrf_token/absolute_expires_at/idle_expires_at`；仅作会话门与 CSRF |
| `context` | `GET /api/v5/r5/actions/context` | 店铺/角色/时区/币种、`auth_version`；身份指纹 `principal_id|organization_id|auth_version` |
| `selectedShop` | 用户选择，必须 ∈ `context.shops` 且有 `operator` | 选择本身不是权限；服务端逐请求复核 |
| `draft` | `DraftView`（create/get 回包） | 卡片的唯一数据源；状态、数量、来源、demo 标记全部取回包 |
| `receipt` | `ConfirmReceipt`（confirm 回包或 lookup） | 任务/审批/执行/工作项 ID 的唯一数据源 |
| `pending` | sessionStorage（按身份指纹+店铺作用域） | 仅存待核对的确认键与请求参数摘要，不是业务状态 |
| `error` | 错误合同 `code/trace_id` | 前端映射固定文案 |

规则：

1. 卡片/回执的每个数字与状态**只读自 API**；表单提交后清空表单态并等待回包，不用表单值渲染卡片。
2. 不推导业务状态：不把 `expires_at` 换算成“已过期”、不把回执 ID 拼成任务状态；
   一切以草稿回读/回执为准。
3. 每个动作后强制回读：`confirm` 成功后 `GET draft` + `GET confirmations/{key}`；
   `confirm` 4xx 后同样回读草稿以显示服务端实际状态（如 `DRAFT_ALREADY_DECIDED`）。
4. 请求键：确认前写入 sessionStorage 的 `pending`（含 `request_key/draft_id/shop_id/identity/
   expected_facts_hash/expected_version/decision`），成功后由同键回包/lookup 结算并删除。

---

## 5. 切店 / 退出 / 过期 / 撤权的清理路径

统一清理函数（`lib/r5-state.ts` 纯函数，单测覆盖）：清空 `draft/receipt/selectedShop/error`；
`pending` 记录按“退出 vs 会话失效”区分处理（见下表）；**任何路径都不把旧草稿带入新身份/新店铺**。

| 触发 | 检测 | 清理 |
|---|---|---|
| 切店（含清空选择） | 用户操作 | 清 `draft/receipt/selectedShop`；该店铺作用域的 `pending` 记录保留在存储中，UI 不再提供提交入口，只允许只读核对 |
| 退出 | 用户点退出 → `POST /api/v1/auth/logout`（成功或失败都本地清） | 清 `session/context/draft/receipt/selectedShop/error`，**删除全部 R5 pending 键**，回登录页；服务端未确认终止时文案区分“本地已清空” |
| 会话过期 | 任意 `/api/v1` 或 `/api/v5` 返回 401（`SESSION_INVALID`），或 context 轮询 401 | 清 `draft/receipt/selectedShop/session` 并回登录；**保留按身份作用域的 pending 记录**，重新登录同 `auth_version` 后可按原键只读核对 |
| 撤权/换 auth_version | context 身份指纹变化（`principal_id/organization_id/auth_version`），或店铺 grants 不再含 `operator`，或 confirm 返回 403/404 | 清 `draft/receipt/selectedShop`；pending 记录保留（旧 `auth_version` 作用域，通常不再加载），不静默提交；提示“当前身份或店铺无法验证” |
| 草稿过期 | confirm 返回 410 `DRAFT_EXPIRED` | 清 `receipt`，回读草稿（状态仍为 `draft`，仅过期），禁用确认/拒绝并显示固定文案 |
| 未决确认 | 网络失败/5xx 后的 `pending` | 只提供“核对原操作”（`GET confirmations/{key}`）；UNKNOWN 保持未决，CONFIRMED/REJECTED 结算；从不自动重发 POST |
| 迟到响应 | 确认/回读 await 后校验会话身份（含 `auth_version`）与 `selectedShopRef`；店铺选择在 busy 时禁用 | 身份或店铺已变化的迟到 200 不回填回执/草稿，保留原请求键供切回后只读核对 |

跨标签/窗口：监听 `visibilitychange`/`focus` 重新校验 context；发现身份指纹或店铺授权变化即按上表清理。

“旧草稿不得用旧权限提交”的三层保证：

1. 客户端：提交前刷新 context + 重新 `GET draft`，比对身份指纹、`draft.principal_id`、
   `draft.shop_id` 的 operator 授权与 `draft.status==='draft'`；不满足即清卡。
2. 请求体：`expected_facts_hash/expected_version` 取自**刚回读的草稿**，不使用创建时的旧值。
3. 服务端：A4 逐请求复核会话/身份/店铺/创建人/版本/事实/过期（A4 设计 §1–2），客户端绕过也无效。

---

## 6. 1440/1280/390 与键盘/焦点

- 布局：CSS Grid 主区 + 侧栏（身份/店铺/步骤），断点 `>=1200` 双栏、`768–1199` 单栏宽卡片、
  `<=767` 单栏堆叠；`min-width:0` + `overflow-wrap:anywhere`（UUID/hash 用等宽字体断行），
  表格在 390 改为定义列表式行，杜绝横向溢出。
- 触控目标 ≥40px；主按钮与危险操作（拒绝）分离；禁用态带 `aria-disabled` 语义。
- 键盘：原生 `<dialog>` 确认（拒绝需原因），`Escape` 关闭并把焦点还给触发按钮；表单 `<label>` 关联；
  状态区 `role="status" aria-live="polite"`；错误面板 `role="alert"`；Tab 顺序按“店铺→请求表单→卡→确认/拒绝→回读”。
- 390 下 confirm dialog 全屏宽度自适应，`max-height: 90dvh`，内部滚动。

---

## 7. 测试计划

| 层 | 内容 | 命令 |
|---|---|---|
| 纯逻辑单测（node:test） | 路由解析、身份指纹/清理矩阵、错误码→固定文案、pending 作用域与损坏输入、字段校验 | `node --test frontend/v41-tests/r5-*.test.mjs`（项目 Node 24.21.0） |
| 浏览器全链（真实本地 API/PG） | 登录→首页→主会话→创建草稿→卡（服务端回显）→确认→回执→回读；1440/1280/390 三视口与无横向溢出；拒绝路径；demo 租户徽标；410 过期；退出/切店/撤权清理；pending 原键核对 | `npx playwright test --config v41-e2e/r5.playwright.config.ts`（env 指定 web/api origin 与证据目录） |
| 回归 | `npm run typecheck`、`npm run build`；既有 V4 Web 测试（`npm run test:web`）与 `playwright.v41.config.ts` shell 用例；N01 live 视资源单列 | 见证据文档 |
| 文档 | `python -m scripts.check_docs` | 同左 |

证据格式：命令/退出码/计数/耗时；失败与 NOT_RUN 单列；截图只记路径与 sha256（不入库）。

实现文件（对照白名单）：

- `frontend/app/r5/[[...path]]/page.tsx`（新增路由）
- `frontend/components/v4/r5-app.tsx`、`r5-home.tsx`、`r5-workspace.tsx`、`r5-ui.tsx`、`r5.module.css`（新增组件）
- `frontend/lib/r5-routes.ts`、`r5-types.ts`、`r5-client.ts`、`r5-session.ts`、`r5-state.ts`、`r5-pending.ts`
- `frontend/v41-tests/r5-*.test.mjs`
- `frontend/v41-e2e/r5.live.spec.ts`、`r5.playwright.config.ts`
- `docs/r5/A5_DESIGN.md`、`docs/r5/A5_EVIDENCE.md`

不修改：`backend/**`、`workflows/**`、`migrations/**`、`.github/workflows/**`、锁文件、
`.gitleaks.toml`、`AGENTS.md`、`docs/STATUS.md`、CI/Compose、现有 V4 业务页与 `shell.tsx`。

---

## 8. 未做 / NOT_RUN / 风险

1. **真实模型调用：NOT_RUN**（G5/U-01 独立窗口）；主会话默认走 M-04 离线 stub（§3.3），
   未启用时显示 503 `MODEL_NOT_ENABLED` 横幅，不伪造回答。
2. **V4 demo 会话直连 `/api/v5`：不可用**（cookie path `/api/v4`，独立 Store）；未桥接，未改后端（§2）。
3. **创建结果未知不可原键核对**：A4 无创建请求键/草稿列表（§3.2）；UI 如实提示，不重试。
4. **工作项完成/关闭**：A4 未提供，A5 不展示未提供的工作项状态（§3.1）。
5. **demo reset**：R5 无 reset（A4 证据 §5.3）；A5 不提供重置入口。
6. 真实平台/真实数据/部署/Hosted CI/push/PR：本包全部 NOT_RUN（授权禁止）。
