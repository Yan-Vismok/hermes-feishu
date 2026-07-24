# Hermes-Feishu

> Hermes -> 飞书桥接：让 Multica agent 经飞书机器人与用户双向沟通。

Hermes 把飞书机器人作为 Multica agent 的对话前端——飞书用户给机器人发消息，
Hermes 根据路由表把消息投递给对应的 Multica agent，再把 agent 的回复送回飞书。

本项目是 **M1（单 agent + 单机器人最小链路）** 的实现：

| 阶段 | 内容 | 模块 |
|------|------|------|
| M1-A | 项目脚手架 + 配置/密钥注入 + 文档 | 全部目录、`config.py`、`__main__.py` |
| M1-B | 飞书通道适配 | `hermes_feishu/channel/feishu.py`、`channel/cards.py` |
| M1-C | 引擎 + Multica 桥接 | `hermes_feishu/engine.py`、`backend/multica.py` |

## 技术栈

- Python 3.11+
- `pydantic` / `pydantic-settings`：配置与校验
- `pyyaml`：路由表解析
- `lark-oapi`：飞书开放平台官方 SDK（M1-B 起使用）

## 目录结构

```
hermes-feishu/
├── README.md
├── pyproject.toml
├── requirements.txt
├── .env.example
├── .gitignore
├── config/
│   └── agents.yaml              # 路由表：feishu_app_id -> multica_agent_id
├── hermes_feishu/
│   ├── __init__.py
│   ├── __main__.py              # 入口：python -m hermes_feishu
│   ├── config.py                # pydantic-settings 配置加载
│   ├── log.py                   # 日志
│   ├── router.py                # 消息路由
│   ├── engine.py                # 核心引擎（M1-C）
│   ├── state.py                 # 状态持久化（M1-C）
│   ├── cli.py                   # CLI 辅助
│   ├── channel/                 # 消息通道
│   │   ├── __init__.py
│   │   ├── base.py              # Channel 抽象基类
│   │   ├── feishu.py            # 飞书适配（M1-B）
│   │   └── cards.py             # 飞书卡片构建（M1-B）
│   └── backend/                 # 下游 agent runtime
│       ├── __init__.py
│       ├── base.py              # Backend 抽象基类
│       └── multica.py           # Multica 桥接（M1-C）
├── scripts/
│   ├── start.ps1                # 启动（multica daemon + hermes-feishu）
│   ├── stop.ps1                 # 停止
│   └── install_autostart.ps1    # 注册开机自启（任务计划程序）
└── tests/
    └── test_smoke.py
```

## 依赖安装

建议使用虚拟环境：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# 或安装为可编辑包（含 dev 依赖）：
pip install -e ".[dev]"
```

## 配置

1. 复制环境变量模板：

   ```powershell
   Copy-Item .env.example .env
   ```

2. 在 `.env` 中填写真实值（**切勿提交 `.env`**）：

   | 变量 | 说明 | 默认值 |
   |------|------|--------|
   | `FEISHU_APP_ID` | 飞书应用 App ID | （空） |
   | `FEISHU_APP_SECRET` | 飞书应用 App Secret | （空） |
   | `MULTICA_BIN` | multica 可执行文件路径或名称 | `multica` |
   | `LOG_LEVEL` | 日志级别（DEBUG/INFO/WARNING/ERROR） | `INFO` |
   | `STATE_DIR` | 状态持久化目录 | `./state` |

3. 编辑路由表 `config/agents.yaml`，把飞书应用映射到 Multica agent：

   ```yaml
   agents:
     - feishu_app_id: "cli_your_feishu_app_id"
       multica_agent_id: "your-multica-agent-uuid"
   ```

> 密钥只通过环境变量注入，`.env` 已在 `.gitignore` 中忽略，绝不入库。

## 启动方式

### 直接运行

```powershell
python -m hermes_feishu
```

启动后会加载配置并打印占位信息（引擎在 M1-C 接入）。

### 脚本启动 / 停止

```powershell
# 启动 multica daemon + hermes-feishu
powershell -ExecutionPolicy Bypass -File scripts\start.ps1

# 停止
powershell -ExecutionPolicy Bypass -File scripts\stop.ps1
```

### 开机自启

```powershell
# 注册任务计划程序（登录时自动启动）
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1

# 卸载
Unregister-ScheduledTask -TaskName HermesFeishu -Confirm:$false
```

## 测试

```powershell
pytest
```

## 许可证

MIT
