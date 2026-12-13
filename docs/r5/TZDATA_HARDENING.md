# R5.1 tzdata 测试加固（2026-12-13）

## 状态

- 范围：仅测试与测试辅助代码；未改 production、业务断言或门禁。
- 本地提交（未 push/PR/CI）：`534aec2` 修复；本文件为文档提交。
- 关闭 R5 各批证据中长期记录的“基线 tzdata 环境项”（A1A2/A3/A4/A6）。

## 失败事实与根因

`n01-web` 准备步骤运行 `python -m scripts.check`，其中
`tests/test_commerce_contracts.py::test_midnight_fallback_uses_first_midnight_not_current_fold`
失败：测试断言 `utc_time("2026-11-01T00:30:00-05:00")` 在 `America/Havana` 的 `fold == 1`，
但当前 tzdata 下 Cuba 2026 年没有秋季回拨，`fold == 0`。

此前多批把该项记为“基线同现 tzdata 环境失败”，保留原始 `EXIT=1`；本批按用户批准做最小加固。

## 运行时扫描事实（本机 macOS system zoneinfo，2026-12-13）

扫描 598 个时区、2024–2030 年逐日检查“本地午夜是否发生回拨”（首次偏移 > 第二次偏移）：

- 只有 `America/Havana`（别名 `Cuba`）与 `Atlantic/Azores` 存在真正的午夜 fold。
- `Atlantic/Azores` 每年 10 月最后一个周日稳定回拨（01:00→00:00）：
  2024-10-27、2025-10-26、2026-10-25、2027-10-31、2028-10-29、2029-10-28、2030-10-27。
- `America/Havana` 的回拨午夜：2024-11-03、2025-11-02、2027-11-07、2028-11-05、
  2029-11-04、2030-11-03；**2026-11-01 不存在**。
- Havana 2026-03-08 是春季跳钟造成的“缺失午夜”（00:00→01:00，gap），不是 fold；
  朴素比较 fold=0/1 偏移是否不同会把 gap 误判为 fold，实现中必须排除。

## 实现

新增 `tests/tz_support.py`：

- `local_time(zone, day, clock, fold=0)`：本地墙钟时间按指定 fold 转 UTC。
- `midnight_fold()`：候选时区 `("Atlantic/Azores", "America/Havana")`，扫描
  当前年前 5 年至后 9 年，返回首个“本地午夜回拨”的 `(时区, 日期)`。
  只接受 `utcoffset(fold=0) > utcoffset(fold=1)`（回拨），排除 gap。
- 扫描不到任何候选（tzdata 再次漂移、候选时区缺失或规则被移除）时抛出
  `AssertionError`，信息包含候选列表、扫描年份范围、tzdata 来源
  （`importlib.metadata` 的 `tzdata` 版本，或 system `TZPATH`）与处理指引；
  **不 skip、不 xfail**。
- 本机本次派生样本：`Atlantic/Azores 2021-10-31`。

两个测试改为消费该派生样本，业务断言保持不变：

- `tests/test_commerce_contracts.py`：窗口起止仍为按日期分别构造的首次午夜（fold=0）；
  `now` 处于第二次 fold（本地 00:30）时 `end` 仍等于首次午夜；当日 00:15（fold=0）
  不在窗口内，前一日 23:59:59 在窗口内。
- `tests/test_inventory_analysis.py`：应用层窗口边界同源验证——`report.window.end`
  等于首次午夜，当日订单排除、前一日订单计入、`gross_units == 70`。

## 验证（本机，2026-12-13）

| 命令 | 结果 |
|---|---|
| `uv run --frozen python -m pytest tests/test_commerce_contracts.py tests/test_inventory_analysis.py -q` | **134 passed**（0.43s） |
| `uv run --frozen ruff check`（3 个改动文件） | All checks passed |
| `uv run --frozen ruff format --check`（3 个改动文件） | 3 files already formatted |
| `uv run --frozen mypy`（3 个改动文件） | Success: no issues found |
| `uv run --frozen python -m pytest -m offline -q` | **5058 passed / 17 failed / 843 deselected**，1347.62s |

全量 17 个失败全部位于 `tests/e2e/v4`、`tests/e2e/v41`、`tests/e2e/web`，均为本 worktree
`frontend/node_modules` 缺失的既有环境项（e2e 需要 ajv/playwright），与改动前 A6B 记录
的同类 17 项一致；原 tzdata 失败已消失，无新增失败类别。运行前已执行
`python -m scripts.bootstrap_tools`（node 24.21.0 / gitleaks 8.30.1，SHA256 校验通过）。

## tzdata 再漂移时的行为

- 候选时区仍有任意年份的午夜回拨：自动选用该样本，测试继续覆盖 `complete_days` 的
  fold=0 语义，无需改代码。
- 候选全部失去午夜回拨（或时区被移除）：`midnight_fold()` 以包含候选、年份范围、
  tzdata 来源的 `AssertionError` 让测试显式失败；维护者需更新候选时区/年份或 tzdata，
  不允许静默跳过。
- 若未来出现新的午夜回拨时区，可将其加入 `CANDIDATE_ZONES`；候选列表中越靠前越优先。
