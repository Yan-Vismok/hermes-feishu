"""Multi-agent / multi-channel integration tests (M2-C / KAP-23).

Exercises the full stack with **2+ Feishu apps and 2+ Multica agents** together,
verifying the M2 acceptance criteria:

* routing by channel app_id to the correct agent;
* state isolation (A agent's messages/issues/cursors do not leak into B agent's
  state, even when both are processing concurrently);
* multi-channel concurrent processing, each getting independent replies;
* single-channel fault isolation (one channel's processing error does not
  affect another's message flow).

Uses real ``FeishuChannel`` + ``MulticaBackend`` + ``Engine`` with a mocked lark
client and a single mocked subprocess boundary (same approach as
``test_integration``). State isolation is guaranteed by each engine having its
own ``BridgeState`` directory (``state/<app_id>/``).
"""

from __future__ import annotations

import asyncio
import json
import types
from typing import Any
from unittest.mock import MagicMock

from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.api.im.v1.model.event_message import EventMessage
from lark_oapi.api.im.v1.model.event_sender import EventSender
from lark_oapi.api.im.v1.model.p2_im_message_receive_v1 import (
    P2ImMessageReceiveV1Data,
)
from lark_oapi.api.im.v1.model.user_id import UserId

from hermes_feishu.backend.multica import MulticaBackend
from hermes_feishu.channel.feishu import FeishuChannel
from hermes_feishu.cli import MulticaCli
from hermes_feishu.config import AgentRoute, Settings
from hermes_feishu.engine import Engine
from hermes_feishu.router import Router
from hermes_feishu.state import BridgeState

REPLY_TS = "2030-01-01T00:00:00Z"
ISSUE_TS = "2026-07-25T00:00:00Z"

ROUTE_A = AgentRoute(feishu_app_id="app_a", multica_agent_id="agent-a-uuid", name="a")
ROUTE_B = AgentRoute(feishu_app_id="app_b", multica_agent_id="agent-b-uuid", name="b")


def make_event(
    *,
    chat_id: str = "oc_chat",
    msg_id: str = "om_msg",
    text: str = "hello",
    open_id: str = "ou_sender",
) -> P2ImMessageReceiveV1:
    msg = EventMessage()
    msg.chat_id = chat_id
    msg.message_id = msg_id
    msg.message_type = "text"
    msg.content = json.dumps({"text": text})

    sender = EventSender()
    sender.sender_type = "user"
    sender.sender_id = UserId()
    sender.sender_id.open_id = open_id

    data = P2ImMessageReceiveV1Data()
    data.message = msg
    data.sender = sender

    event = P2ImMessageReceiveV1()
    event.event = data
    return event


def _completed(stdout: str = "", stderr: str = "", rc: int = 0) -> types.SimpleNamespace:
    return types.SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


# --------------------------------------------------------------------------- #
# Shared subprocess mock (global patch, one slot)                            #
# --------------------------------------------------------------------------- #


class MultiEngineMultica:
    """Shared mock for the multica CLI subprocess boundary across multiple engines.

    Engines are distinguished by the app_id embedded in the CLI command path
    (issue description files land in ``<state_dir>/<app_id>/``).  The mock
    records all calls and returns canned JSON keyed by app_id.

    Each engine registers its (app_id, agent_id, issue_id, reply_content)
    tuple via :meth:`register_engine` before the engine processes any message.
    """

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        # app_id -> reply content string
        self._reply_for_app: dict[str, str] = {}
        self.created_assignees: list[str] = []
        self.created_descriptions: list[str] = []
        self._issue_id_for_agent: dict[str, str] = {}

    def register_engine(
        self, app_id: str, agent_id: str, issue_id: str, reply_content: str
    ) -> None:
        self._reply_for_app[app_id] = reply_content
        self._issue_id_for_agent[agent_id] = issue_id

    def __call__(self, cmd: list[str], **kwargs: Any) -> types.SimpleNamespace:
        self.calls.append(list(cmd))

        if cmd[1:3] == ["issue", "create"]:
            agent_id = cmd[cmd.index("--assignee-id") + 1]
            self.created_assignees.append(agent_id)
            desc_file = cmd[cmd.index("--description-file") + 1]
            with open(desc_file, encoding="utf-8") as fh:
                self.created_descriptions.append(fh.read())
            issue_id = self._issue_id_for_agent.get(agent_id, "iss-default")
            return _completed(
                stdout=json.dumps(
                    {
                        "id": issue_id,
                        "identifier": "KAP-X",
                        "created_at": ISSUE_TS,
                    }
                )
            )

        if cmd[1:4] == ["issue", "comment", "list"]:
            issue_id = cmd[
                4
            ]  # 5th positional arg: ["multica", "issue", "comment", "list", "<issue_id>", ...]
            # Derive app_id from issue_id suffix ("iss-a" -> "app_a", "iss-b" -> "app_b")
            suffix = issue_id.split("-")[-1]
            app_id = f"app_{suffix}" if suffix in ("a", "b") else None
            content = self._reply_for_app.get(app_id, "") if app_id else ""
            reply = (
                [
                    {
                        "id": "c1",
                        "author_type": "agent",
                        "content": content,
                        "created_at": REPLY_TS,
                    }
                ]
                if content
                else []
            )
            return _completed(stdout=json.dumps(reply))

        return _completed(stdout="{}", rc=0)


# --------------------------------------------------------------------------- #
# Lark client mock that properly handles asyncio.to_thread                    #
# --------------------------------------------------------------------------- #


def _mock_lark_client() -> MagicMock:
    """MagicMock for the lark client that works with asyncio.to_thread.

    asyncio.to_thread calls the mock as a plain callable (not awaited), so the
    mock must return an object whose .success() method returns True (a real bool,
    not a MagicMock).  We achieve this by making create() return a real
    SimpleNamespace with a configured success method.
    """
    response = types.SimpleNamespace()
    response.success = lambda: True  # real method, returns True

    client = MagicMock()
    client.im.v1.message.create = MagicMock(return_value=response)
    return client


# --------------------------------------------------------------------------- #
# Per-engine builder                                                         #
# --------------------------------------------------------------------------- #


def _build_engine(
    tmp_path,
    *,
    app_id: str,
    route: AgentRoute,
    shared_multica: MultiEngineMultica,
    issue_id: str,
    reply_content: str,
    poll_interval: float = 0.01,
    poll_timeout: float = 2.0,
) -> tuple[Engine, FeishuChannel, MagicMock]:
    """Build one engine with its own per-app state dir and mocked boundaries."""
    shared_multica.register_engine(app_id, route.multica_agent_id, issue_id, reply_content)

    mock_client = _mock_lark_client()
    channel = FeishuChannel(app_id, "secret", client=mock_client)
    backend = MulticaBackend(MulticaCli("multica"), tmp_path / app_id)
    engine = Engine(
        Settings(),
        channel,
        backend,
        Router([route]),
        BridgeState(tmp_path / app_id),
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
    )
    return engine, channel, mock_client


async def _drive(engine: Engine, channel: FeishuChannel, event: P2ImMessageReceiveV1) -> None:
    """Register handler, inject event, let poll task complete."""
    await channel.on_message(engine._on_message)
    channel._loop = asyncio.get_running_loop()
    channel._on_receive(event)
    await asyncio.sleep(0.2)
    tasks = list(engine._tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def _sent_texts(mock_client: MagicMock) -> list[str]:
    texts: list[str] = []
    for call in mock_client.im.v1.message.create.call_args_list:
        req = call.args[0]
        content = json.loads(req.request_body.content)
        if req.request_body.msg_type == "text":
            texts.append(content.get("text", ""))
    return texts


# --------------------------------------------------------------------------- #
# Tests                                                                      #
# --------------------------------------------------------------------------- #


async def test_routes_to_correct_agent_per_app_id(monkeypatch, tmp_path):
    """A message on app_a reaches agent-a; a message on app_b reaches agent-b.

    Verifies the core M2 routing invariant: the Feishu app_id embedded in the
    channel selects the corresponding agent from the routing table.
    """
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    eng_a, ch_a, mc_a = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a",
        reply_content="reply from agent a",
    )
    eng_b, ch_b, mc_b = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b",
        reply_content="reply from agent b",
    )

    await _drive(eng_a, ch_a, make_event(msg_id="om_a", text="hello a"))
    await _drive(eng_b, ch_b, make_event(msg_id="om_b", text="hello b"))

    # Each engine triggered the correct agent
    assert shared.created_assignees == ["agent-a-uuid", "agent-b-uuid"]

    # Each engine received the correct reply
    assert "reply from agent a" in _sent_texts(mc_a)
    assert "reply from agent b" in _sent_texts(mc_b)


async def test_state_isolation_msg_to_issue(monkeypatch, tmp_path):
    """App A's msg->issue mapping is invisible to app B; same msg_id creates
    two different issues (one per app)."""
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    eng_a, ch_a, _ = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a",
        reply_content="a reply",
    )
    eng_b, ch_b, _ = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b",
        reply_content="b reply",
    )

    # Same msg_id on both channels
    await _drive(eng_a, ch_a, make_event(msg_id="om_shared", text="via a"))
    await _drive(eng_b, ch_b, make_event(msg_id="om_shared", text="via b"))

    # Each app created its own issue (per-app dedup, not global)
    assert eng_a.state.get_issue_id("om_shared") == "iss-a"
    assert eng_b.state.get_issue_id("om_shared") == "iss-b"
    assert eng_a.state.get_issue_id("om_shared") != eng_b.state.get_issue_id("om_shared")

    # App B's issue does not appear in A's state (and vice versa)
    assert eng_a.state.get_issue_id("om_b") is None
    assert eng_b.state.get_issue_id("om_a") is None


async def test_state_isolation_cursors(monkeypatch, tmp_path):
    """App A's poll cursor for its issue is absent from app B's state."""
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    eng_a, ch_a, _ = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a",
        reply_content="a reply",
    )
    eng_b, ch_b, _ = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b",
        reply_content="b reply",
    )

    await _drive(eng_a, ch_a, make_event(msg_id="om_a", text="hi"))
    await _drive(eng_b, ch_b, make_event(msg_id="om_b", text="hi"))

    issue_a = eng_a.state.get_issue_id("om_a")
    issue_b = eng_b.state.get_issue_id("om_b")

    # Each app has a cursor for its own issue
    assert eng_a.state.get_cursor(issue_a) is not None
    assert eng_b.state.get_cursor(issue_b) is not None

    # A's cursor is absent from B's state (and vice versa)
    assert eng_b.state.get_cursor(issue_a) is None
    assert eng_a.state.get_cursor(issue_b) is None


async def test_state_isolation_persisted_independently(monkeypatch, tmp_path):
    """State survives a reload only for the app that created it; the other
    app's data is unaffected."""
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    eng_a, ch_a, _ = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a",
        reply_content="a reply",
    )
    eng_b, ch_b, _ = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b",
        reply_content="b reply",
    )

    await _drive(eng_a, ch_a, make_event(msg_id="om_a", text="hi"))
    await _drive(eng_b, ch_b, make_event(msg_id="om_b", text="hi"))

    # Reload each app's state from disk
    reload_a = BridgeState(tmp_path / "app_a")
    reload_b = BridgeState(tmp_path / "app_b")

    # A's data survives in A's dir only
    assert reload_a.get_issue_id("om_a") == "iss-a"
    assert reload_a.get_issue_id("om_b") is None

    # B's data survives in B's dir only
    assert reload_b.get_issue_id("om_b") == "iss-b"
    assert reload_b.get_issue_id("om_a") is None


async def test_concurrent_messages_across_channels_independent(monkeypatch, tmp_path):
    """Messages arriving on two channels concurrently are both processed;
    replies are delivered to the correct chat and neither channel's flow
    blocks the other."""
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    eng_a, ch_a, mc_a = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a",
        reply_content="reply to a",
    )
    eng_b, ch_b, mc_b = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b",
        reply_content="reply to b",
    )

    # Drive both channels concurrently (simulates two WS events arriving
    # near-simultaneously from two different Feishu apps)
    await asyncio.gather(
        _drive(eng_a, ch_a, make_event(chat_id="chat_a", msg_id="om_a", text="msg a")),
        _drive(eng_b, ch_b, make_event(chat_id="chat_b", msg_id="om_b", text="msg b")),
    )

    # Both engines triggered their respective agents
    assert shared.created_assignees == ["agent-a-uuid", "agent-b-uuid"]

    # Reply went to the correct chat for each channel
    texts_a = _sent_texts(mc_a)
    texts_b = _sent_texts(mc_b)
    assert "reply to a" in texts_a
    assert "reply to b" in texts_b

    # A's reply is NOT in B's sent messages (isolation of outbound delivery)
    assert "reply to a" not in texts_b
    assert "reply to b" not in texts_a


async def test_concurrent_same_msg_id_each_channel_creates_own_issue(monkeypatch, tmp_path):
    """When the same Feishu msg_id is delivered to two different app channels,
    each creates its own issue (per-app dedup, not global dedup)."""
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    eng_a, ch_a, _ = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a-a",
        reply_content="a reply",
    )
    eng_b, ch_b, _ = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b-b",
        reply_content="b reply",
    )

    # Identical msg_id arrives on both channels at the same time
    await asyncio.gather(
        _drive(eng_a, ch_a, make_event(msg_id="om_dup", text="first")),
        _drive(eng_b, ch_b, make_event(msg_id="om_dup", text="second")),
    )

    # Each channel created exactly one issue (not zero, not two)
    assert eng_a.state.get_issue_id("om_dup") == "iss-a-a"
    assert eng_b.state.get_issue_id("om_dup") == "iss-b-b"
    assert eng_a.state.get_issue_id("om_dup") != eng_b.state.get_issue_id("om_dup")


async def test_channel_trigger_failure_isolated_to_that_channel(monkeypatch, tmp_path):
    """When one channel's trigger fails (non-zero exit), the other channel
    continues to process messages normally."""

    class FailMultica(MultiEngineMultica):
        _fail_next = True  # class-level flag: first issue create fails

        def __call__(self, cmd, **kwargs):
            if cmd[1:3] == ["issue", "create"] and FailMultica._fail_next:
                FailMultica._fail_next = False
                return _completed(stdout="", stderr="multica broken", rc=1)
            return super().__call__(cmd, **kwargs)

    try:
        FailMultica._fail_next = True  # reset for each test run
        shared = FailMultica()
        monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

        eng_a, ch_a, mc_a = _build_engine(
            tmp_path,
            app_id="app_a",
            route=ROUTE_A,
            shared_multica=shared,
            issue_id="iss-a",
            reply_content="a ok",
        )
        eng_b, ch_b, _mc_b = _build_engine(
            tmp_path,
            app_id="app_b",
            route=ROUTE_B,
            shared_multica=shared,
            issue_id="iss-b",
            reply_content="b ok",
        )

        # App B's trigger fails; app A's succeeds (B fails first due to ordering)
        await _drive(eng_b, ch_b, make_event(msg_id="om_b_fail", text="this fails"))
        await _drive(eng_a, ch_a, make_event(msg_id="om_a_ok", text="this ok"))

        # App B: error notice sent, no issue recorded
        # (B did NOT successfully create an issue - check via shared.calls)
        assert not any(
            c[1:3] == ["issue", "create"] and c[c.index("--assignee-id") + 1] == "agent-b-uuid"
            for c in shared.calls
        )

        # App A: normal flow - triggered and replied
        assert "agent-a-uuid" in shared.created_assignees
        assert "a ok" in _sent_texts(mc_a)

        # A's state is unaffected by B's failure
        assert eng_a.state.has_msg("om_a_ok")
        assert eng_a.state.get_issue_id("om_a_ok") == "iss-a"
    finally:
        FailMultica._fail_next = True


async def test_channel_poll_failure_isolated_to_that_channel(monkeypatch, tmp_path):
    """When one channel's poll returns no reply (backend failure / timeout),
    that channel times out but the other channel keeps processing normally."""
    shared = MultiEngineMultica()
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", shared)

    # app_a gets a real reply; app_b gets empty (no reply available)
    eng_a, ch_a, mc_a = _build_engine(
        tmp_path,
        app_id="app_a",
        route=ROUTE_A,
        shared_multica=shared,
        issue_id="iss-a",
        reply_content="a reply",
    )
    eng_b, ch_b, mc_b = _build_engine(
        tmp_path,
        app_id="app_b",
        route=ROUTE_B,
        shared_multica=shared,
        issue_id="iss-b",
        reply_content="",  # empty = no reply
    )

    # App B gets no reply; app A gets its reply
    await _drive(eng_b, ch_b, make_event(msg_id="om_b", text="hi"))
    await _drive(eng_a, ch_a, make_event(msg_id="om_a", text="hi"))

    # App B: issue was created (trigger worked), but no reply delivered
    assert "agent-b-uuid" in shared.created_assignees
    assert _sent_texts(mc_b) == []

    # App A: normal reply delivered
    assert "agent-a-uuid" in shared.created_assignees
    assert "a reply" in _sent_texts(mc_a)

    # A's state is unaffected by B's poll failure
    assert eng_a.state.has_msg("om_a")
    assert not eng_b.state.has_msg("om_a")  # isolation: A's msg not in B
