"""End-to-end integration tests for the M1 bridge (KAP-19 / M1-D).

These tests wire the **real** adapters together - ``FeishuChannel``,
``MulticaBackend`` + ``MulticaCli``, ``Router``, ``BridgeState`` and ``Engine`` -
and mock only the two external boundaries:

* **Feishu (lark-oapi):** the inbound event is a real ``P2ImMessageReceiveV1``
  built from lark model classes and fed to ``FeishuChannel._on_receive``; the
  outbound ``im/v1/messages`` call goes to an injected mock lark client.
* **Multica CLI:** ``subprocess.run`` is monkeypatched so ``multica issue create``
  and ``multica issue comment list`` return canned JSON without a real binary or
  network.

This exercises the full chain the unit tests skip by using fakes:

    inbound Feishu event
      -> FeishuChannel._on_receive (parse + thread->loop hop)
      -> Engine._on_message (route + dedup + trigger)
      -> MulticaBackend.trigger_agent -> MulticaCli -> (mocked) subprocess
      -> Engine._poll_and_reply -> MulticaBackend.await_reply -> (mocked) subprocess
      -> FeishuChannel.send_reply -> (mocked) lark im/v1 create
"""

from __future__ import annotations

import asyncio
import json
import types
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

# A far-future timestamp so mock agent replies always sort after the engine's
# poll cursor. Keeps the tests deterministic and non-flaky.
REPLY_TS = "2030-01-01T00:00:00Z"
# Server-side issue creation time returned by the mocked `multica issue create`.
# Strictly before REPLY_TS so the agent reply is always delivered.
ISSUE_TS = "2026-07-25T00:00:00Z"

ROUTE_A = AgentRoute(feishu_app_id="cli_a", multica_agent_id="agent-a-uuid", name="a")
ROUTE_B = AgentRoute(feishu_app_id="cli_b", multica_agent_id="agent-b-uuid", name="b")


def make_event(
    *,
    chat_id: str = "oc_chat",
    msg_id: str = "om_msg",
    text: str = "hello",
    open_id: str = "ou_sender",
) -> P2ImMessageReceiveV1:
    """Build a realistic lark ``im.message.receive_v1`` event by attribute."""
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


def _mock_lark_client() -> MagicMock:
    """A mock lark client whose im.v1.message.create always succeeds."""
    client = MagicMock()
    response = MagicMock()
    response.success.return_value = True
    client.im.v1.message.create.return_value = response
    return client


class FakeMultica:
    """Configurable mock for the multica CLI subprocess boundary.

    Records every invocation on ``self.calls`` (list of cmd lists) and serves
    canned JSON for ``issue create`` / ``issue comment list``. ``create_replies``
    is a list of comment-list payloads consumed one per ``list`` call, so a test
    can make the agent reply on the first poll, the second, or never.
    """

    def __init__(
        self,
        *,
        issue_id: str = "iss-1",
        issue_created_at: str = ISSUE_TS,
        create_replies: list[list[dict]] | None = None,
        create_rc: int = 0,
        create_stderr: str = "",
    ) -> None:
        self.issue_id = issue_id
        self.issue_created_at = issue_created_at
        self.create_replies = list(create_replies) if create_replies is not None else []
        self.create_rc = create_rc
        self.create_stderr = create_stderr
        self.calls: list[list[str]] = []
        self.created_titles: list[str] = []
        self.created_descriptions: list[str] = []
        self.created_assignees: list[str] = []

    def __call__(self, cmd, **kwargs):  # subprocess.run signature
        self.calls.append(list(cmd))
        if cmd[1:3] == ["issue", "create"]:
            if self.create_rc != 0:
                return _completed(stdout="", stderr=self.create_stderr or "boom", rc=self.create_rc)
            # capture the title + description file content + assignee
            i = cmd.index("--title")
            self.created_titles.append(cmd[i + 1])
            i = cmd.index("--assignee-id")
            self.created_assignees.append(cmd[i + 1])
            i = cmd.index("--description-file")
            with open(cmd[i + 1], encoding="utf-8") as fh:
                self.created_descriptions.append(fh.read())
            return _completed(
                stdout=json.dumps(
                    {
                        "id": self.issue_id,
                        "identifier": "KAP-1",
                        "created_at": self.issue_created_at,
                    }
                )
            )
        if cmd[1:4] == ["issue", "comment", "list"]:
            replies = self.create_replies.pop(0) if self.create_replies else []
            return _completed(stdout=json.dumps(replies))
        return _completed(stdout="{}", rc=0)


def _build_engine(
    monkeypatch,
    tmp_path,
    *,
    app_id: str = "cli_a",
    routes: list[AgentRoute] | None = None,
    fake_multica: FakeMultica | None = None,
    poll_interval: float = 0.01,
    poll_timeout: float = 2.0,
) -> tuple[Engine, FeishuChannel, FakeMultica, MagicMock]:
    """Build a real engine wired with real adapters + mocked boundaries."""
    routes = routes if routes is not None else [ROUTE_A]
    fake_multica = fake_multica or FakeMultica()

    # Patch subprocess.run at the CLI boundary (auto-undone by the fixture).
    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", fake_multica)

    mock_client = _mock_lark_client()
    channel = FeishuChannel(app_id, "secret", client=mock_client)
    backend = MulticaBackend(MulticaCli("multica"), tmp_path / "state")
    engine = Engine(
        Settings(),
        channel,
        backend,
        Router(routes),
        BridgeState(tmp_path / "state"),
        poll_interval=poll_interval,
        poll_timeout=poll_timeout,
    )
    return engine, channel, fake_multica, mock_client


async def _drive(engine: Engine, channel: FeishuChannel, event: P2ImMessageReceiveV1) -> None:
    """Register the engine handler, point the channel at the running loop, push
    one inbound event, and let the background poll task run to completion."""
    await channel.on_message(engine._on_message)
    channel._loop = asyncio.get_running_loop()
    channel._on_receive(event)
    # Let _on_message + the _poll_and_reply task run. 0.2s is ample for the
    # mocked (instant) subprocess calls and a 0.01s poll interval.
    await asyncio.sleep(0.2)
    tasks = list(engine._tasks)
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def _sent_texts(mock_client: MagicMock) -> list[str]:
    """Texts sent via lark im/v1 message.create (decoded from request content)."""
    texts: list[str] = []
    for call in mock_client.im.v1.message.create.call_args_list:
        req = call.args[0]
        content = json.loads(req.request_body.content)
        if req.request_body.msg_type == "text":
            texts.append(content.get("text", ""))
    return texts


# --- full chain: message in -> agent trigger -> reply out -------------------


async def test_full_chain_triggers_agent_and_delivers_reply(monkeypatch, tmp_path):
    fake = FakeMultica(
        create_replies=[
            [
                {
                    "id": "c1",
                    "author_type": "agent",
                    "content": "订单已查到：#12345 已发货",
                    "created_at": REPLY_TS,
                }
            ]
        ]
    )
    engine, channel, fake, mock_client = _build_engine(monkeypatch, tmp_path, fake_multica=fake)

    await _drive(engine, channel, make_event(text="请帮我查一下订单 #12345"))

    # 1) inbound -> multica issue create with the user text + correct agent
    assert any(c[1:3] == ["issue", "create"] for c in fake.calls)
    assert fake.created_descriptions == ["请帮我查一下订单 #12345"]
    assert fake.created_assignees == ["agent-a-uuid"]

    # 2) polling -> multica comment list was called (with --since cursor)
    list_calls = [c for c in fake.calls if c[1:4] == ["issue", "comment", "list"]]
    assert list_calls
    assert list_calls[0][4] == "iss-1"  # issue id positional arg
    assert "--since" in list_calls[0]

    # 3) reply -> sent back to the Feishu chat as a text message
    assert "订单已查到：#12345 已发货" in _sent_texts(mock_client)
    sent_req = mock_client.im.v1.message.create.call_args.args[0]
    assert sent_req.request_body.receive_id == "oc_chat"
    assert sent_req.receive_id_type == "chat_id"

    # 4) state recorded the mapping + advanced the cursor
    assert engine.state.has_msg("om_msg")
    assert engine.state.get_issue_id("om_msg") == "iss-1"
    # Defect 1: after delivery the cursor is the reply's server-side created_at
    # (not local now), so a re-poll would not re-deliver it.
    assert engine.state.get_cursor("iss-1") == REPLY_TS


async def test_full_chain_dedups_duplicate_message_id(monkeypatch, tmp_path):
    fake = FakeMultica(
        create_replies=[
            [
                {
                    "author_type": "agent",
                    "content": "reply",
                    "created_at": REPLY_TS,
                }
            ]
        ]
    )
    engine, channel, fake, _mock_client = _build_engine(monkeypatch, tmp_path, fake_multica=fake)

    await _drive(engine, channel, make_event(msg_id="om_dup", text="first"))
    # same msg_id again, different text -> must NOT trigger a second issue
    channel._on_receive(make_event(msg_id="om_dup", text="second"))
    await asyncio.sleep(0.1)

    create_calls = [c for c in fake.calls if c[1:3] == ["issue", "create"]]
    assert len(create_calls) == 1
    assert fake.created_descriptions == ["first"]  # second was dropped
    assert engine.state.get_issue_id("om_dup") == "iss-1"


async def test_full_chain_polls_until_reply_on_second_poll(monkeypatch, tmp_path):
    # first poll: no comments; second poll: agent reply appears
    fake = FakeMultica(
        create_replies=[
            [],
            [{"author_type": "agent", "content": "late reply", "created_at": REPLY_TS}],
        ]
    )
    engine, channel, fake, mock_client = _build_engine(monkeypatch, tmp_path, fake_multica=fake)

    await _drive(engine, channel, make_event(text="hi"))

    list_calls = [c for c in fake.calls if c[1:4] == ["issue", "comment", "list"]]
    assert len(list_calls) >= 2  # polled at least twice
    assert "late reply" in _sent_texts(mock_client)
    # reply delivered exactly once
    assert _sent_texts(mock_client).count("late reply") == 1


async def test_full_chain_no_reply_within_timeout_sends_nothing(monkeypatch, tmp_path):
    fake = FakeMultica(create_replies=[])  # agent never replies
    engine, channel, fake, mock_client = _build_engine(
        monkeypatch, tmp_path, fake_multica=fake, poll_interval=0.01, poll_timeout=0.05
    )

    await _drive(engine, channel, make_event(text="hi"))
    # poll_timeout elapses -> no reply sent (but issue was still created)
    assert _sent_texts(mock_client) == []
    assert any(c[1:3] == ["issue", "create"] for c in fake.calls)
    assert engine.state.has_msg("om_msg")


async def test_full_chain_trigger_failure_sends_error_notice(monkeypatch, tmp_path):
    fake = FakeMultica(create_rc=1, create_stderr="multica: auth failed")
    engine, channel, fake, mock_client = _build_engine(monkeypatch, tmp_path, fake_multica=fake)

    await _drive(engine, channel, make_event(text="hi"))

    # trigger failed -> error notice to the user; no polling, no reply
    texts = _sent_texts(mock_client)
    assert any("触发 agent 失败" in t for t in texts)
    assert not any(c[1:4] == ["issue", "comment", "list"] for c in fake.calls)
    # failed trigger must not record a msg->issue mapping (so a retry can re-trigger)
    assert not engine.state.has_msg("om_msg")


async def test_full_chain_no_route_sends_notice_and_does_not_trigger(monkeypatch, tmp_path):
    fake = FakeMultica()
    # channel app_id is unknown and there is no single fallback route
    engine, channel, fake, mock_client = _build_engine(
        monkeypatch, tmp_path, app_id="cli_unknown", routes=[], fake_multica=fake
    )

    await _drive(engine, channel, make_event(text="hi"))

    assert not any(c[1:3] == ["issue", "create"] for c in fake.calls)
    assert any("未配置" in t for t in _sent_texts(mock_client))


async def test_full_chain_routes_by_channel_app_id(monkeypatch, tmp_path):
    fake = FakeMultica(
        create_replies=[
            [
                {
                    "author_type": "agent",
                    "content": "ok-b",
                    "created_at": REPLY_TS,
                }
            ]
        ]
    )
    engine, channel, fake, mock_client = _build_engine(
        monkeypatch,
        tmp_path,
        app_id="cli_b",
        routes=[ROUTE_A, ROUTE_B],
        fake_multica=fake,
    )

    await _drive(engine, channel, make_event(text="hi"))

    # routed to agent-b (matched by the channel's app_id), not agent-a
    assert fake.created_assignees == ["agent-b-uuid"]
    assert "ok-b" in _sent_texts(mock_client)


async def test_full_chain_empty_issue_id_sends_error_notice(monkeypatch, tmp_path):
    # multica returns 200 OK but no issue id -> MulticaCliError -> treated as trigger failure
    fake = FakeMultica()
    fake.issue_id = ""  # create_issue raises MulticaCliError on empty id
    engine, channel, fake, mock_client = _build_engine(monkeypatch, tmp_path, fake_multica=fake)

    await _drive(engine, channel, make_event(text="hi"))

    assert any("触发 agent 失败" in t for t in _sent_texts(mock_client))
    assert not engine.state.has_msg("om_msg")
