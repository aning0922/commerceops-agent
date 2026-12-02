# R5 M-04L 端点 live 联调运行器 · 运行手册

**授权**：`CONSTRUCTION_AUTHORIZATION_ADDENDUM_M04L_LIVE_RUNBOOK_2026-12-02.md`（APPROVED）
**沿用冻结**：M-04 `13d0947`｜**运行器**：`scripts/r5_m04_live_runbook.py`｜**测试**：`tests/r5/m04/test_live_runbook.py`
**本批状态**：`offline_stub` 全链已跑通并留证；`live` 仅负例（503），**零真实模型调用**。

---

## 1. 运行器做什么

把 M-04 端点放进真实运行形态：自有 PostgreSQL + 迁移 + 测试组织/主体/会话/店铺授权/mock 店铺
+ `uvicorn` 进程（`COMMERCEOPS_R5_ACTIONS_ENABLED=true` 与 `COMMERCEOPS_R5_AGENT_CONFIG_FILE`），
以真实 Web 会话 cookie + CSRF + Origin 调 `POST /api/v5/r5/agent/turns`，并把证据 JSON 落盘。

- 数据库：每次在基础 PG 上新建 `r5_m04_live_<hex>`，迁移后写入**测试专用**行；默认运行结束
  `DROP DATABASE … WITH (FORCE)`（`--keep-db` 可保留）。不触碰既有库/生产库。
- 店铺：`adapter_kind=mock`、`external_shop_key=shop-a`、`environment=test`、`Asia/Taipei`、
  **`CNY`** —— 必须与 R5 commerce 夹具 `tests/fixtures/r5/agent/commerce-v1` 同源（端点
  fail-closed 复核 currency/timezone）。注：任务描述中的 TWD 与夹具不一致；R5 利润数据的
  TWD 属其独立合成来源，未改业务代码。若未来更换夹具，按夹具实际值配置。
- 会话：复用 `SessionStore.bootstrap/login` 生成真实 PG 会话与 CSRF；不写内存身份。
- 自有 PG：`--start-pg` 启动/复用容器 `r5m04l-pg`（`commerceops-m3-pgvector:8ee1df0-v1`，
  `127.0.0.1:55444`，卷 `r5m04l-pgdata`）；结束默认 `docker stop`、**保卷**。
  口令文件在 `runtime/r5_m04_live/pg-pass`（0600、gitignore、测试专用）。
  若已有 compose/本机 PG，可不加 `--start-pg`，按 `COMMERCEOPS_DB_*` 复用（新库仍自建自删）。

## 2. 用法

```bash
# 1) offline_stub 全链（默认；真实 uvicorn + 自建新库）
uv run python -m scripts.r5_m04_live_runbook --mode offline_stub --start-pg

# 2) live 负例 A：live 部署但未给 grant/key/pricing/ledger → 503 MODEL_NOT_ENABLED
uv run python -m scripts.r5_m04_live_runbook --mode live --start-pg

# 3) live 负例 B：给出 grant（窗口非 ACTIVE）+ 路径；端点先判窗口，不读 key → 503
uv run python -m scripts.r5_m04_live_runbook --mode live --start-pg \
  --grant runtime/r5_m04_live/gate-grant.json \
  --key-file runtime/r5_m04_live/absent-key \
  --pricing runtime/r5_m04_live/absent-pricing.json \
  --ledger runtime/r5_m04_live/absent-ledger.json

# 4) 签名 U-01 窗口内（S0 执行，另行签署）：完整四路径 + --live-execute
uv run python -m scripts.r5_m04_live_runbook --mode live --start-pg --live-execute \
  --grant <signed-grant> --key-file <key> --pricing <pricing> --ledger <ledger>
```

选项：`--port`（uvicorn，默认 34211）、`--runtime-dir`、`--evidence-dir`（默认
`runtime/r5_m04_live/evidence`，gitignore）、`--keep-db`、`--keep-pg`。

**安全闸**：`live` 且窗口 `ACTIVE` 时，未显式 `--live-execute` 则运行器**不发送请求**
（证据 `decision=refused_active_window`），保证本批绝不触发真实模型；窗口非 ACTIVE 或
缺配置时请求必被端点以 503 拒绝，不会调用模型。

## 3. 证据格式（`r5-m04-live-runbook-v1`）

```json
{
  "schema_version": "r5-m04-live-runbook-v1",
  "mode": "offline_stub|live",
  "decision": "send|refused_active_window",
  "started_at": "...", "finished_at": "...", "git_head": "...", "git_tree": "...",
  "request": {"shop_key":"shop-a","period_from":"2026-10-01","period_to":"2026-10-31",
              "question_sha256":"...","session_cookie_present":true,"csrf_header_present":true},
  "http": {"status": 200},
  "window_status": null|"NOT_OPEN"|"ACTIVE"|"EXPIRED",
  "agent": {"status","run_id","model_calls","tool_calls","scanned_rows","evidence_mode",
            "traces","claims","evidence_refs","budget","stop_reason","observer_error"},
  "error": null | {"code": ...},
  "assertions": {"complete","two_tools","two_domains","claims_with_refs",
                 "claims_refs_match","evidence_mode_offline"},
  "provider": {"actual_provider_requests": 0|N|null,
               "actual_provider_requests_source": "...",
               "key_read": true|false|null, "read_flag_source": "...",
               "not_captured": []}
}
```

不落问题原文（只存 SHA-256）、不落 cookie/CSRF、不落 key 内容或模型提示词。

`assertions.two_domains` 表示 traces 中至少出现 **2 个不同业务域**（不写死组合；
离线 stub 的 `{inventory, orders}` 与窗口 17 live 的 `{profit, inventory}` 均为 true；
同一域重复或单域为 false）。

**provider 字段按实际路径取值（P1-01 修复）**：

| 路径 | `actual_provider_requests` | `key_read` |
|---|---|---|
| `offline_stub` | `0`（source=offline_stub） | `false` |
| live 但未发请求（窗口 ACTIVE 且无 `--live-execute`） | `0`（no_request_sent） | `false` |
| live 发送但窗口非 ACTIVE | `0`（window_not_active；端点不会构造适配器） | `false` |
| live 且窗口 ACTIVE，HTTP 200 `actual_provider` | 台账新增条目数（`ledger_calls_delta`）；与 `model_calls` 不一致或台账不可读时：complete 回退 `response.model_calls`，否则 `null` + `not_captured` | `true`（适配器已构造，key 文件已读取） |
| live 且窗口 ACTIVE，503 `MODEL_NOT_ENABLED` | 台账新增条目数（不可读则 `0`，该路径不构造适配器） | `null` + `not_captured`（构造失败可能在读 key 之后，无法分辨） |
| live 且窗口 ACTIVE，其他 5xx | 台账新增条目数，不可读则 `null` + `not_captured` | `null` + `not_captured` |

`not_captured` 列出无法精确获取的字段；此类字段一律 `null`，绝不写 `0/false` 冒充。

## 4. 本批证据（2026-12-02）

证据由已提交运行器生成，JSON 内 `git_head=4eb9167`、`git_tree=c87458a`（含 P1-01 修复的运行器/测试）。

| 运行 | 证据文件（`runtime/r5_m04_live/evidence/`） | 结果 |
|---|---|---|
| stub 全链 | `m04l-20261202T111531Z-offline_stub.json` | HTTP 200；`complete`；2 traces（inventory+orders）；claims 引用与 `evidence_refs` 一致；`evidence_mode=offline_stub`；断言全 true |
| live 缺配置 | `m04l-20261202T111535Z-live.json` | HTTP 503；`MODEL_NOT_ENABLED`；`window_status=null`；provider 0 |
| live 窗口 EXPIRED | `m04l-20261202T111539Z-live.json` | HTTP 503；`MODEL_NOT_ENABLED`；`window_status=EXPIRED`；key 路径不存在且未创建；provider 0 |

`gate-grant.json` 是按已签窗口常量构造的**门禁用测试夹具**（`window_id=gate-test-not-an-authorization`），
不是授权文件；仅用于证明“窗口检查先于 key/pricing/ledger，且拒绝时 503 不降级”。

## 5. 清理约定

1. 运行器终止 uvicorn（SIGTERM；超时 kill），并默认删除本轮新建数据库。
2. 自有 PG：默认 `docker stop r5m04l-pg`，卷 `r5m04l-pgdata` **保留**；`runtime/r5_m04_live/`
   （口令/配置/证据，gitignore）保留供复核。容器与卷均为测试专用，可随时重建。
3. 不触碰生产库、其他项目容器/卷、真实平台凭据。

## 6. 边界

- 本批零真实模型/平台调用；`live` 正向运行须 S0 在签名 U-01 窗口内执行并另行留证。
- 运行器不写业务审批/执行/库存数据；仅创建测试组织/会话/店铺与授权行。
- 不 push/PR/CI；不改 M-04 冻结代码；如未来确需 `infrastructure/**` 改动，另申请授权。

## 7. M-04L2 修复（窗口 14 live 联调后）

- 运行时利润源改为**完整变体**：在 `load_profit_source` 结果上补齐 `shop-a/sku-a3` 成本
  （`unit_cost=100`、TWD、`imported_synthetic`、`digest=b*64/row=2`），保留 600 全店头程分摊；
  与 G5 批 7 `shop_a_complete_source` 同实现（测试 helper 已改为复用 `complete_profit_source`）。
- 注册表利润工具接 A3 已验**跨源别名端口**（`sku/shop-a/100/p→shop-a/sku-a1`、
  `sku/shop-a/101/p→shop-a/sku-a2`，结果键映射回模型请求键）；窗口 14 模型的实际参数
  （2026-10、两 commerce 夹具 SKU）现返回 `complete` 且 `contribution.completeness=COMPLETE`。
- 未改金标 bundle/哈希、窗口常量、HTTP 契约或 `loop.py`；离线 stub 全链不变。
