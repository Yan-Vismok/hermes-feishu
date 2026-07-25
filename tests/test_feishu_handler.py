"""Tests for the Feishu channel adapter (M1-B).

All tests mock lark-oapi - no real Feishu credentials or network access are
required. Event objects are built from the real lark-oapi model classes so the
parsing path exercises the same attribute layout production code uses.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import MagicMock

import pytest
from lark_oapi.api.im.v1 import P2ImMessageReceiveV1
from lark_oapi.api.im.v1.model.event_message import EventMessage
from lark_oapi.api.im.v1.model.event_sender import EventSender
from lark_oapi.api.im.v1.model.p2_im_message_receive_v1 import (
    P2ImMessageReceiveV1Data,
)
from lark_oapi.api.im.v1.model.user_id import UserId

from hermes_feishu.channel.base import Channel, NullChannel
from hermes_feishu.channel.cards import approval_card, clarify_card, text_card
from hermes_feishu.channel.feishu import FeishuChannel


def make_event(
    *,
    chat_id: str = "oc_test_chat",
    msg_id: str = "om_test_msg",
    text: str = "hello",
    open_id: str = "ou_test_sender",
    message_type: str = "text",
    content: str | None = None,
) -> P2ImMessageReceiveV1:
    """Build a realistic lark ``im.message.receive_v1`` event by attribute."""
    msg = EventMessage()
    msg.chat_id = chat_id
    msg.message_id = msg_id
    msg.message_type = message_type
    msg.content = content if content is not None else json.dumps({"text": text})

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


# --- parse_event -----------------------------------------------------------


def test_parse_event_extracts_text_message_fields():
    event = make_event(text="hello world")
    assert FeishuChannel.parse_event(event) == (
        "oc_test_chat",
        "om_test_msg",
        "hello world",
        "ou_test_sender",
    )


def test_parse_event_sender_id_falls_back_to_user_id():
    event = make_event()
    event.event.sender.sender_id.open_id = None
    event.event.sender.sender_id.user_id = "u_test"
    assert FeishuChannel.parse_event(event)[3] == "u_test"


def test_parse_event_non_text_returns_raw_content():
    event = make_event(message_type="post", content='{"title":"x"}')
    chat_id, _msg_id, text, sender_id = FeishuChannel.parse_event(event)
    assert text == '{"title":"x"}'
    assert chat_id == "oc_test_chat"
    assert sender_id == "ou_test_sender"


def test_parse_event_returns_none_for_malformed():
    # no event data at all
    assert FeishuChannel.parse_event(P2ImMessageReceiveV1()) is None
    # event data present but no message
    empty = P2ImMessageReceiveV1()
    empty.event = P2ImMessageReceiveV1Data()
    assert FeishuChannel.parse_event(empty) is None


# --- on_receive dispatch ---------------------------------------------------


async def test_on_receive_dispatches_to_sync_handler():
    channel = FeishuChannel("app", "secret")
    received: list[tuple[str, str, str, str]] = []

    def handler(chat_id, msg_id, text, sender_id):
        received.append((chat_id, msg_id, text, sender_id))

    await channel.on_message(handler)
    channel._on_receive(make_event(text="hi"))

    assert received == [("oc_test_chat", "om_test_msg", "hi", "ou_test_sender")]


async def test_on_receive_dispatches_to_async_handler_on_loop():
    channel = FeishuChannel("app", "secret")
    received: list[tuple[str, str, str, str]] = []

    async def handler(chat_id, msg_id, text, sender_id):
        received.append((chat_id, msg_id, text, sender_id))

    await channel.on_message(handler)
    channel._loop = asyncio.get_running_loop()
    channel._on_receive(make_event(text="async hi"))
    # yield control so the scheduled coroutine runs on the loop
    await asyncio.sleep(0.05)

    assert received == [("oc_test_chat", "om_test_msg", "async hi", "ou_test_sender")]


async def test_on_receive_without_handler_drops_message():
    channel = FeishuChannel("app", "secret")
    # no handler registered -> must not raise
    channel._on_receive(make_event())


async def test_on_receive_handler_exception_is_swallowed():
    channel = FeishuChannel("app", "secret")

    def handler(*args):
        raise RuntimeError("boom")

    await channel.on_message(handler)
    channel._on_receive(make_event())  # must not raise


async def test_on_receive_async_handler_exception_is_logged(caplog):
    """An exception raised inside an async handler body must be logged, not
    silently swallowed. The try/except in _on_receive only sees sync errors;
    async-body errors surface via the done-callback on the scheduled future."""
    channel = FeishuChannel("app", "secret")

    async def handler(*args):
        raise RuntimeError("ASYNC_BOOM")

    await channel.on_message(handler)
    channel._loop = asyncio.get_running_loop()

    with caplog.at_level("ERROR", logger="hermes_feishu.channel.feishu"):
        channel._on_receive(make_event())
        await asyncio.sleep(0.05)  # let the scheduled coroutine + callback run

    assert any(
        "async inbound handler raised" in r.message and "ASYNC_BOOM" in str(r.exc_info)
        for r in caplog.records
    )


# --- send_reply ------------------------------------------------------------


def _channel_with_mock_client() -> tuple[FeishuChannel, MagicMock]:
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.success.return_value = True
    mock_client.im.v1.message.create.return_value = mock_response
    channel = FeishuChannel("app", "secret", client=mock_client)
    return channel, mock_client


async def test_send_reply_text_builds_correct_request():
    channel, mock_client = _channel_with_mock_client()
    await channel.send_reply("oc_chat", "hello there")

    mock_client.im.v1.message.create.assert_called_once()
    req = mock_client.im.v1.message.create.call_args.args[0]
    assert req.receive_id_type == "chat_id"
    assert req.request_body.receive_id == "oc_chat"
    assert req.request_body.msg_type == "text"
    assert json.loads(req.request_body.content) == {"text": "hello there"}


async def test_send_reply_card_uses_interactive_msg_type():
    channel, mock_client = _channel_with_mock_client()
    card = approval_card("确认", "是否继续？")
    await channel.send_reply("oc_chat", "ignored", card=card)

    req = mock_client.im.v1.message.create.call_args.args[0]
    assert req.receive_id_type == "chat_id"
    assert req.request_body.msg_type == "interactive"
    assert json.loads(req.request_body.content) == card


async def test_send_reply_failure_raises(caplog):
    """An API-level send failure must raise so the engine can retry / avoid
    advancing the dedup cursor. Silently logging it (the old behavior)
    permanently lost the reply - the engine moved the cursor past it."""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.success.return_value = False
    mock_response.code = 230002
    mock_response.msg = "invalid receive_id"
    mock_client.im.v1.message.create.return_value = mock_response
    channel = FeishuChannel("app", "secret", client=mock_client)

    with caplog.at_level("ERROR"), pytest.raises(RuntimeError, match="send_reply failed"):
        await channel.send_reply("oc_chat", "hi")

    assert any("send_reply failed" in r.message for r in caplog.records)


async def test_send_reply_before_start_raises():
    channel = FeishuChannel("app", "secret")  # no client injected
    with pytest.raises(RuntimeError):
        await channel.send_reply("oc_chat", "hi")


# --- cards -----------------------------------------------------------------


def test_text_card_structure():
    card = text_card("T", "body")
    assert card["header"]["title"]["content"] == "T"
    assert card["elements"][0]["text"]["content"] == "body"


def test_approval_card_has_action_buttons():
    card = approval_card("确认", "是否继续？")
    action = next(e for e in card["elements"] if e.get("tag") == "action")
    values = [b["value"]["action"] for b in action["actions"]]
    assert values == ["approve", "reject"]
    # approve button styled primary, reject danger
    types = {b["value"]["action"]: b["type"] for b in action["actions"]}
    assert types["approve"] == "primary"
    assert types["reject"] == "danger"


def test_clarify_card_has_note():
    card = clarify_card("需要补充", "请说明细节", hint="回复即可")
    notes = [e for e in card["elements"] if e.get("tag") == "note"]
    assert notes
    assert notes[0]["elements"][0]["content"] == "回复即可"


# --- contract / NullChannel ------------------------------------------------


def test_feishu_and_null_are_channels():
    assert isinstance(FeishuChannel("a", "b"), Channel)
    assert isinstance(NullChannel(), Channel)


async def test_null_channel_implements_contract():
    nc = NullChannel()
    await nc.on_message(lambda *a: None)
    await nc.start()
    await nc.send_reply("oc_x", "hi")
    await nc.send_reply("oc_x", "hi", card=text_card("t", "b"))
    await nc.stop()
