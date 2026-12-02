# R5 M-04 后端 Agent HTTP 端点 · 设计

**状态**：本地实现已交付，待独立复核（本文件不代替审查）
**授权**：`00_authorizations/CONSTRUCTION_AUTHORIZATION_M04_AGENT_HTTP_SIGNED_2026-12-02.md`（APPROVED）
**分支**：`codex/r5-m04-agent-http-20261202`｜**基点**：A4 尖端 `09b8a7a`｜**先合并**：A3 尖端 `370a3d6`

---

## 1. 目标与边界

把 A3 已验证的 Agent 引擎（G5 PASS）经 A4 的 `/api/v5/r5` 会话边界暴露为
`POST /api/v5/r5/agent/turns`，使 A5 的 Agent 主会话可走离线 stub（默认）或在 U-01
窗口内走真实适配器。本包只读：不写 approvals/items/executions 或其他业务表，不调用
真实平台/模型（测试固定离线 stub），不 push/PR/CI，不改 M1–M3 业务语义。

## 2. A3 集成与冲突解决

- `git merge 370a3d6`（普通 merge，无 push）。唯一冲突：`application/r5/agent/loop.py`
  的 `tool_denied` 区域。
- 解决：**同时保留** A4 的服务端权限复核（`identity.permits` 失败即停）与 A3 的精确
  原因码。两处 Stop 分别为 `tool_denied.registry`（工具不在注册表/effect 不允许）与
  `tool_denied.permission`（声明权限未获当前身份许可）。
- 新增原因码已登记到 `tests/r5/agent/test_stop_reason_drift_guard.py` 的 `REGISTERED`、
  `docs/r5/A3_DESIGN.md` §4.7，并由 `test_stop_reasons.py::test_tool_denied_permission`
  覆盖（漂移守卫要求每个可达原因码在测试中有引用）。
- A3 合并带入的 G5/窗口/台账语义零改动。

## 3. 端点合同

### 3.1 请求

`POST /api/v5/r5/agent/turns`，`Content-Type: application/json`，沿用 A4 `_boundary`：

- 会话 cookie（`commerceops_session`）→ 401 `SESSION_INVALID`；
- 非 GET 必须 Origin 在白名单且带 `X-CSRF-Token` → 403 `ORIGIN_DENIED`/`CSRF_INVALID`；
- 登录身份须具备任一 R5 角色能力（边界层），店铺级授权在端点内复核。

请求体（`application/r5/agent/http_contracts.py::AgentTurnRequest`，strict + 拒绝多余键）：

| 字段 | 规则 |
|---|---|
| `shop_key` | R5 `ShopKey`：`^[a-z0-9][a-z0-9-]{0,31}$` |
| `question` | 1–2000 字符 |
| `period_from` / `period_to` | ISO 日期，且 `from ≤ to` |
| `skus?` | 每项 `SkuKey`，≤20 且不重复；**缺省用会话上下文 SKU**（见 §5） |

请求体 ≤64 KiB、拒绝重复 JSON 键、拒绝 `NaN/Infinity`；不合法一律 422 `INVALID_REQUEST`。

### 3.2 响应

严格 JSON（`AgentTurnResponse`，字段全集固定）：

```text
{
  schema_version: "r5-agent-v1", server_time, trace_id,
  status, run_id, model_calls, tool_calls, scanned_rows, evidence_mode,
  traces[{tool_call_id,name,domain,args_hash,based_on,result_ref}],
  claims[{kind,refs}], evidence_refs[], budget{model_calls_limit,tool_calls_limit,elapsed_ms},
  stop_reason, observer_error
}
```

不返回 `results`/利润明细/任何权威数值；claims 只携带 evidence 引用，数值由既有 M3 渲染
路径消费。`server_time` 取自 PG 时钟（与店铺授权复核同一事务读）。

### 3.3 店铺与身份

- `shop_key` 映射：`business.shops`（本组织、`adapter_kind='mock'`、`external_shop_key=shop_key`）。
  不存在 → 404 `RESOURCE_NOT_FOUND`；存在但无 operator/approver 授权 → 403 `ACCESS_DENIED`。
- 合成夹具必须与店铺行同源：`external_shop_key` 必须等于夹具店铺键（`fixture.source.shop_id`），
  `currency`/`timezone` 一致，否则 503 `SERVICE_UNAVAILABLE`（fail-closed，不混用来源）。
- 每轮模型决策前、每个已执行调用前后由 `HttpAgentIdentity` 重新读取 PG 当前角色
  （`role_scope`）；撤权即 `access_denied`，已产生结果不再进入下一轮。权限声明
  （`commerce.read` / `r5.profit.read`）仍需服务端复核，声明本身不构成授权。
  会话在轮内被撤销/过期时同按拒绝处理（`access_denied`），不降级为普通错误。

## 4. 模型端口

部署配置 `R5AgentConfig.model_mode`：

- `offline_stub`（默认）：`OfflineStubChooser`，`evidence_mode=offline_stub`，确定性、无网络；
  场景 `cross_domain`（默认，库存+订单两域）或 `profit`（单域利润）。
- `live`：显式配置 `grant/key_file/pricing/ledger` 四路径，且：
  1. `grant.window_status(now) == "ACTIVE"`；
  2. `preflight`（工具集/prompt/key 存在性/pricing/台账）通过；
  3. 首轮 prompt 通过已验证 tokenizer 剖面。
  满足才读取 key 并构造 `ToolCallModelAdapter`（`evidence_mode=actual_provider`）。
- 任何前置不满足 → 503 `MODEL_NOT_ENABLED`，**不降级**为 stub、不伪造
  `actual_provider`；窗口检查先于 pricing/ledger/key，测试断言 key 文件未被创建/读取。
- 真实模型调用仍受 U-01 窗口约束；本包未配置任何 live 窗口，未发起真实请求。

## 5. 数据源与装配

`application/r5/agent/assembly.py`（只读本地文件）：

- commerce 夹具：`Fixture.load(fixture_directory, case)`，清单哈希校验（inventory-v1）。
- 利润夹具：`r5-golden-1` CSV（listings/settlement/costs/shipments），经
  `preview_settlement` + `compute.allocate_freight` + `filter_allocation` 装配为
  `SyntheticProfitSource`；`binding` 取金标 `bundle_sha256`。
- 注册表：`default_registry(MockReadFacade(MockCommerce(fixture)), source)`，固定 4 个
  commerce 工具 + `r5.read_profit`（U-01 §2 模型可见集）。
- 会话上下文 SKU：请求未给 `skus` 时取夹具该店全部商品键（当前 `sku/shop-a/100/p`、
  `sku/shop-a/101/p`）。A5 后续若实现客户端 SKU 选择，由请求显式传入即可。
- 一个部署配置服务一个夹具店铺（当前 `shop-a`）；无规范结算文件的店铺不提供 Agent 数据
  （503），不猜测、不回退其他店铺。

## 6. 部署接线

- `infrastructure/r5_agent_config.py`：`R5AgentConfig` 与严格 `R5AgentDeployment`
  （`schema_version=r5-agent-deployment-v1`，路径必须绝对、无 `..`；启用时夹具/金标目录必需）。
- `infrastructure/r5_agent_runtime.py`：夹具懒加载一次（加锁）、模型端口选择、身份端口。
- `entrypoints/r5_http.py`：`install_r5(..., agent=...)` 在既有 router 上新增路由；无运行时
  配置时端点固定 503 `MODEL_NOT_ENABLED`。
- `entrypoints/api.py`：`create_app(r5_agent_config=...)`；`main()` 读取
  `COMMERCEOPS_R5_AGENT_CONFIG_FILE`（0600 私有配置，复用 `private_bytes`）。

## 7. 未纳入 / 已知限制

- live 模型未在本包触发（无 U-01 窗口）；live 下的跨源 SKU 别名（A3 窗口 6 演示专用）
  未引入端点，模型若以 commerce SKU 调利润工具会按引擎停因处理，不伪造结果。
- 端点不写任何业务表；审计/回执/执行链仍由 A4 草稿确认路径负责。
- Hosted CI、push、PR、main 合并与真实平台调用不在本包。
