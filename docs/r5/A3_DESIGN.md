# R5 A3 Agent 主链设计与合同记录

**基线**：`origin/main = bf77e9a20a103791df96d5c8f65dffa4019cfd79`，2026-11-27T08:04:44Z 重查确认未前进。
**起点**：`aecbf54`（A1/A2 分支尖端，含 `c63f277` 源码）。
**分支**：`codex/r5-a3-agent-20261127`（worktree `commerceops-agent-r5-a3`）。
**授权**：施工授权 A3 签署版（2026-11-27），绑定原件 SHA256 `aca77dd3…34d128`，已核对相符。
**范围**：只做 A3 Agent 主链；A4 及以后不在本包。真实模型调用受 U-01 管，本包 **NOT_RUN**。

---

## 1. 白名单与越界说明

修改只落在授权单第 3 节白名单：

| 路径 | 本包用途 |
|---|---|
| `backend/src/commerceops/application/r5/agent/**` | 新增：合同、注册表、编排、离线 stub |
| `backend/src/commerceops/application/r5/tools.py` | 新增：M3 只读端口适配与利润工具 |
| `backend/src/commerceops/application/commerce/readonly_inquiry_contracts.py` | 仅加法：`ProvenanceKind`/`ProvenanceEntry`/`TurnBudget` 三个新类型 |
| `backend/src/commerceops/application/commerce/readonly_inquiry_service_contracts.py` | 仅加法字段：`ResultPayload` 四字段 |
| `backend/src/commerceops/adapters/model_explanation/**` | 新增 `tool_calls.py` 端口与包导出；`deepseek.py` 未改 |
| `scripts/r5_agent_demo.py` | 新增离线/live 拒绝入口 |
| `tests/r5/agent/**`、`tests/fixtures/r5/agent/**` | 新增测试与夹具 |
| `docs/r5/A3_*` | 本文与证据 |

未修改：`frontend/**`、`workflows/**`、`entrypoints/**`、`application/replenishment/**`、
审批/回执表、`0001–0026` 迁移、`.github/workflows/**`、锁文件、`.gitleaks.toml`、
`AGENTS.md`、`docs/STATUS.md`、CI/Compose；`deepseek.py` 与 M3 既有测试文件零改动。

## 2. 工具注册表（C-05，A3-G2）

每个工具在注册时声明：`name`、`domain`、`effect`、`description`、`input_model`（Pydantic 参数模型）、
`output_name`、`provenance`（允许来源词表）、`permission`、`max_calls_per_turn`、`max_rows_per_call`。

- `effect` 只允许 `read` / `simulate` / `draft`；`write`、`confirm`、`decision`、`resolve`、
  `approve`、`execute`、`delete` 在注册时以固定码 `FORBIDDEN_TOOL_EFFECT` 拒绝；
  工具名含同类动词同样拒绝（`FORBIDDEN_TOOL_NAME`）。
- 注册表默认集合（5）：`commerce.read_products`、`commerce.read_orders`、
  `commerce.read_inventory`、`reports.read`、`r5.read_profit`；全部为 `read`。
- `catalog()` 是模型可见投影：名称/域/effect/描述/权限/输入 schema；不含执行器与内部端口。
- 重复名、未知域、空 provenance、非法预算同样拒绝；被拒工具对模型永不可见。

## 3. 工具信封与利润工具

- 复用 M3 `ToolCall` 判别联合的四个只读调用类型；A3 新增第 5 个成员 `ProfitCall`
  （`name="r5.read_profit"`）。M3 的 `ToolCall`/`CHOICE` 未改，A3 使用自己的
  `AGENT_CHOICE`（`ToolRequest | Final`，`kind` 判别）。
- `ToolRequest`：`tool_call_id`、`called name`、`based_on`（只能引用此前已返回结果的
  `tool_call_id`，越界即 `invalid_response`）、`args`。
- `r5.read_profit` 参数：`shop_key`、`period_from`、`period_to`、可选 `skus`（≤20）；
  实现直接调用 A2 的 `compute.contribution`（`simulation=False`）。输出 `ProfitResult`：
  `tool_call_id`、店铺/来源绑定、`snapshot_id`、`as_of`、`complete`、`quality_flags`、
  `scanned_rows`、`sku_keys`、`sku_labels`、`facts`（净销售/成本/费用/头程/贡献/已知小计/完整性）、
  `provenance`（按 C-01 词表计数）、完整 `ProfitContribution`。PARTIAL 时贡献类事实值为
  `None` 并标 `VALUE_UNKNOWN`，结果仍 `complete=True`（读取成功、事实诚实为未知），
  结果级标 `PARTIAL_CONTRIBUTION`；未知绝不写零。
- 口径（审查 P1-01/P2-02）：`skus=()` 表示**全店**——结算行、成本与全店头程分摊全部保留，
  不得把分摊过滤为空；非空时才按 SKU 过滤结算行/成本，并对每个头程分摊只保留命中的行、
  其余额进 `residual`（不计入已分摊头程）。shop-a 金标：空集 `inbound_freight_allocated=600`、
  `known_subtotal=3500`、`contribution=None(PARTIAL)`；补齐缺失成本后 COMPLETE
  `cogs=3630`、`contribution=-130`（同 600 头程）。
- `ToolSummary.status`（审查 P2-02）：`complete=True` 且无结果级质量标记 → `"ok"`；
  带质量标记（如 `PARTIAL_CONTRIBUTION`）→ `"partial"`。它是**业务质量**投影，
  不是传输状态；未知数值仍以事实 `VALUE_UNKNOWN` 与完整的 `ProfitContribution` 披露。
- C-05 语义：模型端口只收到 `ToolSummary`（结果引用 + 摘要 + 事实 id/值），
  不含 provenance 内部结构；最终数值以 `AgentResult` 中的后端结果为权威。

## 4. 单轮多步编排（A3-G1、A3-G4）

`run_turn(context, chooser, identity, registry, limits, run_id)`：

1. 每轮模型决策前复核身份（登录级），并对此前每个已执行调用再复核；
2. 解析严格 JSON 决策（≤64 KiB、拒绝重复键）；`Final` 的 `evidence_refs` 必须全部来自
   已知事实 id，`claims` 引用集合必须与之相等，compare 规则沿用 M3；
3. `ToolRequest` 逐项校验：工具在注册表、effect 允许、逐工具调用上限、`based_on` ⊆ 已知调用；
   **利润期间必须在上下文期间内（`period_from ≥ context.period_from` 且
   `period_to ≤ context.period_to`），且日期跨度 ≤30 天**，越界在授权后、执行前以
   `invalid_response` 停止；执行前、执行后各复核一次调用级权限（撤权结果不进下一轮）；
4. 结果身份校验（店铺/来源绑定/`tool_call_id`；利润另校验 `shop_key` 与利润来源摘要）、
   SKU 上界 100、订单窗口跨度 ≤30 天、事实 id 全局不重复；
5. 预算上限不得宽于合同：`model_calls ≤ 3`、`tool_calls ≤ 4`、`scanned_rows ≤ 10 000`、
   `deadline ≤ 60s`（`TurnLimits` 构造即拒超限）；工具行容量超限
   （`ToolCapacityExceeded`）与一切超限一律 `budget_exceeded`，不伪装成来源不完整；
   失败响应不携带 `results`/`evidence_refs`/`claims`，但保留已成功调用的轨迹。
6. 轨迹 `AgentTrace`：`tool_call_id`、工具名、域、`args_hash`（参数规范 JSON 的 SHA-256）、
   `based_on`、`result_ref`（结果快照摘要）——第二次调用为何发生可核对。
7. 每个终止点携带**精确原因码**（`AgentOutcome.stop_reason`，格式 `<status>.<site>`，一码一点不合并）。
   `AgentStatus` 词表不变。已登记原因码全集（静态漂移守卫
   `tests/r5/agent/test_stop_reason_drift_guard.py` 会解析 `loop.py` 源码并断言集合一致）：
   - `timeout.before_operation`、`timeout.after_operation`、`timeout.model_port.MODEL_TIMEOUT`、`timeout.exception`；
   - `access_denied.identity`、`access_denied.model_port.U01_NOT_EFFECTIVE`；
   - `budget.model_calls`、`budget.tool_calls`、`budget.tool_repeat`、`budget.skus`、
     `budget.window_span`、`budget.rows_exhausted`、`budget.tool_capacity`、`budget.rows_per_call`、
     `budget.rows_total`、`budget_exceeded.model_port.MODEL_BUDGET_DENIED`、`budget.loop_exhausted`；
   - `tool_denied.registry`、`tool_denied.permission`、`source_incomplete.result`；
   - `insufficient_evidence.no_products`、`insufficient_evidence.empty_refs`、
     `insufficient_evidence.unknown_refs`；
   - `invalid_response.parse`、`invalid_response.unexpected`、
     `invalid_response.model_port.MODEL_PROFILE_DENIED`、
     `invalid_response.model_port.MODEL_UNAVAILABLE`、
     `invalid_response.model_port.MODEL_INVALID`、
     `invalid_response.model_port.MODEL_INPUT_LIMIT`、
     `invalid_response.model_port.MODEL_OUTPUT_LIMIT`、
     `invalid_response.model_port.ADMISSION_FAILED`、
     `invalid_response.choice_kind`、`invalid_response.based_on`、`invalid_response.profit_period`、
     `invalid_response.evidence_duplicate`、`invalid_response.claims_mismatch`、
     `invalid_response.compare`、`invalid_response.fact_duplicate`、
     `invalid_response.result_binding`、`invalid_response.result_skus`、
     `invalid_response.result_windows`、`invalid_response.result_report`、
     `invalid_response.result_profit_binding`。
   防御性分支（在已验证 `TurnLimits`（model≥1）与 U-01 四工具集下不可达，保留以防未来放宽）：
   `budget.loop_exhausted`、`invalid_response.choice_kind`、`invalid_response.result_report`。
   注入可达说明（P2-03）：`budget.tool_calls` 在合同默认（每轮一次工具调用、`tool_calls=4`）下不可达，
   单测通过注入 `TurnLimits(tool_calls=1)` 命中，属注入可达而非防御分支。
8. 可选 `on_choice` 回调：**单参** `on_choice(choice)`，只收到**已解析**的 `ToolRequest | Final`
   （紧跟严格解析之后；不传 context、原始模型文本或提示词）。回调异常被独立 `try/except` 隔离：
   不改变 status/reason，也不静默——以固定码 `CALLBACK_ERROR` 记录到
   `AgentOutcome.observer_error`/`AgentResult.observer_error`，供证据核对。

10. 模型可见时间归一化（批 8）：`ModelWindow`/`ModelOrdersArgs` 允许 naive datetime 并按 UTC 归一化，
    aware 原样保留；`canonical_call` 转为内部 `OrdersCall` 后，内部 `Window` 仍要求 aware（零放宽）。
    其他工具的 args 不受影响。
9. 有界解析容忍（批次 4）：`parse_agent_choice` 只接受两种输入——strip 后整段纯 JSON，
   或恰好一层 ```json 围栏且块外无任何其他字符；块内仍走原严格校验（限长 64 KiB、重复键拒绝、
   schema）。多段围栏、块外散文、其他语言标记、未闭合围栏一律 `invalid_response.parse`。
   解析失败时可选 `diagnostics(ParseFailure)` 回调收到有界证据（`excerpt` ≤2048 字符、
   `error` 为 JSON 错误位置或 pydantic 校验摘要，不含 traceback），每失败一次调用一次；
   回调异常与 `on_choice` 同规则隔离（不影响控制流，记 `CALLBACK_ERROR` 到 `observer_error`）。
G1 场景（离线 stub）：`commerce.read_inventory` →（`based_on=["c1"]`）`commerce.read_orders`。
订单调用的 SKU 集合与 7 天窗口终点均取自库存结果（`sku_keys` 与 `as_of`），
域集合 `{inventory, orders}` 命中“利润/订单/库存”中的两域；测试逐项断言。
P2-01 场景（同轮跨注册表）：`r5.read_profit`（shop-a 全店）→（`based_on=["m1"]`）
`commerce.read_inventory`，域集合 `{profit, inventory}`，证明 R5 与 M3 两类工具可在同一轮
组合；“跨两域”口径指利润/订单/库存三域中任两域，不限于 M3 commerce。

## 5. `ResultPayload` 加法扩展（C-06，A3-G3）

`ResultPayload` 新增 `run_id`、`turn_id`（A-min 固定 1）、`provenance_summary`、`budget`
（`model_calls_limit`/`tool_calls_limit`/`elapsed_ms`）。为同时满足“M3 既有测试不改仍通过”：

- 四字段均为缺省值（`None`/`1`/`()`/`None`）；
- 用 `Annotated[..., SkipJsonSchema()]` + `exclude=True`：**不进 JSON schema、不参与序列化**，
  因此 M3 冻结 schema 等式测试（`test_p6_inquiry_sql_probe`）与 M3 canonical 回执逐字节不变。
  验证：本包改动后 `tests/test_p6_inquiry_service.py`、`test_p6_inquiry_sql_probe.py`
  原样通过（32 passed）。
- A3 的 `AgentResult(ResultPayload)` 子类把四字段改为必须并启用序列化，同时把
  `traces` 收窄为 `AgentTrace`（新增 `r5.read_profit` 名称、域、`based_on`、`result_ref`）、
  增加 `profit_results`，并显式声明 `workflow_version="r5-agent-v1"`、
  `evidence_mode ∈ {offline_stub, actual_provider}`；状态词表与 M3 完全一致（测试断言相等），
  不新增 `success`/`done` 同义词。失败态不得携带结果/证据/陈述；`complete` 时
  `results ∪ profit_results` 必须与轨迹一一对应。
- `AgentResult.stop_reason: str | None = None`（加法）：透传 `AgentOutcome.stop_reason`，
  成功/澄清/不支持时为 `None`；`AgentResult.outcome()` 显式抛错：A3 结果不得静默降级为
  M3 询单 `Outcome`。

## 6. 模型端口

### 6.1 离线 stub（`agent/stub.py`）

确定性脚本化“模型”，无网络、无随机、无时钟：模式 `profit`、`cross_domain`、`mixed`、
`never_final`、`never_final_profit`。输出与真实端口同一严格 JSON 通道，因此 stub 也走
loop 的全部校验；第二个工具的选择逻辑读取第一个结果摘要（SKU/`as_of`/事实引用）。

### 6.2 真实工具调用适配器（`adapters/model_explanation/tool_calls.py`）

- **U-01 闸门**：live 构造必须提供 `U01Grant` 且当前时刻在窗口内，否则 `U01NotEffective`；
  每次 `choose` 前再次检查窗口（窗口过期 → `U01_NOT_EFFECTIVE`）。
  离线探针仅允许显式 `httpx.MockTransport`，标注 `offline_stub`，从不构造真实传输。
- 不读取任何环境变量或密钥文件；凭据只由调用方以 `SecretStr` 注入；复用
  `deepseek.py` 的 `parse_response`/`remaining`/`safe_label` 与 `MAX_INPUT` 校验；
  provider 原生 `tool_calls` 字段被既有解析器拒绝，模型必须输出 JSON 信封。
- 输出上限：A3 工具适配器使用 `MAX_OUTPUT=2048`；P204 解释/路由适配器固定
  `EXPLANATION_MAX_OUTPUT=800`，与其持久预算合同（8000/800）一致，不随 A3 上限变化。
  共享 `parse_response` 以 `max_output` 参数区分两条路径（默认 2048，P204 显式传 800）。
  provider `finish_reason=length` → `ModelPortError("MODEL_OUTPUT_LIMIT")`，不再落
  `MODEL_INVALID`。
- 发送前经 `Admission.reserve`（同 M3 预算纪律）；请求体与既有解释器同形
  （固定模型、`thinking disabled`、`stream=false`、`json_object`、`max_tokens=2048`）。
- prompt 版本固定 `r5-agent-tool-v7`（批 15：`fact` 恰好 1 个 ref、`compare` 恰好 2 个 refs（同一 SKU/指标、两个不同期间）；其余事实拆成多条 `fact` claim；claims refs 并集等于 evidence_refs。批 12：新增时间参数必须落在 context 期间内、
  不得把“上月/本月”解释为期间外月份；旧 v1–v6 grant 预期 mismatch，换窗换版须新签 grant）；
  目录与结果摘要序列化限长 48 KB。
  系统提示显式声明（不放宽任何上限）：订单窗口跨度 ≤30 天、SKU 总数 ≤100、
  单轮 ≤3 次模型决策、≤4 次工具调用、≤10000 扫描行、利润期间 ⊆ 上下文且 ≤30 天；
  datetime 必须带时区偏移、订单窗口必须在上下文 period_from–period_to 内且合计跨度 ≤30 天、SKU 用 initial_skus；
  多域问题必须逐域调用工具后再 final，claims 须覆盖问题每一部分（仅覆盖部分域不得 final）；
  时间参数必须落在 context period_from–period_to 内，不得把“上月/本月”解释为期间外月份。
  每次 `choose` 的 `ModelReply`（request_id/usage/latency/cost/stop/error）保留在
  `adapter.replies`，供 G5 逐调用证据。
- 适配器只接受 U-01 §2 的 4 个模型可见工具目录；其他目录（含内部 `reports.read`）构造即拒。
- **live 必须使用 G5 台账（审查 P1-02）**：`offline_transport is None` 时，构造要求
  `ledger` 为 `G5Ledger` 且 `admission is ledger`，否则以固定码 `LEDGER_REQUIRED` 拒绝；
  不允许用普通 Ledger/Stub 旁路预算。离线 MockTransport 路径仍可选 ledger。

### 6.3 U-01 模型工具集、台账与预检（P2-R4/R5/R6）

**工具名（U-01 补充单 §2）**：模型可见集合固定 4 个，loop 将可见名映射回内部注册名执行，
轨迹仍记录内部执行身份：

| 模型可见名 | 内部注册名 | effect |
|---|---|---|
| `get_product_identity` | `commerce.read_products` | read |
| `get_orders_summary` | `commerce.read_orders` | read |
| `get_inventory_position` | `commerce.read_inventory` | read |
| `get_profit_breakdown` | `r5.read_profit` | read |

`reports.read` 保留为内部只读工具；`get_source_health` 未实现——两者**不暴露给模型**，
模型若输出这些名称会因严格判别解析失败（`invalid_response`），不会执行。

**模型可见结果摘要（审查 P1-01）**：进入下一轮 prompt 的 `ToolSummary.name` 一律使用
上述 4 个可见名（loop 取模型请求的可见名，而不是 canonical 内部名）；内部注册名只保留在
`AgentTrace`/后端轨迹中。`build_tool_messages` 的 `results[*].name` 因此恒为可见名，
内部名不出现在模型输入里（测试逐名断言）。

**授权绑定（`tool_ledger.U01Grant`）**：窗口 2026-12-02T15:15–16:15Z（北京时间 12-02 23:15–12-03 00:15，M-04L 联调窗口；常量只认签署窗口，换窗须新签 grant）、总调用 ≤60、
总成本 ≤USD 0.30、单 stage ≤USD 0.10、工具清单与 prompt version 全部与签署单一致；
任一不符 → `U01ConfigMismatch`，构造/预检/加载授权 JSON 均 fail-closed。

**预算台账（`G5Ledger`，仓库外原子 JSON）**：默认 `~/.config/commerceops/r5-g5-ledger.json`
（0600，临时文件 `fsync` + `os.replace` 原子落盘，`flock` 串行读改写）。每条记录
`call_id/timestamp_utc/model/prompt_version/stage/input_tokens/output_tokens/cost_estimate/
cumulative_calls/cumulative_cost/stop_required`；`reserve` 即按上界占用，达 60 次或任一
预算上限 → 置 `stop_required` 并拒绝；`settle` 回填实际 usage/cost，未知一律记 `null`
（不记 0）并立即停止。台账不含 key、prompt 或响应原文。

**A3 专用预检（`tool_ledger.preflight` + `scripts/r5_agent_demo.py --preflight`）**：
验证 grant 字段/窗口状态、工具集、prompt version、ledger 可读未触限且路径可写、
key 文件存在/常规文件/非符号链接/0600/属主/1–512 字节（仅 stat，不读内容）、
**pricing 文件**（存在、常规、非符号链接、0600；schema 仅 `version/input_per_million/
output_per_million`；version 必须 `ds-v41-peak-20261010`；两价格为有限正数），
不发起任何请求；输出 `READY/NOT_READY`、窗口状态与逐项检查，`key_read:false`、
`actual_provider_requests:0`。缺 `--pricing` 或 pricing 非法 → 不得 READY。
这与解释器的 `model_probe verify-config` 分开，是其补充而非替代；第二窗口补充单要求
pricing 文件路径 `~/.config/commerceops/r5-g5-pricing.json`（600）。

**live 入口**：live 输出新增 `stop_reason`、`observer_error`、脱敏 `first_choice`（kind、模型可见工具名、
args SHA-256、≤20 项 args 预览）与 `parse_failure`（成功为 null；失败时为 ≤2048 字符摘录
+错误摘要）；不写文件、不进 `AgentResult` 常规字段，不持久化原始模型文本、系统提示或完整 args。
`--live` 无 grant 或无 key-file → `NOT_RUN/U01_NOT_EFFECTIVE`（不读 key）；
窗口外 → `NOT_RUN/U01_WINDOW_NOT_OPEN`（不构造 ledger、不读 key）；
窗口内先预检（含 pricing），失败 → `NOT_RUN/PREFLIGHT_FAILED`；通过后才读取 key、
加载 pricing、构造适配器并发起调用。本包不发起任何真实请求。

### 6.4 当前证据状态

U-01 M-04L 联调窗口（2026-12-02T15:15–16:15Z，北京时间 12-02 23:15–12-03 00:15）常量已就位、签署单待绑定，且 live 复核未完成 →
**A3-G5 NOT_RUN**。预检/台账/live 闸门的离线测试已覆盖；窗口内且复核通过后才允许真实发送，
未完成则记 NOT_RUN、不续窗。

## 7. 域与身份边界（如实记录）

- 域词表：`profit`、`orders`、`inventory`、`catalog`、`reports`；跨域 Gate 统计
  “利润/订单/库存”三域中的任两域（可跨 R5 与 M3 两类注册表工具）。
- R5 商品身份 `SkuKey`（批 6 起）：`^[a-z0-9][a-z0-9-]{0,31}(/[a-z0-9][a-z0-9._-]{0,63}){1,7}$`，
  总长 ≤128 且拒绝空白/控制字符（AfterValidator）；旧的两段键保持有效，同时接受 M3 夹具的
  多段键（如 `sku/shop-a/100/p`）。`SkuLabel` 与 M3 契约不变。
- R5 商品身份（`sku_key = shop/sku`）与 commerce-v1 的 `sku/<shop>/<id>/p` 是两套命名空间；
  A-min **不做**跨源 SKU 联接。A3 自建一份手写合成 commerce 夹具（`tests/fixtures/r5/agent/commerce-v1`，
  两商品/两库存/两订单，CNY，`Asia/Taipei`）供 M3 只读工具使用；
  利润场景使用 A1/A2 提交金标（`tests/fixtures/r5/**`，`shop-a` TWD / `shop-b` CNY）。
  两场景均为合成数据，演示与测试分别绑定来源摘要。
- 店铺一致性（审查 P2-07）：默认上下文 `shop_key="shop-a"` 与 commerce 夹具
  `shop_id="shop-a"` 对齐；`ProfitDataset` 校验 `shop_key` 非空、标签键必须属于该店前缀
  （`LABEL_SHOP_MISMATCH`），工具同时校验参数/上下文/数据集三处店铺一致
  （不一致 → `SHOP_MISMATCH` → `invalid_response`，跨店负例在测试中）。
- 时区/日期边界（审查 P2-11）：数据源与窗口构造统一经 `shop_timezone`（非法 → 固定码
  `INVALID_TIMEZONE`）；`period_to=date.max` 无法加一天时以当日最后一刻收口，不溢出。
- live 演示注册表（`support.live_tools()`）使用 COMPLETE 利润源，并在端口层把 M3 夹具 SKU
  （`sku/shop-a/100/p` 等）别名为 R5 金标键（`shop-a/sku-a1` 等）后再计算、结果映射回请求键；
  产品 contracts/tools 零改动，离线/默认路径（`default_tools()`）语义不变（仍 PARTIAL）。
- `reports.read` 已注册但依赖服务端既有报告读取端口；离线演示未接线，调用会得到
  `invalid_response`（fail-closed），不影响其余工具。

## 8. Gate 对应

| Gate | 落点 |
|---|---|
| A3-G1 | `tests/r5/agent/test_loop_offline.py`：两次工具、跨两域、第二次依据第一次结果（SKU/窗口）、轨迹可追溯；含 P2-01 跨注册表 `profit → inventory` |
| A3-G2 | `tests/r5/agent/test_registry.py`：集合仅 read/simulate/draft；写/确认/审批注册被拒；名称扫描 |
| A3-G3 | `tests/r5/agent/test_payload_compat.py` + M3 原测试：加法字段缺省且 schema/序列化不变 |
| A3-G4 | `tests/r5/agent/test_budget.py`：模型轮次/工具次数/逐工具上限/注入上限/行容量 → `budget_exceeded`，不静默截断 |
| A3-G5 | **NOT_RUN**（窗口已签未到 + 增量复核未完成）；端口闸门、预算台账、A3 预检与 live 拒绝路径有离线测试 |
| R4 工具集/版本 | `tests/r5/agent/test_model_tools.py`：4 个可见名映射、目录仅 4 项、内部/未列名拒绝、stub 仅说可见名、prompt 版本、第二轮 prompt 的 `results[*].name` 全为可见名且无内部名 |
| R5 台账 | `tests/r5/agent/test_g5_ledger.py`：grant 字段核验、严格加载、0600 原子文件、60 次/单 stage/总额上限、未知 usage/cost 记 null 并停、无秘密；`test_tool_calls_adapter.py` 另证 live 缺台账/stub 台账即 `LEDGER_REQUIRED` |
| R6 预检 | `tests/r5/agent/test_g5_preflight.py`：窗口状态、key 0600/非符号链接/属主/大小、pricing 存在/0600/三字段/固定版本/正有限价格（缺失与非法负例）、ledger 未触限、脚本 `--preflight` READY、`--live` 无 grant/缺口 pricing/窗口外/窗口内失败均不读 key 不发请求 |
| A3-D1 原因码 | `tests/r5/agent/test_stop_reasons.py`：每个可达 Stop 触发点独立原因码单测（含全部 budget 触发点）；`test_stop_reason_drift_guard.py` 静态解析 `loop.py` 的 Stop/outcome/模型映射常量，集合与本文档一致，新触发点未登记即红；三条防御性分支书面标注且仅此三条 |
| A3-D2 脱敏追踪 | `test_demo.py`：`first_choice` 仅 kind/可见工具名/args SHA-256/≤20 项预览；原始模型文本与内名不入输出；`on_choice` 只收到已解析 choice |
| A3-D3 提示对齐 | `test_model_tools.py`：提示含 ≤30 天/≤100 SKU/调用上限原文；版本 v2；上限值零放宽 |
| 时间归一化 | `test_model_time.py`：naive→UTC、aware 保留、混合窗接受；inverted/空/3 窗拒绝；内部 Window 仍拒 naive；其他工具不变 |
| 解析容忍/诊断 | `test_parse_tolerance.py`：纯 JSON/单层 json 围栏通过，散文/双围栏/python 标记/未闭合拒绝，围栏内重复键仍拒；diagnostics 收 ≤2048 摘录与错误摘要、异常隔离；demo 输出 `parse_failure`（成功 null） |
| 利润口径 | `tests/r5/agent/test_profit_tool.py`：空 SKU 全店 600/3500、COMPLETE+头程 −130、SKU 过滤、跨店/时区/30 天/`date.max` 边界 |
| A3-G6 | `pytest tests/r5 -m offline`、`pytest -m offline`、`ruff`、`mypy`、`scripts.check_docs` |
| 安全边界 | `tests/r5/agent/test_access_guards.py`：逐次权限复核、撤权、未知 `based_on`、未注册工具、利润期间越界/超 30 天 |
| 模型端口 | `tests/r5/agent/test_tool_calls_adapter.py`：离线解析、U-01 构造/过期拒绝、预算拒绝、原生 tool_calls 拒绝 |
| 演示 | `tests/r5/agent/test_demo.py`：离线确定性输出；live 显式 NOT_RUN |

## 9. 未纳入本包

- 真实模型调用（U-01 窗口已签但未到、增量复核未完成）、真实平台/数据、PG、Web、Hosted CI、push、PR、merge：**NOT_RUN**。
- G5 实际执行与逐调用证据：窗口内且复核通过后单独发起；未完成记 NOT_RUN、不续窗。
- A4 ActionDraft/确认；A5 Web；A6–A8。
- 跨源 SKU 联接、真实报告读取接线、`reports.read` 的离线替身。
