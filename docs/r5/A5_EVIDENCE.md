# R5 A5 · 证据（作者自检）

**分支**：`codex/r5-a5-web-20261128`
**受测代码 SHA**：`e7da967`（tree `6735d3fb0065561999d814ad9988978d188031be`；其后仅本文件等 docs-only 提交）
**基线**：`origin/main = bf77e9a`（2026-11-28T12:26:05Z 重查未前进）；A4 尖端 `09b8a7a`（代码/测试 `609b388`）
**授权**：A5 签署单（绑定原件 SHA256 `3cb7c68d…c041`）；作者自检 ≠ 通过，等待 `r5-a5-review`。
**证据原件**（仓库外，供审查打开）：`~/Library/Application Support/Claude-3p/side-session-notes/local_2a62ea43-16a3-4b1a-a27f-f880f093ad8f/a5_evidence_e7da967/`
（截图、逐用例 JSON、Playwright/seed 日志与 harness 脚本；凭据文件已在收尾时删除）。

---

## 1. Gate 证据（命令 / 退出码 / 计数 / 耗时）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---:|---|---:|
| A5-G1/G2/G3 | `R5_SOURCE_SHA=e7da967 uv run --frozen python /tmp/r5-a5-20261128/run_evidence.py`（自有 PG→API→Next→`playwright test --config v41-e2e/r5.playwright.config.ts`） | 0 | **6 passed / 0 failed** | Playwright 12.7s；web ready 20:59:02 → 收尾 20:59:16（本地） |
| A5-G1 全链 | 用例 1 `A5-G1: full chain ... 1440/1280/390` | 0 | passed | 2.6s |
| A5-G2/G3 拒绝 | 用例 2 `proposal re-read, provenance and reject path` | 0 | passed | 1.9s |
| A5-G3 过期 | 用例 3 `expired draft surfaces the server code and clears pending` | 0 | passed | 1.7s |
| A5-G2 UNKNOWN | 用例 4 `aborted confirm stays unknown and only read-only lookup is used` | 0 | passed | 1.5s |
| A5-G3 demo | 用例 5 `demo tenant drafts carry the server demo_tenant marker` | 0 | passed | 1.4s |
| A5-G2 清理 | 用例 6 `shop switch, logout and revocation clear sensitive state` | 0 | passed | 3.1s |
| A5-G1..G3 纯逻辑 | `node --test frontend/v41-tests/r5-routes.test.mjs r5-state.test.mjs r5-pending.test.mjs r5-client.test.mjs` | 0 | 19 passed | 0.11s |
| A5-G4 类型 | `npm --prefix frontend run typecheck` | 0 | — | 1s |
| A5-G4 构建 | `npm --prefix frontend run build`（见 §3 的 advisory 重试） | 首跑 1 / 重试 0 | `Compiled successfully`，路由含 `/r5/[[...path]]` | 重试 3s |
| A5-G4 V4 Web | `npm --prefix frontend run test:web` | 0 | **13 passed** | 15.5s |
| A5-G4 B04 offline | `./node_modules/.bin/playwright test --config playwright.b04-offline.config.ts`（cwd=frontend） | 0 | **8 passed** | 25.5s |
| A5-G4 V4 contract | `npm --prefix frontend run test:contract` | 0 | **90 passed** | 7.8s |
| A5-G4 schema 同步 | `npm --prefix frontend run check:read-schema` | 0 | 冻结 schema/候选全部匹配 | — |
| A5-G4 既有纯测试 | `node --test frontend/v41-tests/*.test.mjs` | 0 | **93 passed / 0 failed**（含新增 19） | 0.44s |
| A5-G4 文档 | `uv run --frozen python -m scripts.check_docs` | 0 | 374 files / errors 0（加入本文件后复跑；首次 373） | — |
| N01（既有） | `python -m tests.e2e.web.run_c09_n01 --m3-pgvector` | — | **NOT_RUN**（§3.1） | — |

环境：项目固定工具链 `scripts/bootstrap_tools.py`（Node 24.21.0 / npm 11.19.0 / gitleaks 8.30.1，SHA256 校验），`npm ci --ignore-scripts` 退出码 0；Playwright 1.64.0 + 本机 chromium。

## 2. 逐 Gate 证据要点

### A5-G1 全链（真实 API/PG，浏览器）

- 自有 PG 容器 `r5a5-20261128-pg`（镜像 `commerceops-m3-pgvector:8ee1df0-v1`，PostgreSQL 17，`127.0.0.1:55443`，卷 `r5a5-20261128-pgdata`）；
  DB `r5a5` 以 fresh 顺序 `migrate → setup-checkpointer → grant-runtime` 建库，**API 以 `commerceops_app` 角色运行**（runtime password file）；
  API `127.0.0.1:18081`（`COMMERCEOPS_R5_ACTIONS_ENABLED=true`，`COMMERCEOPS_P3_CONFIG_FILE` 指向 0600 私有配置），Web `127.0.0.1:13000`（`COMMERCEOPS_API_ORIGIN` + `local_http`）。
- 登录走既有 `/api/v1/auth/csrf`→`login`→`session`（`commerceops_session`），未新建身份；`/api/v5/r5/actions/context` 返回该 principal 的授权店铺。
- 创建：`POST /api/v5/r5/actions/drafts`（200）→ 卡片逐字显示服务端回包：
  `draft_id 7497b821-db6b-430e-b638-478ef2477c59`、`demo_tenant=false`、`status=draft`、数量 12、facts/payload 摘要、来源 `profit / r5-golden-1/shop-a/2026-10`。
- 确认：`POST .../confirm`（200）→ 回执 `task_id ab092fa3-e4b7-44cf-9f0d-19dfd6960293`、
  `approval_id c2df1292-03a5-4c4f-ac47-603956856a96`、`execution_id f68cedfe-6d7e-4a18-9c40-b88eb93fa014`、
  `item_id 5595b486-c336-4b18-b9df-4a449724ef4e`；页面逐项显示。
- 回读：独立只读 `GET /actions/drafts/{id}` → `status=confirmed`；`GET /actions/confirmations/{key}` → `CONFIRMED`（与页面“草稿状态（回读）/原键查询状态”一致）。
- 三视口：卡片阶段与回读阶段 `document.documentElement.scrollWidth` = `body.scrollWidth` = `innerWidth`（1440/1280/390，均无横向溢出）；卡片、店铺选择、回读区域在各视口可见；1440 完成全链，390 下完成一次“清空本次会话”交互。
- 截图（完整 sha256 见对应 JSON）：`g1-card-{1440,1280,390}.png`、`g1-readback-{1440,1280,390}.png`。

### A5-G2 身份/状态清理

- 切店：创建后切到 B → 卡片、草稿编号、确认按钮立即消失；切回 A 不恢复旧草稿。
- 退出：先制造一条真实 pending（拦截 confirm 触发网络失败 → “未决的原确认” + 1 个 sessionStorage 键），点退出 → 回到登录，`commerceops-r5-pending:*` 键 **0 个**，草稿编号不可见。
- 撤权：重新登录并创建草稿后，服务端关闭店铺 A 的 grant（0005 触发器递增 `auth_version`）→ 页面 focus 重新校验 → 401 清空并回登录；草稿/回读/键均不可见；测试收尾恢复 grant。
- 过期：服务端把草稿置为已过期（`expires_at` 过去时）→ confirm 返回 **410 `DRAFT_EXPIRED`**（trace `bad34814-190d-47e0-8d5b-57d587e4d657`）→ 固定文案、无回读/未决面板、键 0 个，确认/拒绝按钮隐藏并显示“服务端已判定该草稿过期”。
- 未知：confirm 被中断 → 仅 1 次 POST，保留“未决的原确认”；只读核对返回 `UNKNOWN`，不重发（POST 计数仍 1）。
- “旧草稿不得用旧权限提交”：提交前重新 GET context + GET draft，校验身份指纹、`draft.principal_id/organization_id/shop_id`、operator 授权与 `status=draft`；请求体使用刚回读的 `facts_hash/plan_version`；服务端逐请求复核（A4）。单元测试覆盖身份/店铺/状态不匹配。

### A5-G3 来源、失败与 demo

- 来源：卡片显示 `source_refs`（kind/ref）、`facts_hash`、`payload_digest`、`plan_version`、创建/到期时间、`approval_ref`；非 demo 草稿不显示 demo 徽标。
- 拒绝：需原因（空原因被本地校验拦下）；拒绝回执 `decision=reject` 且四个链接为 null，页面显示“服务端未提供（拒绝无任务）”，回读 `REJECTED`，卡片 `rejected`。
- demo：demo 租户（`business.v4_demo_tenants`）下创建的草稿 `demo_tenant=true`，卡片显示 `demo_tenant` 徽标（服务端判定，前端不推断）。
- 预算/失败可见：`模型未启用（G5 NOT_RUN）/ 模型预算 未启用 / 页面权威状态 无` 固定展示；错误显示本地固定文案 + 服务端 `trace_id`；不显示服务端 `safe_message`。
- 无前端权威状态：严格客户端只接受合同内形状（envelope/draft/receipt/lookup 全部逐字段校验），非法响应拒绝渲染；写请求的 5xx/网络/非法响应归类 `unknown` 并保留原键；查询响应非法归类 `rejected`。单元测试 19 条覆盖。

## 3. 失败与 NOT_RUN（单列）

1. **N01 live：NOT_RUN**。原因：`run_c09_n01` 需要专用 30 分钟窗口并重写仓库内 **tracked** 的 `frontend/evidence/p4-c09/n01/*` 输出（A5 白名单外）；A5 未改 backend/console/CI/N01 路径。合入 CI 时由既有 n01-web job 执行。已跑 V4 Web 13、B04 8、contract 90、纯测试 93 作为替代回归。
2. **`next build` 首次调用 exit 1（`SecurityFatalError`，Next 安全公告提示要求重试）**：同一源码、同一命令重试 exit 0（`Compiled successfully`）。属于 Next 16.4.2 的 advisory 行为，A5 无权改锁文件/依赖；合入 CI 可能同样需要处理，已列为本包风险。
3. 开发迭代中已修复、未签任何 Gate 的失败（最终树已全绿）：
   - 构建：CSS Module 纯选择器错误（`a[aria-disabled]`）→ 改为类；
   - 首次 live：确认/拒绝回调缺少 `draft` 依赖导致点击后不发请求（stale closure）→ 补依赖；
   - 过期夹具：草稿身份触发器 `r5_draft_guard` 与 `CHECK(expires_at>created_at)` 拒绝直接改 `expires_at` → 同一事务内临时禁用触发器并同步 `created_at`（仅仓库外 harness）；
   - 登录限流：同账号 5 次/300s（`login_account_limit`）导致第 6 次登录 429 → 每个用例独立账号；
   - 证据脚本：strict mode 重复文本（明细改 region 作用域）、回读等待抢先匹配确认前 GET（改为确认后独立只读请求）。
4. 就绪探针在 API 日志留下一次 `h11 LocalProtocolError`（`urlopen` 读到响应头即关闭连接，属客户端探针行为）；浏览器用例无该错误、6/6 通过。

## 4. 改动文件对照白名单（`09b8a7a..e7da967`，19 个新增文件）

| 路径 | 白名单 |
|---|---|
| `frontend/app/r5/[[...path]]/page.tsx` | `frontend/app/r5/**` |
| `frontend/components/v4/r5-app.tsx`、`r5-home.tsx`、`r5-workspace.tsx`、`r5-ui.tsx`、`r5.module.css` | `frontend/components/v4/**`（新增，未改既有组件） |
| `frontend/lib/r5-client.ts`、`r5-session.ts`、`r5-state.ts`、`r5-pending.ts`、`r5-routes.ts`、`r5-types.ts` | `frontend/lib/r5-*` |
| `frontend/v41-e2e/r5.live.spec.ts`、`r5.playwright.config.ts` | `frontend/v41-e2e/**`（仅新增 R5 用例/配置） |
| `frontend/v41-tests/r5-*.test.mjs`（4 个） | `frontend/v41-tests/**` |
| `docs/r5/A5_DESIGN.md`、`docs/r5/A5_EVIDENCE.md` | `docs/r5/A5_*` |

未修改：`backend/**`、`workflows/**`、`migrations/**`、`.github/workflows/**`、锁文件、`.gitleaks.toml`、`AGENTS.md`、`docs/STATUS.md`、CI/Compose、既有 V4 业务页/`shell.tsx`。
仓库外测试脚手架：`/tmp/r5-a5-20261128/{seed.py,control.py,run_evidence.py,probe.py,diag.mjs}`（副本在证据目录 `harness/`），仅用于自有 PG 演示/撤权/过期触发，不属产品代码。

## 5. 资源清理（2026-11-28，台北）

| 项 | 状态 |
|---|---|
| 容器 `r5a5-20261128-pg` | **Exited (0)** |
| 卷 `r5a5-20261128-pgdata` | 保留（按 A4 惯例，未删除） |
| 端口 13000 / 18081 / 18082 | 无监听 |
| 临时凭据 `pg-pass`/`app-pass`/`csrf-secret`/`nonce-secret`/`env.json`/`web-config.json` | 已删除（harness 收尾自动删除） |
| 残留进程 | 无（`run_evidence/control` 无匹配） |
| 仓库外脚本/日志/截图 | 保留于证据目录（无凭据；`env.json` 未复制） |
| 未 push / 未建 PR / 未触 CI / 未调用真实模型/平台/真实数据 | 已遵守 |

## 6. 未解决项与已知限制

1. N01 未在本地运行（§3.1）；V4 phase4/phase5 UI 套件未在本机重跑（它们依赖各自的私有服务配置；本包未改相关代码）。
2. **后端缺口（记录，不阻塞 A5）**：V4 demo 会话 cookie `commerceops_v4_demo` 作用域 `/api/v4` 且为独立 Store，浏览器不会将其发往 `/api/v5`；A5 使用既有 M3 Web 会话（同一 `business.principals`），未桥接两套会话、未改后端。若产品要求“V4 演示身份直接进 R5”，需另立后端任务。
3. 创建草稿无请求键/列表端点：创建结果未知时不可原键核对（A4 合同），A5 如实提示且不自动重发。
4. 工作项完成/关闭不在 A5（`ItemStore` 只认 M1 kind）；R5 无 reset；均按 A4 证据保留。
5. `next build` 的安全公告重试行为可能影响 CI（§3.2），需 S0/审查知悉，A5 不自行升级依赖。

## 7. 下一步建议

1. `r5-a5-review` 在独立只读环境核对 `e7da967`（tree `6735d3f`）源码、白名单与证据；特别复核：`decide` 依赖闭包、撤权/过期清理路径、严格响应校验与“无前端权威状态”边界。
2. 名称建议：独立审查如发现问题，由作者在本分支追加修复提交并重跑受影响的 Gate；不 push/不建 PR。
3. 合并与 N01 由 S0 按后续授权处理；G5（真实模型）仍为独立窗口。

---

## 8. 修复轮（review `e7da967`：P1-A5-01 + P2-A5-01/02/03/04/06/07/08）

**受测代码 SHA**：`bf728268f911f20bb98fc1008077387a007359a4`（tree 见增量报告；其后仅 docs-only）
**证据目录（仓库外）**：`~/Library/Application Support/Claude-3p/side-session-notes/local_2a62ea43-16a3-4b1a-a27f-f880f093ad8f/a5_evidence_bf72826/`

| 项 | 修复 | 证据 |
|---|---|---|
| P1-A5-01 | `page.tsx` 先落 `endpoint`/`localHttp` 变量再调用 `approvedApiOrigin`；行为不变 | `scan_secrets`：**dir 0 / index 0**；git 历史残留见 §8.1 |
| P2-A5-01 | 401/403 仅清可见作用域（draft/receipt/selectedShop/session），**保留按身份作用域 pending**；退出才全清；文案区分服务端未确认终止 | live 用例 7：abort 产生 pending（1 键）→ revoke-session → 401 回登录（仍 1 键、草稿不可见）→ 同账号重登 → 选店后“未决的原确认”重现 → 只读 lookup `UNKNOWN`（`request_key 12216afb…`，POST 不重发） |
| P2-A5-02 | 店铺 `<select>` 在 busy/draftBusy 时禁用；确认/回读 await 后经 `stillCurrentInScope`（会话 principal+auth_version、selectedShop、operator grant）丢弃迟到结果 | 纯函数单测 8 分支（身份/版本/店铺/授权/session 空）；迟到 200 分支代码走查 |
| P2-A5-03 | 登出失败文案：“本地已清空；服务端会话未能确认终止…” | 代码走查 |
| P2-A5-04 | `sku_key` 上限 96→97（`text(...,1,97)`、表单 `maxLength=97`） | 单测：97 接受、98 拒绝 |
| P2-A5-06 | 新增 `frontend/v41-tests/r5-session.test.mjs`（csrf/login/session/logout 解析与错误映射、桩 fetch） | 4 例通过 |
| P2-A5-07 | 卡片标签改“草稿计划版本”，并注明确认后计划版本由服务端决定 | 视觉/代码走查 |
| P2-A5-08 | 未就绪时“进入主会话”改为非交互 `<span aria-disabled>`，键盘不可激活 | 代码走查 |
| P2-A5-05 | 三视口完整交互仍是证据限制（未新增 390/1280 全链） | 维持原限制记录 |

### 8.0 修复轮 Gate（绑定 `bf72826`）

| Gate | 命令 | 退出码 | 计数 | 耗时 |
|---|---|---:|---|---:|
| live | `R5_SOURCE_SHA=bf72826 uv run … run_evidence.py`（7 用例） | 0 | **7 passed / 0 failed** | Playwright 14.8s |
| 纯测试 | `node --test frontend/v41-tests/*.test.mjs` | 0 | **99 passed / 0 failed**（R5 25） | 0.46s |
| typecheck | `npm --prefix frontend run typecheck` | 0 | — | — |
| build | `npm --prefix frontend run build` | 首跑 1（SecurityFatal 提示）/重试 0 | `Compiled successfully` | — |
| V4 Web | `npm --prefix frontend run test:web` | 0 | 13 passed | 15.8s |
| B04 | `playwright test --config playwright.b04-offline.config.ts` | 0 | 8 passed | 27.0s |
| contract | `npm --prefix frontend run test:contract` | 0 | 90 passed | 7.5s |
| schema | `npm --prefix frontend run check:read-schema` | 0 | 匹配 | — |
| docs | `uv run --frozen python -m scripts.check_docs` | 0 | 374 files / 0 errors | — |

修复轮 live 关键值：draft `c415fad6…` → 回执 `task 20720b94… / approval d9e94835… / execution 524f9f4c… / item ff5b06fc…`，回读 `confirmed`/`CONFIRMED`；过期 trace `3cf2b459…`；三视口 `scrollWidth=innerWidth`（1440/1280/390）。截图与 JSON 在 `a5_evidence_bf72826/`。

### 8.1 密钥扫描（P1 已关闭）

- 补充单：`CONSTRUCTION_AUTHORIZATION_ADDENDUM_A5_SCAN_HISTORY_2026-11-28.md`（裁决 A：精确白名单；仅允许 `scripts/scan_secrets.py` 与 `scripts/gitleaks_rules.json`，不重写历史、不改规则/其他 scope）。
- 代码点：`page.tsx` 先落变量再调用（`99946a5`）；同轮新引入的同类行改净（`0bf6502`、`bf72826`）。
- 历史例外（commit `31650ae`）：4 条**精确** fingerprint 加入 `APPROVED_TEST_HISTORY`（非文件/正则批量），行/声明 hash 取自 `git show <commit>:<path>`，match hash 为扫描器 `--redact=100` 的 Match：
  1. `6a4f90f…` · `frontend/app/r5/[[...path]]/page.tsx:14`（declaration 13）
  2. `fea90c9…` · `frontend/lib/r5-state.ts:43`（declaration 42）
  3. `fea90c9…` · `frontend/v41-tests/r5-session.test.mjs:14`（declaration 12）
  4. `fea90c9…` · `frontend/v41-tests/r5-session.test.mjs:43`（declaration 41）
- `scripts/gitleaks_rules.json` 按固定流程 `uv run --frozen python -m scripts.vendor_gitleaks_rules <官方 v8.30.1 配置>` 重建（上游 SHA256 `e163e5…` 校验通过）；`.gitleaks.toml` 未变。
- 复跑 `uv run --frozen python -m scripts.scan_secrets`：**dir findings=0（exit 0）/ index findings=0（exit 0）/ git findings=2172、reviewed 2172、blocking=0（exit 0）**。

### 8.2 修复轮资源

容器 `r5a5-20261128-pg` Exited(0)；卷保留；13000/18081/18082 关闭；临时凭据已删除；回归套件改写的 tracked `frontend/evidence/**` 已恢复，工作树 clean；未 push/PR/CI/模型调用。

---

## 9. Agent 端点接入轮（补充单 `A5_AGENT_2026-12-02`）

**受测代码 SHA**：`7ea20cf`（tree `2c00d56`；其后仅文档）｜**分支**：`codex/r5-a5-agent-20261202`
**依据**：A5 尖端 `6fdeec1` + M-04 `13d0947`（merge `0b88dc1`）
**完整设计、Gate 细节与限制**：[A5_AGENT.md](A5_AGENT.md)
**证据目录（仓库外）**：`~/Library/Application Support/Claude-3p/side-session-notes/local_2a62ea43-16a3-4b1a-a27f-f880f093ad8f/a5_evidence_agent_7ea20cf/`

| Gate | 命令 | 结果 |
|---|---|---|
| A5-M1 | `R5_SOURCE_SHA=7ea20cf uv run --frozen python /tmp/r5-a5-agent-20261202/run_evidence.py`（自有 PG→API（离线 stub）→Next→Playwright） | **1 passed**（2.4s） |
| A5-M2 | 同 harness phase 1（API 无 Agent 部署） | **1 passed**（3.1s） |
| A5-M3 既有 A5 live | 同 harness phase 2（`r5.live.spec.ts`） | **7 passed**（15.1s） |
| 纯测试 | `node --test frontend/v41-tests/*.test.mjs` | **105 passed / 0 failed** |
| typecheck / build | `npm --prefix frontend run typecheck` / `run build` | 0 / 首跑 advisory exit 1、重试 0（`Compiled successfully`） |
| V4 Web / B04 / contract / schema | `test:web` / `b04-offline` / `test:contract` / `check:read-schema` | **13 / 8 / 90 passed**、schema 0 |
| 文档 | `uv run --frozen python -m scripts.check_docs` | 见下方本轮复跑 |

- **A5-M1**：`status=complete`、`evidence_mode=offline_stub`、`tool_calls=2`、两域
  `inventory/orders`、claims 2 条（引用=evidence_refs）、`model_calls=3`、`elapsed_ms=132`；
  三视口 `scrollWidth=innerWidth`（1440/1280/390）；“进入草稿/确认（人工）”后草稿创建 200。
- **A5-M2**：503 `MODEL_NOT_ENABLED`（无 `status` 字段）；横幅“模型未启用”，无结果卡；
  首次失败后 800ms 内 POST 计数 1（无自动重试），手动重试后计数 2。
- **已知缺口**：A4 context 未下发 `external_shop_key`，`shop_key` 为显式请求输入（样例预填），
  服务端复核授权；如需自动映射应由后端另立任务（详见 A5_AGENT.md §2.1）。
- **NOT_RUN**：N01 live（同 §3.1 原因）；真实模型 live（U-01 未配置）；Hosted/push/PR/生产。
- **资源**：容器 `r5a5agent-20261202-pg` Exited(0)、卷保留；13100/18181/18182 关闭；临时凭据删除；
  harness 副本在证据目录；未 push/PR/CI/模型调用。

---

## 10. A5D 依赖升级（next 16.4.6，清 audit）

**受测代码 SHA**：`c5e2d90`（tree `3d95734`；其后仅文档）｜**授权**：
`CONSTRUCTION_AUTHORIZATION_ADDENDUM_A5D_NEXT_2026-12-03.md`（APPROVED）
**证据目录（仓库外）**：`~/Library/Application Support/Claude-3p/side-session-notes/local_2a62ea43-16a3-4b1a-a27f-f880f093ad8f/a5_evidence_agent_c5e2d90/`

| 项 | 升级前 | 升级后 |
|---|---|---|
| `next` | 16.4.2 | **16.4.6** |
| `npm audit --audit-level=low` | exit 1，1 moderate（next 16.0.0–16.4.4，7 条 GHSA，fix=16.4.6） | **exit 0，found 0 vulnerabilities** |
| `@next/env` / 8 个 `@next/swc-*` | 16.4.2 | 16.4.6（仅 next 传递依赖，同步升级） |

锁文件最小化（A5D-G3）：对比升级前后 `package-lock.json`，变更/新增/删除包共 10 个
（`next`、`@next/env`、`@next/swc-{darwin-arm64,darwin-x64,linux-arm64-gnu,linux-arm64-musl,
linux-x64-gnu,linux-x64-musl,win32-arm64-msvc,win32-x64-msvc}`），无新增/删除条目，无其他依赖漂移；
无 16.4.6 兼容性修正（typecheck/build/全部测试一次通过）。

| Gate | 命令 | 结果 |
|---|---|---|
| A5D-G1 | `npm audit --audit-level=low` | **0 vulnerabilities**（exit 0） |
| A5D-G2 typecheck | `npm --prefix frontend run typecheck` | 0 |
| A5D-G2 build | `npm --prefix frontend run build` | 0（首跑即过，安全公告不再阻断；路由含 `/r5/[[...path]]`） |
| A5D-G2 contract | `npm --prefix frontend run test:contract` | **90 passed**（8.3s） |
| A5D-G2 V4 Web | `npm --prefix frontend run test:web` | **13 passed**（17.2s） |
| A5D-G2 B04 | `playwright test --config playwright.b04-offline.config.ts` | **8 passed**（27.4s） |
| A5D-G2 agent live | `R5_SOURCE_SHA=c5e2d90 uv run --frozen python /tmp/r5-a5-agent-20261202/run_evidence.py` | **M2 1 / M1 1 / 既有 A5 套件 7 passed** |
| A5D-G2 纯测试 | `node --test frontend/v41-tests/*.test.mjs` | **105 passed / 0 failed** |
| 文档 | `uv run --frozen python -m scripts.check_docs` | 见本轮复跑 |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | dir 0 / index 0 / git blocking 0 |

升级轮 live 关键值（绑定 `c5e2d90`）：A5-M1 `complete`/`offline_stub`、`tool_calls=2`、两域
`inventory/orders`、claims 2 条（引用=evidence_refs）、`model_calls=3`、`elapsed_ms=299`、
`trace_id=2d7565…`；三视口 `scrollWidth=innerWidth`；A5-M2 503 `MODEL_NOT_ENABLED`、
首次失败后无自动重试、手动重试计数 2。

未改业务逻辑/后端，未 push/PR/CI，零真实模型调用；回归改写的 tracked `frontend/evidence/**` 已恢复。

---

## 11. SCAN-PINS：历史锚定测试同步 A5 已签 4 条指纹

**授权**：`CONSTRUCTION_AUTHORIZATION_ADDENDUM_SCAN_PINS_2026-12-03.md`（APPROVED）
**受测代码**：`492da57`（tree `501c2bc`，分支 `codex/r5-a5-agent-20261202`）；
本批仅改 4 个测试文件与本证据节，未 push。

### 11.1 修复前失败清单（本批实跑）

命令：`uv run --frozen python -m pytest tests/test_v4_scan_compat.py
tests/test_pr53_scan_anchor.py tests/test_m3_scan_compat.py tests/test_quality_gates.py -m offline -q`

结果：**10 failed, 566 passed in 880.20s**，与集成预检（`095dbbb`，tree `501c2bc`；
5010 passed / 11 failed，其中 10 个本组锚定 + 1 个 tzdata）分层一致：

| # | 失败测试 | 原因 |
|---|---|---|
| 1 | `test_v4_scan_compat.py::test_exact_dir_index_native_and_history_derivation` | `APPROVED_TEST_HISTORY` 计数 20→24 与 `historical_findings` 增量未同步 |
| 2 | `test_v4_scan_compat.py::test_preflight_all_exact_snapshots_and_preserved_config` | `historical_findings` 增量未同步 |
| 3 | `test_v4_scan_compat.py::test_discovery_metadata_preserves_exact_history_and_only_moves_fixed_spans` | 同上 |
| 4 | `test_v4_scan_compat.py::test_legacy_single_delta_preserves_all_existing_bindings` | 同上 |
| 5 | `test_v4_scan_compat.py::test_r2_old_exact_metadata_and_copy_bindings_preserved` | 同上 |
| 6 | `test_v4_scan_compat.py::test_9727_metadata_is_one_position_and_one_blob_only` | 同上 |
| 7 | `test_v4_scan_compat.py::test_final_enum_preserves_rules_and_all_previous_approvals` | 增量未同步 + `scan_secrets.py` 字节锚点仍指向 `5f103e6` |
| 8 | `test_pr53_scan_anchor.py::test_pr53_metadata_is_one_anchor_only` | `after == before` 未容纳 `historical_findings` 增量 |
| 9 | `test_m3_scan_compat.py::test_m3_sources_are_pinned_and_missing_source_fails_closed` | 计数 20→24 未同步 |
| 10 | `test_quality_gates.py::test_approved_actual_history_findings_are_exact_and_git_only` | 计数 20→24 未同步 |

tzdata 基线（`test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold`）
为外部环境问题，不在本批范围。

### 11.2 期望同步（只添加 A5 已签指纹，不放宽断言）

4 条精确指纹（`scripts/scan_secrets.py` `APPROVED_TEST_HISTORY` 末四条，逐字节核对）：

| rule | source_commit | path | reported_line |
|---|---|---|---|
| generic-api-key | `6a4f90fcedab1c34a68f15ccfb692096b01d291e` | `frontend/app/r5/[[...path]]/page.tsx` | 14 |
| generic-api-key | `fea90c993acbdf9513ed643e937b685fb169b787` | `frontend/lib/r5-state.ts` | 43 |
| generic-api-key | `fea90c993acbdf9513ed643e937b685fb169b787` | `frontend/v41-tests/r5-session.test.mjs` | 14 |
| generic-api-key | `fea90c993acbdf9513ed643e937b685fb169b787` | `frontend/v41-tests/r5-session.test.mjs` | 43 |

| 文件 | 改动 |
|---|---|
| `tests/test_v4_scan_compat.py` | 新增 `APPROVED_A5_SCAN_HISTORY`（4 条完整记录）与 `approved_history_growth()`；计数 20→24；6 处 `historical_findings` 精确增量断言；`scan_secrets.py` 字节锚点由 `5f103e6` 更新为 A5 补充单提交 `31650ae`（`.gitleaks.toml` 仍锚定 `5f103e6`） |
| `tests/test_pr53_scan_anchor.py` | 新增同源 `APPROVED_A5_SCAN_HISTORY`；`after == before` 前要求 `historical_findings` 恰为 `before + 4 条`；PR53 锚点仍恰一个 |
| `tests/test_m3_scan_compat.py` | `APPROVED_TEST_HISTORY` 计数 20→24 |
| `tests/test_quality_gates.py` | 计数 20→24；历史行绑定参数化由 `range(3, 20)` 扩为 `range(3, 24)`，覆盖新增 4 行 |

未改 `scripts/scan_secrets.py`、`scripts/gitleaks_rules.json`、`.gitleaks.toml` 或生产代码；
未新增白名单；断言仅做精确增量，无删除或放宽。

### 11.3 结果

| Gate | 命令 | 结果 |
|---|---|---|
| SP-G1 定向 | 上述 4 文件 `pytest -m offline -q` | **580 passed**（0 failed）in 1048.84s；较修复前 566 passed 增加 4 个新增参数化行 |
| SP-G2 全量 | `uv run --frozen python -m pytest -m offline -q` | **1 failed, 5024 passed, 822 deselected** in 1382.81s；唯一失败为 tzdata 基线 `test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold` |
| SP-G3 无弱化 | 逐条 diff | 只添加 4 条已签指纹与计数同步，无断言删除/放宽 |
| 文档 | `uv run --frozen python -m scripts.check_docs` | Markdown 375 files, errors=0（含 `git diff --check`） |
| 敏感扫描 | `uv run --frozen python -m scripts.scan_secrets` | dir 0 / index 0 / git blocking 0（reviewed false positives 2172，含 A5 4 条） |
