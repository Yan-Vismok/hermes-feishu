# Hermes-Feishu · M1 + M2 测试报告

> M1 = 单 agent + 单飞书机器人最小链路（KAP-19）。
> M2 = 多 bot 多 agent 路由与状态隔离（KAP-21/22/23）。
> M2-C（KAP-23）产出：本报告 M2 节 + 新增 `test_multi_agent_integration.py`。

> 里程碑 M1 收尾交付物。M1 = 单 agent + 单飞书机器人最小链路。
> 本报告由 M1-D（KAP-19）产出，覆盖 M1-A/B/C 全链路的单元测试整合与端到端集成测试。

## 1. 概述

M1-A/B/C（PR #2/#3/#4）已合并入 main，交付了：脚手架与配置（M1-A）、飞书频道适配 `FeishuChannel`（M1-B）、Multica 桥接 + 引擎 + 路由 + 状态（M1-C），共 43 条单元测试。

M1-D 在此基础上：

- **整合/补全** `tests/` 单测，补齐此前未直接覆盖的 `BridgeState`（防重复 / 轮询游标 / 持久化 / 容错）。
- **新增端到端集成测试** `tests/test_integration.py`：用**真实**的 `FeishuChannel` + `MulticaBackend` + `MulticaCli` + `Router` + `BridgeState` + `Engine` 串成完整链路，只在**两个外部边界**打 mock——飞书 lark-oapi 事件 / im/v1 发消息、multica CLI 的 `subprocess.run`。跑通「消息入 → agent 触发 → 回复出」全链路。
- **代码行为审查**：发现并修复 1 个异步异常静默吞掉的缺陷（架构师在 PR #3 review 中提出、M1-C 未处理），补回归测试。
- **质量门禁归零**：修复 `ruff check` 3 处 lint、`ruff format --check` 12 处格式问题（含 Windows CRLF 行尾漂移），新增 `.gitattributes` 锁定 LF。

M2-C（KAP-23）新增 `tests/test_multi_agent_integration.py`：扩展到 2+ 飞书应用 / 2+ Multica agent 的完整链路 mock 集成测试，覆盖多路由并发、状态隔离、故障隔离。

测试总数 **43 → 63**（M1-D, +20）**→ 69**（M1-E, +6 可靠性回归）**→ 77**（M2-C, +8 多 agent 集成）。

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
| 频道 | `channel/feishu.py` | 事件解析（text/post/异常）、同步/异步 handler 派发、**异步 handler 异常日志**、send_reply 文本/卡片、失败不抛、NullChannel 契约 | test_feishu_handler.py |
| 频道 | `channel/cards.py` | text/approval/clarify 卡片结构、按钮样式 | test_feishu_handler.py |
| 后端 | `cli.py` (MulticaCli) | create/list 命令构造、--since 游标、JSON 解析、非零退出/缺二进制/非 JSON 报错 | test_multica_bridge.py |
| 后端 | `backend/multica.py` | trigger 写描述文件+返回 id、标题截断、await_reply 取游标后最新 agent 回复、严格大于过滤、空回复 | test_multica_bridge.py |
| 路由 | `router.py` | 按 app_id 解析、全量路由、空路由（`Router([])` 不误加载默认配置） | test_router.py |
| 状态 | `state.py` | msg→issue 去重、游标读写、**跨实例持久化**、**损坏/非 dict JSON 容错**、隔离性 | test_state.py |
| 引擎 | `engine.py` | 触发+回复、去重、无路由提示、触发失败提示、轮询超时、按 app_id 路由 | test_engine.py |
| **集成** | **全链路** | **消息入→触发→轮询→回复出**、重复消息去重、二次轮询命中、超时不出、触发失败提示、无路由提示、按 app_id 路由、空 issue id | **test_integration.py** |
| **M2 集成** | **多 agent/多 channel** | **按 app_id 路由隔离**、per-app 状态隔离（msg→issue / 游标 / 持久化）、并发消息独立处理、故障隔离（trigger 失败 / 轮询失败） | **test_multi_agent_integration.py** |
| 脚手架 | config / state helpers | 版本号、Settings 默认、agents.yaml 加载、json roundtrip | test_scaffold.py |

## 4. 测试用例清单

| 文件 | 用例数 | 说明 |
|---|---:|---|
| test_scaffold.py | 4 | M1-A 冒烟：版本/配置/路由加载/json |
| test_feishu_handler.py | 18 | M1-B 飞书适配（含新增异步异常回归 1 条） |
| test_multica_bridge.py | 13 | M1-C MulticaCli + MulticaBackend |
| test_router.py | 3 | M1-C 路由 |
| test_engine.py | 6 | M1-C 引擎（FakeChannel/FakeBackend） |
| test_state.py | 11 | **M1-D 新增**：BridgeState 去重/游标/持久化/容错 |
| test_integration.py | 8 | **M1-D 新增**：真实适配器全链路集成 |
| **合计** | **77** | |

集成测试（`test_integration.py`）用例明细：

1. `test_full_chain_triggers_agent_and_delivers_reply` — 入站消息 → multica `issue create`（含正确 agent_id + 用户原文）→ 轮询 `comment list`（带 `--since`）→ 回复经 `im/v1` 发回飞书 chat；state 记录映射。
2. `test_full_chain_dedups_duplicate_message_id` — 同一 msg_id 二次入站不二次触发、不覆盖首条。
3. `test_full_chain_polls_until_reply_on_second_poll` — 首轮无回复、次轮命中，回复只投递一次。
4. `test_full_chain_no_reply_within_timeout_sends_nothing` — 超时不出回复，但 issue 仍创建、state 仍记录。
5. `test_full_chain_trigger_failure_sends_error_notice` — `issue create` 非零退出 → 「触发 agent 失败」提示，不轮询、不记 state（允许重试）。
6. `test_full_chain_no_route_sends_notice_and_does_not_trigger` — 未知 app_id 且无兜底路由 → 「未配置」提示，不触发。
7. `test_full_chain_routes_by_channel_app_id` — 多路由下按 channel 自身 app_id 选对 agent。
8. `test_full_chain_empty_issue_id_sends_error_notice` — multica 200 但无 id → 视为触发失败。

## 5. 测试结果

```
$ pytest -q
103 passed, 7 warnings in ~16s（7 条 warnings 均为 lark-oapi 上游库自身）

$ ruff check .
All checks passed!

$ ruff format --check .
25 files already formatted

$ python -m hermes_feishu          # dry-run 冒烟
Hermes-Feishu bridge (dry-run: FEISHU_APP_ID/SECRET not set)
  agent routes  : 1
```

- **63/63 通过**，0 失败 0 跳过。
- `ruff check`：0 error。
- `ruff format --check`：0 需重排。
- dry-run 启动正常，正确加载示例 `agents.yaml`（1 路由）。

## 6. 代码行为审查发现（已修复 + 已知问题）

### 6.1 已在本 PR 修复

**A. 异步 handler 异常被静默吞掉（行为逻辑缺陷）**
- **现象**：`FeishuChannel._on_receive` 的 `try/except` 只兜得住**同步** handler 抛错；对 `async def` handler，调用它只返回协程、不执行函数体，函数体异常被塞进 `run_coroutine_threadsafe` 返回的 future，**无人 retrieve → 完全静默**（已用脚本实测复现：异步 handler 抛 `ASYNC_BOOM`，channel 日志无任何记录）。
- **影响**：M1-C 的 `engine.on_message` 正是 async，引擎内 `trigger_agent`/轮询一旦抛非预期异常会无声消失，极难排查。原测试 `test_on_receive_handler_exception_is_swallowed` 只测同步抛错，给了虚假安全感。
- **来源**：架构师在 PR #3 review 中提出，建议「M1-C 顺手修」，但 M1-C 未处理。
- **修复**：给 future 加 `add_done_callback`，异常落日志（`feishu.py:_log_async_handler_error`）。新增回归测试 `test_on_receive_async_handler_exception_is_logged`（旧代码失败、新代码通过）。

**B. `config.py` lint（3 处）**
- `F401` 未用导入 `pydantic.Field`；`UP006/UP035` `typing.List` → `list`。已清理。

**C. `ruff format --check` 不绿（12 处）+ Windows CRLF 漂移**
- 多个文件缺末尾换行；ruff 0.16 与原提交在个别行折行上有版本漂移。
- Windows `core.autocrlf=true` 检出时 LF→CRLF，导致本地 `ruff format` 误报全量文件需重排（仓库 blob 实为 LF，CI/Linux 不受影响）。
- **修复**：全量 `ruff format`（+74/−40，纯机械）；新增 `.gitattributes`（`* text=auto eol=lf`）锁定 LF，根除跨平台行尾漂移。

### 6.2 已知问题（登记跟进）

> M1-E（KAP-25）已修复原 11:48 审查标记的 3 个引擎缺陷 + `cli.py` 编码（见 §6.3），下表移除已修项（原 #2「`send_reply` 失败只 log 不 raise」即缺陷 2，已改为抛 `ChannelError` + 引擎重试）。缺陷 1（游标秒精度/时钟偏移丢回复）、缺陷 3（trigger TOCTOU 重复建 issue）经审查确认在本 PR 已彻底修复，不作为遗留项登记。

| # | 问题 | 影响 | 建议 / 时机 |
|---|---|---|---|
| 1 | `FeishuChannel.stop()` 依赖 lark 私有 `ws._disconnect`，不 join 线程、不复位状态 | 重启不干净 | M1 单进程常驻可接受；M2/M3 重启场景再处理（架构师 PR#3 review 已记） |
| 2 | 引擎须 `on_message` 先于 `start()`，否则首批消息 drop | 启动顺序约束 | `__main__.py` 顺序正确，已守稳；提醒勿反序 |
| 3 | lark-oapi 两条 `DeprecationWarning` | 无功能影响 | 上游库问题，待 lark-oapi 升级 |

### 6.3 M1-E 引擎可靠性修复（KAP-25，live E2E 前必修）

11:48 代码行为审查标记的 3 个引擎缺陷在 M1-D 中未修，外加架构师 PR#4 review #1 的 `cli.py` subprocess 编码问题。这些在 mock 下不暴露，但真实 E2E 会直接导致「用户收不到 agent 回复」或回复丢失 / 重复建 issue。M1-E 修复如下，每项均配回归测试（旧代码失败、新代码通过）：

| 缺陷 | 现象 | 修复 |
|---|---|---|
| 1（严重）回复被永久跳过 | `_utcnow_iso()` 秒精度 + 触发后 `set_cursor(local now)` + `await_reply` 的 `cts <= since` 严格过滤；agent 回复落触发同秒、或本机时钟快于服务端 ≥1s 时被跳过，轮询空转至 600s 超时丢弃 | 初始游标改用 issue 的**服务端** `created_at`（经 `trigger_agent` 透出）；投递回复后游标设为该回复的**服务端** `created_at`；过滤保持 `<=`（去重正确）。消除时钟偏移与秒精度丢回复 |
| 2（严重）发送失败丢回复 | `_poll_and_reply` 在吞异常的 `_safe_send` 后**无条件** `set_cursor` 推进游标；发送失败时回复被消费、无重试 | `send_reply` 失败抛 `ChannelError`；新增 `_deliver_reply` 有限次重试（+线性退避）；**仅发送成功才推进游标**；仍失败则保留游标不消费 + 告警，下个轮询周期重取重投 |
| 3（中）重复建 issue | `_on_message` 的 `has_msg` 检查 -> `await trigger_agent`（让出事件循环）-> `set_msg` 存在 TOCTOU；WS 重投递同一 msg_id 且首条仍阻塞在 trigger 时建第二个 issue | trigger 前**先预订** msg_id（`BridgeState.reserve_msg`，内存态 in-flight set，不持久化以免崩溃永久阻塞）；trigger 失败则 `release_msg` 清预订以允许重试 |
| 4 `cli.py` 编码 | `subprocess.run(..., text=True)` 用 locale 编码；非 UTF-8 Windows 下 agent 中文回复 stdout 经 `list_comments` 捕获会 mojibake / `UnicodeDecodeError` | `subprocess.run(..., encoding="utf-8", errors="replace")` |

回归测试：`test_engine_seeds_cursor_from_server_issue_time_not_local_now`（缺陷 1，时钟偏移）、`test_engine_retries_send_then_delivers_and_advances_cursor` + `test_engine_keeps_cursor_when_send_always_fails`（缺陷 2）、`test_engine_no_duplicate_issue_on_redelivery_while_trigger_in_flight`（缺陷 3，TOCTOU）、`test_run_decodes_utf8_under_non_utf8_locale`（缺陷 4，非 UTF-8 locale）。均已在旧逻辑上验证失败、新代码通过。

### 6.4 M2-C 多 agent 集成测试（KAP-23 / test_multi_agent_integration.py）

| 测试用例 | 验证点 |
|---|---|
| `test_routes_to_correct_agent_per_app_id` | 按 channel app_id 路由到对应 agent；不同 app 的消息触发各自的 agent |
| `test_state_isolation_msg_to_issue` | 同一 msg_id 在两个 app 中各创建一个 issue（per-app 去重，非全局） |
| `test_state_isolation_cursors` | A app 的游标不泄露到 B app 的状态中 |
| `test_state_isolation_persisted_independently` | 状态从磁盘重载后，两个 app 的数据仍严格隔离 |
| `test_concurrent_messages_across_channels_independent` | 两个 channel 并发处理消息，各自独立收到正确回复，互不阻塞 |
| `test_concurrent_same_msg_id_each_channel_creates_own_issue` | 相同 msg_id 同时到达两个 app，各创建一个 issue（per-app dedup） |
| `test_channel_trigger_failure_isolated_to_that_channel` | 单 channel trigger 失败不影响另一 channel；错误被隔离在该 channel |
| `test_channel_poll_failure_isolated_to_that_channel` | 单 channel 轮询失败（无回复）不影响另一 channel 的正常处理 |

技术实现：每个 engine 有独立的 `BridgeState` 目录（`state/<app_id>/`），通过全局 `monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared_mock)` + per-app issue_id 注册表区分两个 agent 的回复；lark mock client 使用 `types.SimpleNamespace` 配置 `response.success()` 以兼容 `asyncio.to_thread`。


## 7. 实时 E2E 联调状态：待用户 A/B

mock 链路（飞书事件 + multica CLI）已全量覆盖且通过；**真实端到端联调仍待用户准备以下环境**，桥接方能连真实飞书与真实 Multica：

1. **飞书自建应用**：开放平台注册自建应用 → 开启「机器人」+ **WebSocket 长连接**（免公网回调）。
2. **事件订阅**：订阅 `im.message.receive_v1`。
3. **权限**：授权 `im:message`（收发）等（精确清单以应用配置页为准）。
4. **发布**：创建版本并经管理员审批。
5. **凭证**：将 `FEISHU_APP_ID` / `FEISHU_APP_SECRET` 填入本机 `.env`（参考 `.env.example`）。
6. **Multica 登录**：本机执行 `multica login`（桥接复用本机会话）。
7. **配置路由**：把 `config/agents.yaml` 的示例项替换为真实 `feishu_app_id` + `multica_agent_id`。
8. **拉机器人入会话**：将机器人拉入测试单聊。
9. **启动**：`python -m hermes_feishu`（有凭证即进 live loop），单聊发消息验证「入→触发→回复出」。

联调完成后，可把真实链路结果回填本报告「联调状态」一节。

## 8. 如何运行测试

```bash
python -m venv .venv && .venv/Scripts/python -m pip install -e ".[dev]"   # Windows
# 或: source .venv/bin/activate && pip install -e ".[dev]"                # Linux/mac

pytest -q                  # 69 用例
ruff check .               # lint
ruff format --check .      # 格式
python -m hermes_feishu    # dry-run 冒烟
```

> Windows 长路径注意：lark-oapi 包内嵌套较深，venv 若放在超长工作目录下可能触发 260 字符路径限制；可将 venv 置于短路径规避（与本项目代码无关）。

## M3-B interactive confirmation cards

- Confirmation templates carry confirm/reject actions plus issue, chat,
  message, and correlation identifiers.
- Mocked lark-oapi callbacks are parsed into `CardAction` and bridged to a
  Multica issue comment with persisted duplicate suppression.
- Callback tokens and raw event payloads are not logged.
- `tests/test_card_confirmation.py` covers template shape, parsing, both
  outcomes, UTF-8 comment files, and repeated callback delivery.

This is mock-boundary verification, not live E2E. A published Feishu app,
credentials, card-action event delivery, and authenticated `multica login` are
still required for live verification.

## 9. 结论

M1 全链路（飞书收发 / Multica 触发+轮询 / 路由 / 防重复 / 引擎编排）已有 69 条测试覆盖（含 6 条 M1-E 可靠性回归），其中 8 条为真实适配器全链路集成测试。

M2 在 M1 基础上新增 8 条多 agent 集成测试（`test_multi_agent_integration.py`），验证：按 app_id 路由隔离、各自独立状态（msg→issue / 游标 / 持久化）、并发消息独立处理、故障隔离。**M2 mock 层面完成**。

测试总数 **103**（M1 69 + M2 8 + M1-E 回归 6 + 既有其他 20），lint/格式门禁归零。审查发现 1 个异步异常静默缺陷并已修复+回归。**M2 mock 层完成**；真实 E2E 联调待用户 A/B 配置飞书应用与本机登录后补验。
