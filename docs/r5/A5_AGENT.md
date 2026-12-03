# R5 A5 · 接入真实 Agent 端点（M-04）设计与证据

**分支**：`codex/r5-a5-agent-20261202` ｜ **工作区**：`commerceops-agent-r5-a5b`
**基点**：A5 尖端 `6fdeec1` + M-04 `13d0947`（merge `0b88dc1`）
**授权**：`CONSTRUCTION_AUTHORIZATION_ADDENDUM_A5_AGENT_2026-12-02.md`（APPROVED）
**受测代码 SHA**：`7ea20cf`（tree `2c00d56`；其后仅文档）
**范围**：只改前端；后端、M1–M4 语义、权威数值与权限边界不改；零真实模型调用。

---

## 1. 端点与严格解析

`POST /api/v5/r5/agent/turns`（M-04）：

- 请求 `{shop_key, question(1–2000), period_from, period_to, skus?(≤20)}`；
  会话/Origin/CSRF/店铺授权沿用 A4 `_boundary`（`commerceops_session` + `X-CSRF-Token`）。
- 成功响应 `schema_version="r5-agent-v1"`：`status/run_id/model_calls/tool_calls/scanned_rows/
  evidence_mode/traces[{tool_call_id,name,args_hash,domain,based_on,result_ref}]/claims[{kind,refs}]/
  evidence_refs/budget{model_calls_limit,tool_calls_limit,elapsed_ms}/stop_reason/observer_error/
  server_time/trace_id`；**不含 results/权威数值**。
- 失败信封沿用 `r5-action-v1`（`error.code`），状态码 `401/403/404/409/422/503`。

前端 `r5-client.ts` 的 `agentTurn()` 逐字段严格解析：15 个顶层键、trace/claim/budget 的固定键集、
`status∈10`、`evidence_mode∈{offline_stub,actual_provider}`、`claims` 的 fact=1/compare=2 元数、
`args_hash` 64 hex、计数上限；**未知/缺失/越界字段一律 `INVALID_RESPONSE` 拒绝渲染**。
Agent turn 是只读请求：网络/5xx/合同不符都归类 `rejected`（无业务写入，可安全手动重试），
`503 + error.code=MODEL_NOT_ENABLED` 由 `modelNotEnabled()` 单独识别。

## 2. UI 行为（`r5-workspace.tsx`）

| 状态 | 展示 |
|---|---|
| 初始 | 横幅“Agent 未调用”：真实模型默认未启用；提交后由后端返回 `evidence_mode` |
| 提交中 | 按钮“Agent 运行中…”，店铺选择禁用；不自动重试 |
| `complete/其他 status` | 结果卡：状态、evidence_mode、run_id、模型/工具调用 `x/limit`、扫描行数、服务端耗时、stop_reason/observer_error、工具轨迹（name+domain+result_ref）、claims 与 evidence_refs 数量及逐条引用、服务端时间 |
| `offline_stub` | 结果卡与横幅标识“离线 Agent”（非真实模型） |
| `actual_provider` | 标识“真实模型”（受 U-01 窗口/预算约束） |
| 503 `MODEL_NOT_ENABLED` | 横幅“模型未启用：本次提问未生成任何回答”；无结果卡；手动重试按钮 |
| 其他失败 | 本地固定文案 + 服务端 trace；手动重试按钮；不自动重发 |
| `complete` 后 | “进入草稿/确认（人工）”按钮：滚动/聚焦既有草稿面板；草稿仍手工填写，绝不回填 Agent 结果 |

延迟响应经 `stillCurrentInScope`（会话 principal+auth_version、店铺、operator 授权）丢弃；
退出/会话失效/撤权/切店清空 Agent 结果与错误。横幅 `role=status` 固定可访问名
“Agent 模型状态”，供测试与读屏器区分于 `Notice`。

### 2.1 `shop_key` 的来源（已知缺口，未改后端）

A4 `/actions/context` 只下发 `shop_id(UUID)/role/timezone/currency`，**未下发
`external_shop_key`**；M-04 端点却以 `external_shop_key` 作为 `shop_key`。前端不推导、不写死
权威映射，因此把 `shop_key` 作为**显式请求输入**（演示样例预填 `shop-a`），由服务端按会话重新
复核店铺授权（403/404/503 均可能）。后续如需自动映射，应由后端在 context 中下发该键，另行授权。

## 3. 改动文件（对照授权 §3 白名单）

| 路径 | 内容 |
|---|---|
| `frontend/lib/r5-types.ts` | `R5AgentTurn`/`R5AgentTrace`/`R5AgentClaim`/`R5AgentBudget`/`R5AgentForm` 等严格类型（无 any） |
| `frontend/lib/r5-client.ts` | `agentTurn()`、严格解析、`modelNotEnabled()`；`#send` 支持固定 schema |
| `frontend/lib/r5-state.ts` | `validateAgentForm()`/`agentTurnBodyFromForm()`、`MODEL_NOT_ENABLED` 固定文案 |
| `frontend/components/v4/r5-app.tsx` | `runAgentTurn` 状态与作用域守卫、重试输入 |
| `frontend/components/v4/r5-workspace.tsx` | Agent 表单/结果卡/横幅/草稿入口、侧栏状态 |
| `frontend/components/v4/r5.module.css` | 横幅 tone 变体 |
| `frontend/v41-tests/r5-client.test.mjs`、`r5-state.test.mjs` | 解析/错误映射/503/表单校验单测 |
| `frontend/v41-e2e/r5-agent.live.spec.ts`、`r5-agent.playwright.config.ts` | A5-M1/M2 live 用例 |
| `frontend/v41-e2e/r5.live.spec.ts` | 首屏横幅断言更新为“Agent 未调用”（语义随授权变更） |
| `docs/r5/A5_DESIGN.md`、`A5_AGENT.md`、`A5_EVIDENCE.md` | 设计/证据 |

未改：`backend/**`、`workflows/**`、`migrations/**`、CI、锁文件、既有 V4 业务页、`.gitleaks.toml`。

## 4. Gate（绑定 `7ea20cf`，tree `2c00d56`）

| Gate | 命令 | 结果 |
|---|---|---|
| A5-M1 | `R5_SOURCE_SHA=7ea20cf uv run --frozen python /tmp/r5-a5-agent-20261202/run_evidence.py`（自有 PG→API(offline stub)→Next→Playwright） | **1 passed**（2.4s） |
| A5-M2 | 同上 phase 1：API **无** Agent 部署 → 同一 spec | **1 passed**（3.1s） |
| A5-M3 既有 A5 live | 同 harness phase 2：`r5.live.spec.ts` | **7 passed**（15.1s） |
| 纯测试 | `node --test frontend/v41-tests/*.test.mjs` | **105 passed / 0 failed** |
| 类型 | `npm --prefix frontend run typecheck` | 0 |
| 构建 | `npm --prefix frontend run build` | 首跑 advisory exit 1 / 重试 0，`Compiled successfully`（含 `/r5/[[...path]]`） |
| V4 Web | `npm --prefix frontend run test:web` | **13 passed** |
| B04 offline | `playwright test --config playwright.b04-offline.config.ts` | **8 passed** |
| 契约 | `npm --prefix frontend run test:contract` | **90 passed** |
| Schema | `npm --prefix frontend run check:read-schema` | 0（全部冻结 schema 匹配） |
| 文档 | `uv run --frozen python -m scripts.check_docs` | 见 §6（本轮复跑） |

### 4.1 A5-M1 关键值（真实 API/PG，离线 stub）

- 请求：`shop_key=shop-a`，问题“分析 2026-10 期间的库存与订单情况”，期间 `2026-10-01..2026-10-31`，skus 留空（服务端使用夹具商品键）。
- 响应：`status=complete`、`evidence_mode=offline_stub`、`model_calls=3`、`tool_calls=2`、
  `scanned_rows=8`、`budget.elapsed_ms=132`、`stop_reason=null`、`run_id=6fe77b05…`、`trace_id=0e9f4038…`。
- 轨迹两域：`commerce.read_inventory/inventory`、`commerce.read_orders/orders`（均含 `result_ref`）。
- claims 2 条（均 `fact`，各 1 引用），引用集合与 `evidence_refs` 完全一致；
  UI 逐条显示 name/domain/引用与 `claims 2 条 · evidence_refs 2 个`。
- 结果卡在三视口（1440/1280/390）`document.documentElement.scrollWidth == innerWidth == body.scrollWidth`（无横向溢出）。
- 点击“进入草稿/确认（人工）”后，草稿面板获得焦点；随后“填入演示样例→生成结构化草稿”返回 200
  （草稿 `b1ba8bc7…`，`status=draft`），证明人工流程未被 Agent 结果污染。

### 4.2 A5-M2 关键值（无 Agent 部署）

- `POST /agent/turns` → **503**，body `error.code=MODEL_NOT_ENABLED`（`trace_id=4334d407…`），无 `status` 字段。
- UI 横幅显示“模型未启用：本次提问未生成任何回答”，无“Agent 运行结果”卡、无轨迹/claims；
  首次失败后 800ms 内 POST 计数保持 **1**（无自动重试）；点击“重试上一次提问”后计数为 **2**（手动）。

## 5. 失败 / NOT_RUN

1. **N01 live：NOT_RUN**（同 A5 原记录：需要专用 30 分钟窗口并重写仓库内 tracked 证据；
   本包未改 backend/N01 路径）。
2. **真实模型（live）调用：NOT_RUN**（U-01 窗口未配置）；本包全部走离线 stub，未读 key、未发外部请求。
3. `next build` 首跑仍触发 Next 16.4.2 安全公告 exit 1（A5 已记录的环境行为），同一源码重试 exit 0；
   未按公告升级依赖（不在授权范围）。
4. Hosted CI / push / PR / 生产：NOT_RUN（授权禁止）。
5. 证据限制：A5-M1 只覆盖 offline_stub 与 503 两态；`actual_provider` 分支仅代码/解析路径，
   未由真实窗口验证。

## 6. 资源与清理

- 容器 `r5a5agent-20261202-pg`（`commerceops-m3-pgvector:8ee1df0-v1`，127.0.0.1:55444，卷
  `r5a5agent-20261202-pgdata`）测试后停止、保卷；临时口令已删除；端口 13100/18181/18182 无监听。
- 证据原件（仓库外）：`~/Library/Application Support/Claude-3p/side-session-notes/local_2a62ea43-16a3-4b1a-a27f-f880f093ad8f/a5_evidence_agent_7ea20cf/`
  （M1/M2 JSON、截图 sha256、旧 A5 套件证据、harness 副本；无凭据）。
- 未 push / 未建 PR / 未触 CI / 零真实模型/平台调用 / 未改后端。
