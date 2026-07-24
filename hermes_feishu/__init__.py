"""Hermes-Feishu bridge.

Connects Multica agents to end users through a Feishu (Lark) bot, enabling
bidirectional messaging. The package contains:

* ``channel``  - transport adapters (Feishu) implementing the Channel interface
* ``backend``  - agent-side adapters (Multica CLI) implementing the Backend interface
* ``router``   - maps Feishu apps to Multica agents (+ optional sender whitelist)
* ``engine``   - wires channels to backends and drives the message loop
* ``state``    - persistent JSON runtime state (msg->issue dedup, cursors)
* ``config``   - settings loaded from env vars + agents.yaml
* ``multica_cli`` - centralized multica CLI subprocess wrapper
"""

__version__ = "0.1.0"