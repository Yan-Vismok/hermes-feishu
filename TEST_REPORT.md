# Hermes-Feishu · M1 测试报告（KAP-19 / M1-D）

> 里程碑 M1 收尾交付物。M1 = 单 agent + 单飞书机器人最小链路。
> 本报告由 M1-D（KAP-19）产出，覆盖 M1-A/B/C 全链路的单元测试整合、端到端集成测试，以及代码行为审查发现的 3 个可靠性缺陷的修复与回归。

## 1. 概述

M1-A/B/C（PR #2/#3/#4）已合并入 main，交付了：脚手架与配置（M1-A）、飞书频道适配 `FeishuChannel`（M1-B）、Multica 桥接 + 引擎 + 路由 + 状态（M1-C）。

M1-D 在此基础上：

- **整合/补全** `tests/` 单测，补齐此前未直接覆盖的 `BridgeState`（防重复 / 已投递 comment-id / 持久化 / 容错）。
- **新增端到端集成测试** `tests/test_integration.py`：用**真实**的 `FeishuChannel` + `MulticaBackend` + `MulticaCli` + `Router` + `BridgeState` + `Engine` 串成完整链路，只在**两个外部边界**打 mock——飞书 lark-oapi 事件 / im/v1 发消息、multica CLI 的 `subprocess.run`。跑通「消息入 -> agent 触发 -> 回复出」全链路。
- **修复代码行为审查发现的 3 个可靠性缺陷**（缺陷 1/2 直接导致用户收不到回复）：
  - **缺陷 1**（同秒/时钟偏移丢回复）：游标由「本地秒精度时间戳 + 严格 `cts <= since`」改为 **comment-id 去重**，首轮拉取全量评论；彻底消除同秒 / 时钟偏移 / 精度三类丢回复。
  - **缺陷 2**（发送失败永久丢回复）：`send_reply` 失败改为**抛出**；引擎对回复投递采用「发送-重试-确认推进」，仅发送成功后才标记已投递，失败有限次重试、仍失败则不推进、下轮重新取回再试。
  - **缺陷 3**（防重复 TOCTOU 竞态）：`await trigger_agent` **之前**同步占位（内存 in-flight 集合）关闭竞态窗口；触发成功回填真实 issue_id，失败回滚占位；持久 `set_msg` 仍用于重启去重。
- **代码行为审查另修**：异步 handler 异常静默吞掉（架构师 PR #3 review 提出、M1-C 未处理）已修 + 回归。
- **质量门禁归零**：`ruff check` 全绿、`ruff format --check` 全绿；删除死代码 `router.InboundMessage`。

测试总数 **43 -> 71**（M1-D 净 +28：含 13 条真实适配器全链路集成测试，其中 5 条为缺陷回归）。

## 2. 测试环境

| 项 | 版本 |
|---|---|
| OS | Windows 11（开发机）；CI/Linux 同样适用（行尾已锁 LF） |
| Python | 3.13.12（项目要求 ≥3.11） |
| lark-oapi | 1.7.1 |
| pydantic / pydantic-settings | 2.13.4 / 2.14.2 |
| pyyaml | 6.0.3 |
| pytest / pytest-asyncio | 9.1.1 /（asyncio_mode=auto） |
| ruff | 0.16.0（项目声明 `ruff>=0.4`） |

> 说明：项目 `requirements` 未锁小版本，按 `>=` 安装得到上述版本。lark-oapi 的两条 `DeprecationWarning`（`utcfromtimestamp`、`get_event_loop`）来自**第三方库本身**，非本项目代码，不影响功能。

## 3. 覆盖范围

按层划分，M1 各层均有对应测试，且边界 mock 清晰（不依赖真实飞书凭证 / 真实 multica 二进制 / 网络）：

| 层 | 模块 | 覆盖点 | 测试文件 |
|---|---|---|---|
| 频道 | `channel/feishu.py` | 事件解析（text/post/异常）、同步/异步 handler 派发、异步 handler 异常日志、send_reply 文本/卡片、**失败抛出**、NullChannel 契约 | test_feishu_handler.py |
| 频道 | `channel/cards.py` | text/approval/clarify 卡片结构、按钮样式 | test_feishu_handler.py |
| 后端 | `cli.py` (MulticaCli) | create/list 命令构造、--since 游标、JSON 解析、非零退出/缺二进制/非 JSON 报错 | test_multica_bridge.py |
| 后端 | `backend/multica.py` | trigger 写描述文件+返回 id、标题截断、await_reply 取最新 agent 回复、**comment-id 去重（跳过已投递 id）**、无时间戳过滤（同秒/偏移不丢）、空回复 | test_multica_bridge.py |
| 路由 | `router.py` | 按 app_id 解析、全量路由、空路由（`Router([])` 不误加载默认配置） | test_router.py |
| 状态 | `state.py` | msg->issue 去重、**已投递 comment-id 读写**、跨实例持久化、损坏/非 dict JSON 容错、**遗留 `cursors` 键忽略**、隔离性 | test_state.py |
| 引擎 | `engine.py` | 触发+回复、去重、无路由提示、触发失败提示、轮询超时、按 app_id 路由、**发送失败不标记已投递**、**慢触发下同 msg_id 占位去重** | test_engine.py |
| **集成** | **全链路** | **消息入->触发->轮询->回复出**、重复消息去重、二次轮询命中、超时不出、触发失败提示、无路由提示、按 app_id 路由、空 issue id、**同秒/偏移回复投递**、**发送失败重试后投递**、**发送失败不推进**、**并发同 msg_id 单 issue**、**重启不重复触发** | **test_integration.py** |
| 脚手架 | config / state helpers | 版本号、Settings 默认、agents.yaml 加载、json roundtrip | test_scaffold.py |

## 4. 测试用例清单

| 文件 | 用例数 | 说明 |
|---|---:|---|
| test_scaffold.py | 4 | M1-A 冒烟：版本/配置/路由加载/json |
| test_feishu_handler.py | 18 | M1-B 飞书适配（含异步异常回归 1 条；send_reply 失败抛出） |
| test_multica_bridge.py | 13 | M1-C MulticaCli + MulticaBackend（await_reply comment-id 去重） |
| test_router.py | 3 | M1-C 路由 |
| test_engine.py | 8 | M1-C 引擎（FakeChannel/FakeBackend）+ 发送失败/占位去重回归 2 条 |
| test_state.py | 12 | BridgeState 去重/已投递 id/持久化/容错/遗留键 |
| test_integration.py | 13 | 真实适配器全链路集成（含缺陷回归 5 条） |
| **合计** | **71** | |

集成测试（`test_integration.py`）用例明细：

正向链路（8）：
1. `test_full_chain_triggers_agent_and_delivers_reply` - 入站 -> multica `issue create`（含正确 agent_id + 用户原文）-> 轮询 `comment list`（首轮全量、无 `--since`）-> 回复经 `im/v1` 发回飞书 chat；state 记录映射 + 已投递 comment-id。
2. `test_full_chain_dedups_duplicate_message_id` - 同一 msg_id 二次入站不二次触发、不覆盖首条。
3. `test_full_chain_polls_until_reply_on_second_poll` - 首轮无回复、次轮命中，回复只投递一次。
4. `test_full_chain_no_reply_within_timeout_sends_nothing` - 超时不出回复，但 issue 仍创建、state 仍记录。
5. `test_full_chain_trigger_failure_sends_error_notice` - `issue create` 非零退出 -> 「触发 agent 失败」提示，不轮询、不记 state（允许重试）。
6. `test_full_chain_no_route_sends_notice_and_does_not_trigger` - 未知 app_id 且无兜底路由 -> 「未配置」提示，不触发。
7. `test_full_chain_routes_by_channel_app_id` - 多路由下按 channel 自身 app_id 选对 agent。
8. `test_full_chain_empty_issue_id_sends_error_notice` - multica 200 但无 id -> 视为触发失败。

缺陷回归（5）：
9. `test_full_chain_delivers_reply_with_past_timestamp` - **缺陷 1**：回复 `created_at` 早于触发时刻（同秒/本地时钟超前服务端）仍被投递（旧严格 `cts <= since` 会丢）。
10. `test_full_chain_send_failure_retries_then_delivers` - **缺陷 2**：前 2 次发送失败、第 3 次成功 -> 回复投递且标记已投递；`message.create` 恰好调用 3 次。
11. `test_full_chain_send_failure_does_not_advance_delivered` - **缺陷 2**：发送持续失败 -> 不标记已投递（下轮/重启可重新取回），发送被重试。
12. `test_full_chain_concurrent_duplicate_msg_id_creates_one_issue` - **缺陷 3**：慢触发 + 同 msg_id 并发二次入站 -> 仅创建 1 个 issue（占位关闭 TOCTOU）。
13. `test_full_chain_restart_does_not_retrigger_same_msg_id` - **缺陷 3/重启**：进程重启回放同 msg_id -> 不重复触发（持久去重）。

## 5. 测试结果

```
$ pytest -q
71 passed, 2 warnings in ~11s

$ ruff check .
All checks passed!

$ ruff format --check .
25 files already formatted

$ python -m hermes_feishu          # dry-run 冒烟
Hermes-Feishu bridge (dry-run: FEISHU_APP_ID/SECRET not set)
  agent routes  : 1
```

- **71/71 通过**，0 失败 0 跳过。
- `ruff check`：0 error。`ruff format --check`：0 需重排。
- dry-run 启动正常，正确加载示例 `agents.yaml`（1 路由）。

## 6. 代码行为审查发现（已修复 + 已知问题）

### 6.1 已在本 PR 修复

**A. 异步 handler 异常被静默吞掉（行为逻辑缺陷）**
- **现象**：`FeishuChannel._on_receive` 的 `try/except` 只兜得住**同步** handler 抛错；对 `async def` handler，调用它只返回协程、不执行函数体，函数体异常被塞进 `run_coroutine_threadsafe` 返回的 future，无人 retrieve -> 完全静默。
- **修复**：给 future 加 `add_done_callback`，异常落日志（`feishu.py:_log_async_handler_error`）。回归测试 `test_on_receive_async_handler_exception_is_logged`。

**B. 缺陷 1 - 同秒/时钟偏移丢回复（严重）**
- **根因**：触发后游标 = 本地秒精度 `_utcnow_iso()`；`await_reply` 严格 `cts <= since_ts` 过滤。快速 agent 同秒回复、或本地时钟超前服务端，回复被永久跳过，轮询空转至 600s 超时，**用户收不到任何回复**。
- **修复**：游标改为 **comment-id 去重**——`BridgeState` 记录每个 issue「已投递的最后 comment_id」；`await_reply` 取该 issue 下 agent 最新评论、按 id 跳过已投递者，**不再按时间戳过滤**。首轮 `since=None` 拉取全量评论（issue 全新、无历史 agent 回复，安全）。`Reply` 数据类携带 `comment_id`/`content`/`created_at`。
- **回归**：`test_full_chain_delivers_reply_with_past_timestamp`（远过去时间戳回复仍投递）；`test_await_reply_skips_already_delivered_comment_id`（按 id 跳过）。原 `test_await_reply_skips_replies_at_or_before_cursor` 把「严格 `>`」固化为预期、恰掩盖本缺陷，已重写。

**C. 缺陷 2 - 发送失败永久丢回复（严重）**
- **根因**：`send_reply` API 失败仅 log 不抛 + `_safe_send` 吞异常 + 游标无条件推进。发送失败后游标越过回复时间，后续再取不回，**永久丢失、无重试**。
- **修复**：`send_reply` 在 `not response.success()` 时 **raise**；引擎 `_deliver_reply` 对回复投递**有限次重试**（默认 3 次退避），**仅发送成功后**才 `set_delivered`；失败则不推进、下轮重新取回再试。`_safe_send` 仅保留给非关键通知（如「触发失败」提示）。
- **回归**：`test_send_reply_failure_raises`；`test_full_chain_send_failure_retries_then_delivers`；`test_full_chain_send_failure_does_not_advance_delivered`；`test_engine_send_failure_leaves_reply_undelivered`。

**D. 缺陷 3 - 防重复 TOCTOU 竞态（中）**
- **根因**：`has_msg` 与 `set_msg` 跨越 `await trigger_agent`（让出事件循环）。飞书 WS 重投递同 msg_id 时，首条仍阻塞在 trigger，第二条 `has_msg` 仍为 False，创建第二个 issue。
- **修复**：`await trigger_agent` **之前**同步 `self._in_flight.add(msg_id)` 占位（内存级，M1 单进程）；检查改为 `has_msg(msg_id) or msg_id in self._in_flight`。触发成功 `set_msg` 回填真实 issue_id 后丢弃占位；失败/空 id 回滚占位（允许重试）。持久 `set_msg` 仍用于重启去重。
- **回归**：`test_full_chain_concurrent_duplicate_msg_id_creates_one_issue`（慢触发 + 并发同 msg_id -> 1 issue）；`test_full_chain_restart_does_not_retrigger_same_msg_id`（重启不重复触发）；`test_engine_reserves_msg_id_during_slow_trigger`。

**E. 死代码清理**：删除 `router.py` 全仓未用的 `InboundMessage` dataclass。

**F. 质量门禁**：`config.py` lint（F401 `Field`、UP006 `List`，前次已修）；`.gitattributes` 锁 LF；全量 `ruff format`。`ruff check` / `ruff format --check` 全绿。

### 6.2 已知问题（本 PR 不处理，登记跟进 / M2 候选）

| # | 问题 | 影响 | 建议 / 时机 |
|---|---|---|---|
| 1 | `FeishuChannel.stop()` 依赖 lark 私有 `ws._disconnect`，不 join 线程、不复位状态 | 重启不干净 | M2/M3 重启场景再处理 |
| 2 | 引擎须 `on_message` 先于 `start()`，否则首批消息 drop | 启动顺序约束 | `__main__.py` 顺序正确，已守稳 |
| 3 | 重启不恢复在途轮询（poll 任务仅在内存） | 进程重启后已触发未回发的 issue 不再轮询 | M2 补启动恢复（已投递 comment-id 已持久化，可续轮） |
| 4 | `--since` 查询窗口优化未启用 | M1 全量拉取评论（量小可接受） | M2 取 issue 服务端 `created_at` 后启用 `--since` 窗口；去重仍以 comment-id 为准 |
| 5 | 非文本消息原样透传 | agent 收到原始 content JSON | M1 文本场景可接受；M2 过滤/标注 |
| 6 | 出站无并发/速率上限 | 刷消息堆积 poll 任务 | M2 加并发上限/退避 |
| 7 | state 无裁剪 | `msg_to_issue`/`delivered` 只增不减 | M2 加裁剪/保留期 |
| 8 | 无发送者白名单 | 任何飞书用户都能触发 agent 创建 issue（成本/安全） | 可选；参考已关闭的 PR #5 思路，对齐 main 现结构 |
| 9 | lark-oapi 两条 `DeprecationWarning` | 无功能影响 | 上游库问题，待升级 |

## 7. 实时 E2E 联调状态：待用户 A/B

mock 链路（飞书事件 + multica CLI）已全量覆盖且通过；**真实端到端联调仍待用户准备以下环境**，桥接方能连真实飞书与真实 Multica：

1. **飞书自建应用**：开放平台注册自建应用 -> 开启「机器人」+ **WebSocket 长连接**（免公网回调）。
2. **事件订阅**：订阅 `im.message.receive_v1`。
3. **权限**：授权 `im:message`（收发）等（精确清单以应用配置页为准）。
4. **发布**：创建版本并经管理员审批。
5. **凭证**：将 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 填入本机 `.env`（参考 `.env.example`）。
6. **Multica 登录**：本机执行 `multica login`（桥接复用本机会话）。
7. **配置路由**：把 `config/agents.yaml` 的示例项替换为真实 `feishu_app_id` + `multica_agent_id`。
8. **拉机器人入会话**：将机器人拉入测试单聊。
9. **启动**：`python -m hermes_feishu`（有凭证即进 live loop），单聊发消息验证「入->触发->回复出」。

联调完成后，可把真实链路结果回填本节。

## 8. 如何运行测试

```bash
python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"   # Windows
# 或: source .venv/bin/activate && pip install -e ".[dev]"                # Linux/mac

pytest -q                  # 71 用例
ruff check .               # lint
ruff format --check .      # 格式
python -m hermes_feishu    # dry-run 冒烟
```

> Windows 长路径注意：lark-oapi 包内嵌套较深，venv 若放在超长工作目录下可能触发 260 字符路径限制；可将 venv 置于短路径规避（与本项目代码无关）。

## 9. 结论

M1 全链路（飞书收发 / Multica 触发+轮询 / 路由 / 防重复 / 引擎编排）已有 71 条测试覆盖，其中 13 条为真实适配器全链路集成测试（含 5 条缺陷回归），验证「消息入 -> agent 触发 -> 回复出」端到端可用，并固化了 3 个可靠性缺陷的修复（同秒/偏移丢回复、发送失败丢回复、TOCTOU 重复触发）。lint/格式门禁归零。**mock 层面 M1-D 完成**；真实 E2E 联调待用户 A/B 配置飞书应用与本机登录后补验。
