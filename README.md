# Hermes-Feishu

A bridge that connects **Multica agents** to end users through a **Feishu (Lark)
bot**, enabling bidirectional messaging. Users chat with a Feishu bot; the bridge
routes the message to the right Multica agent, runs it, and delivers the agent's
reply back to the Feishu chat.

## Interactive confirmations (M3-B)

`confirmation_card()` creates an interactive card with confirm and reject
buttons. Each action carries the target Multica `issue_id` plus Feishu
`chat_id`, `msg_id`, and a correlation id. The WebSocket callback is converted
to a transport-neutral `CardAction`; the engine appends the result to the
existing Multica issue and persists the callback key so retries or repeated
clicks do not append twice. Callback tokens and raw payloads are never logged.

The automated tests mock lark-oapi events and the Multica CLI boundary. A real
end-to-end check still requires a published Feishu app with card-action event
delivery enabled, valid app credentials, and an authenticated `multica login`.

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

## Group chat @mention (M3-A)

Starting from M3, Hermes-Feishu supports group chat scenarios:

### How it works

- **Private (p2p) messages** are handled as before — every message sent to the
  bot is forwarded to the configured Multica agent. No @mention is required.
- **Group chat messages** are only processed when the bot is **@mentioned**
  (e.g., `@MyBot 帮我查天气`). Messages that do not @mention the bot are
  silently dropped — they never create a Multica issue or consume resources.
- The bot's @mention prefix is **automatically stripped** before the text
  reaches the Multica agent, so the agent sees clean user input
  (e.g., `帮我查天气` instead of `@MyBot 帮我查天气`).

### Technical details

| Aspect | Behaviour |
|---|---|
| Chat type detection | `chat_type` field from the Feishu event (`"p2p"` / `"group"`) |
| Bot identification | Matches Feishu mentions where `id_type == "app_id"` and the `id` equals the channel's `app_id` |
| Text cleaning | The bot's mention key (e.g. `@_user_1`) is stripped from the beginning of the message text |
| Routing | Still follows `app_id → multica_agent_id`; multi-agent routing by mention target is **not yet implemented** (future work) |
| Real-time E2E | Requires ≥2 Feishu apps with valid credentials in a group chat + local `multica login` — not available in this mock delivery |

### Limitations

- Only one bot per app can be @mentioned; if multiple bots share a group,
  each bot processes only messages that mention it.
- Card-action callbacks (confirm/reject) are supported in mock mode (PR #13).
  Real E2E verification requires a published Feishu app with card action event
  delivery, valid credentials, and local `multica login`.
- Real Feishu credentials and a group chat with the bot installed are
  required for end-to-end verification. Mock tests cover the parsing and
  filtering logic.

## Security

- `.env` is git-ignored; secrets are injected exclusively via environment
  variables (or a local `.env` that is never committed).
- Runtime state files (`state/*.json`, `*.db`) are git-ignored.
- `.env.example` contains only placeholders — no real credentials.
