# Hermes-Feishu

A bridge that connects **Multica agents** to end users through a **Feishu (Lark)
bot**, enabling bidirectional messaging. Users chat with a Feishu bot; the bridge
routes the message to the right Multica agent, runs it, and delivers the agent's
reply back to the Feishu chat.

> **Status:** M1 (single agent + single bot, minimal link) landed: scaffold +
> config/secret injection (M1-A), Feishu adapter (M1-B: lark-oapi WebSocket
> long-connection inbound + `im/v1` outbound + interactive card skeletons),
> bridge engine + Multica adapter + router + persistent state (M1-C), and
> integration tests + live E2E (M1-D).
>
> **M2-A** adds **multi-app wiring**: one bridge process hosts several Feishu
> apps at once, each mapped to its own Multica agent. Credentials are per app
> (read from `FEISHU_APP_SECRET__<APP_ID>` env vars, never committed); each app
> gets an independent channel/backend/engine with per-app state isolation and
> fault isolation so one channel crash does not take down the others.

## Tech stack

- Python 3.11+
- [lark-oapi](https://open.feishu.cn/document) — Feishu/Lark SDK
- [pydantic](https://docs.pydantic.dev/) + [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) — config & validation
- [PyYAML](https://pyyaml.org/) — agent routing table
- Dependency management via `pyproject.toml` + `requirements.txt`

## Directory structure

```
hermes-feishu/
├── README.md
├── pyproject.toml
├── requirements.txt
├── .env.example
├── .gitignore
├── config/
│   └── agents.yaml            # Feishu app -> Multica agent routing table
├── hermes_feishu/
│   ├── __init__.py
│   ├── __main__.py            # entry point: python -m hermes_feishu
│   ├── config.py              # pydantic-settings + agents.yaml loader
│   ├── log.py                 # logging setup
│   ├── router.py              # Feishu app -> Multica agent routing
│   ├── engine.py              # bridge engine (wired in M1-C)
│   ├── state.py               # JSON runtime state helpers
│   ├── cli.py                 # `hermes-feishu` console script
│   ├── channel/               # transport adapters (Feishu)
│   │   ├── base.py
│   │   ├── feishu.py
│   │   └── cards.py
│   └── backend/               # agent-side adapters (Multica)
│       ├── base.py
│       └── multica.py
├── scripts/
│   ├── start.ps1              # start the bridge (+ optional multica daemon)
│   ├── stop.ps1               # stop the bridge
│   └── install_autostart.ps1  # register a logon scheduled task
└── tests/
    ├── test_scaffold.py
    ├── test_feishu_handler.py
    ├── test_multica_bridge.py
    ├── test_router.py
    ├── test_engine.py
    ├── test_state.py
    ├── test_integration.py
    ├── test_config.py        # M2-A: per-app config + credential resolution
    └── test_assembly.py      # M2-A: multi-channel assembly + fault isolation
```

## Setup

### 1. Clone & create a virtualenv

```powershell
git clone https://github.com/Yan-Vismok/hermes-feishu.git
cd hermes-feishu
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# or, for an editable install with dev tools:
pip install -e ".[dev]"
```

### 2. Configure environment variables

Copy the example env file and fill in real values. **Never commit `.env`** — it
is git-ignored. Secrets are only ever read from the environment / `.env`.

```powershell
Copy-Item .env.example .env
```

`.env`:

| Variable                            | Description                                  | Default   |
| ----------------------------------- | -------------------------------------------- | --------- |
| `FEISHU_APP_SECRET__<APP_ID>`       | Per-app Feishu secret (one per route; `<APP_ID>` is the route's `feishu_app_id`) | _(empty)_ |
| `MULTICA_BIN`                       | Path/name of the `multica` CLI executable    | `multica` |
| `LOG_LEVEL`                         | Logging level (`DEBUG`/`INFO`/`WARNING`/...) | `INFO`    |
| `STATE_DIR`                         | Directory for runtime JSON state files (per-app subdirs) | `./state` |

> App IDs and agent mappings live in `config/agents.yaml`; only the **secrets**
> come from the environment (one `FEISHU_APP_SECRET__<APP_ID>` per app), so no
> secret is ever committed.

### 3. Configure the routing table

Edit `config/agents.yaml` to map each Feishu app to a Multica agent. One bridge
process hosts every app/agent pair listed:

```yaml
agents:
  - feishu_app_id: "cli_your_real_app_id"
    multica_agent_id: "your-multica-agent-uuid"
    name: "my-agent"
  - feishu_app_id: "cli_another_app_id"
    multica_agent_id: "another-multica-agent-uuid"
    name: "support"
```

Then provide each app's secret via `FEISHU_APP_SECRET__<APP_ID>` (see step 2).
A route whose secret is not set is listed in the dry-run summary but not
started.

## Running

### Run directly

```powershell
python -m hermes_feishu
```

This loads the configuration. With no `FEISHU_APP_SECRET__<APP_ID>` resolved it
prints a dry-run summary listing every configured route and exits. With at
least one resolved secret it starts one channel/backend/engine per live route
concurrently and runs the long-lived message loop.

### Run via the console script

```powershell
hermes-feishu run
hermes-feishu --version
```

### Windows start / stop / autostart

```powershell
# Start the bridge (and the Multica daemon)
.\scripts\start.ps1 -WithMulticaDaemon

# Stop the bridge
.\scripts\stop.ps1

# Register a logon scheduled task so the bridge auto-starts after reboot
.\scripts\install_autostart.ps1
```

## Tests

```powershell
pytest
```

## Security

- `.env` is git-ignored; secrets are injected exclusively via environment
  variables (or a local `.env` that is never committed).
- Runtime state files (`state/*.json`, `*.db`) are git-ignored.
- `.env.example` contains only placeholders — no real credentials.