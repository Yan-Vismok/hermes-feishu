"""Hermes-Feishu 桥接服务。

让 Multica agent 经飞书机器人与用户双向沟通。本包为 M1（单 agent + 单机器人
最小链路）的脚手架：

- M1-A：目录结构与配置注入（本阶段）
- M1-B：飞书通道适配（channel.feishu / channel.cards）
- M1-C：引擎与 Multica 桥接（engine / backend.multica）
"""

__version__ = "0.1.0"
