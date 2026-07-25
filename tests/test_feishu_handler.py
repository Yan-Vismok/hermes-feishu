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
from lark_oapi.api.im.v1.model.mention import Mention
from lark_oapi.api.im.v1.model.p2_im_message_receive_v1 import (
    P2ImMessageReceiveV1Data,
)
from lark_oapi.api.im.v1.model.user_id import UserId

from hermes_feishu.channel.base import (
    Channel,
    ChannelError,
    ChatMessage,
    NullChannel,
)
from hermes_feishu.channel.base import (
    Mention as BaseMention,
)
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
    chat_type: str = "p2p",
    mentions: list[Mention] | None = None,
) -> P2ImMessageReceiveV1:
    """Build a realistic lark ``im.message.receive_v1`` event by attribute."""
    msg = EventMessage()
    msg.chat_id = chat_id
    msg.message_id = msg_id
    msg.message_type = message_type
    msg.chat_type = chat_type
    msg.content = content if content is not None else json.dumps({"text": text})
    if mentions is not None:
        msg.mentions = mentions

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


# --- parse_event_extended ---------------------------------------------------


def test_parse_event_extended_p2p():
    """Private chat returns ChatMessage with chat_type='p2p' and no mentions."""
    event = make_event(text="hello")
    result = FeishuChannel.parse_event_extended(event)
    assert isinstance(result, ChatMessage)
    assert result.chat_id == "oc_test_chat"
    assert result.msg_id == "om_test_msg"
    assert result.text == "hello"
    assert result.sender_id == "ou_test_sender"
    assert result.chat_type == "p2p"
    assert result.mentions == []
    assert result.is_mentioned is False
    assert result.clean_text == "hello"  # no stripping for p2p


def test_parse_event_extended_group_without_mention():
    """Group chat without bot @mention: is_mentioned=False."""
    event = make_event(text="hello everyone", chat_type="group")
    result = FeishuChannel.parse_event_extended(event, app_id="cli_test_bot")
    assert result is not None
    assert result.chat_type == "group"
    assert result.is_mentioned is False
    assert result.mentions == []


def test_parse_event_extended_group_with_bot_mention():
    """Group chat with bot @mention: is_mentioned=True, clean_text strips prefix."""
    from lark_oapi.api.im.v1.model.mention import Mention as LarkMention

    m = LarkMention()
    m.key = "_user_1"
    m.id = "cli_test_bot"
    m.id_type = "app_id"
    m.name = "MyBot"

    event = make_event(
        text="@_user_1 帮我查天气",
        content=json.dumps({"text": "@_user_1 帮我查天气"}),
        chat_type="group",
        mentions=[m],
    )
    result = FeishuChannel.parse_event_extended(event, app_id="cli_test_bot")
    assert result is not None
    assert result.chat_type == "group"
    assert result.is_mentioned is True
    assert len(result.mentions) == 1
    assert result.mentions[0].key == "_user_1"
    assert result.mentions[0].id == "cli_test_bot"
    assert result.mentions[0].id_type == "app_id"
    assert result.mentions[0].name == "MyBot"
    # clean_text should have the @mention prefix stripped
    assert result.clean_text == "帮我查天气"
    # original text preserved
    assert result.text == "@_user_1 帮我查天气"


def test_parse_event_extended_group_not_our_bot():
    """Group chat where another bot is @mentioned: is_mentioned=False."""
    from lark_oapi.api.im.v1.model.mention import Mention as LarkMention

    m = LarkMention()
    m.key = "_user_1"
    m.id = "cli_other_bot"
    m.id_type = "app_id"
    m.name = "OtherBot"

    event = make_event(
        text="@_user_1 hello",
        content=json.dumps({"text": "@_user_1 hello"}),
        chat_type="group",
        mentions=[m],
    )
    result = FeishuChannel.parse_event_extended(event, app_id="cli_our_bot")
    assert result is not None
    assert result.is_mentioned is False
    assert result.clean_text == "@_user_1 hello"  # no stripping


def test_parse_event_extended_returns_none_for_malformed():
    """Malformed event returns None from extended parser too."""
    assert FeishuChannel.parse_event_extended(P2ImMessageReceiveV1()) is None
    empty = P2ImMessageReceiveV1()
    empty.event = P2ImMessageReceiveV1Data()
    assert FeishuChannel.parse_event_extended(empty) is None


# --- _strip_bot_mention -----------------------------------------------------


def test_strip_bot_mention_removes_prefix():
    """Bot @mention prefix is stripped from the beginning of text."""
    mentions = [
        BaseMention(key="_user_1", name="MyBot", id="cli_test_bot", id_type="app_id"),
    ]
    result = FeishuChannel._strip_bot_mention("@_user_1 查天气", mentions, "cli_test_bot")
    assert result == "查天气"


def test_strip_bot_mention_no_match():
    """Non-matching app_id leaves text unchanged."""
    mentions = [
        BaseMention(key="_user_1", name="Other", id="cli_other", id_type="app_id"),
    ]
    result = FeishuChannel._strip_bot_mention("@_user_1 hello", mentions, "cli_our_bot")
    assert result == "@_user_1 hello"


def test_strip_bot_mention_empty_text():
    """Empty text returns empty string."""
    mentions = [
        BaseMention(key="_user_1", name="Bot", id="cli_bot", id_type="app_id"),
    ]
    assert FeishuChannel._strip_bot_mention("", mentions, "cli_bot") == ""


def test_strip_bot_mention_no_mentions():
    """Empty mentions list leaves text unchanged."""
    assert FeishuChannel._strip_bot_mention("hello", [], "cli_bot") == "hello"


def test_strip_bot_mention_key_with_at_prefix():
    """Regression: Mention.key that already carries '@' (e.g. '@_user_1')
    must not produce a double-'@' prefix."""
    mentions = [
        BaseMention(key="@_user_1", name="MyBot", id="cli_test_bot", id_type="app_id"),
    ]
    result = FeishuChannel._strip_bot_mention("@_user_1 查天气", mentions, "cli_test_bot")
    assert result == "查天气"


def test_parse_event_extended_key_with_at_prefix():
    """Regression: real lark-oapi Mention.key = '@_user_1' produces correct
    is_mentioned and clean_text."""
    from lark_oapi.api.im.v1.model.mention import Mention as LarkMention

    m = LarkMention()
    m.key = "@_user_1"
    m.id = "cli_test_bot"
    m.id_type = "app_id"
    m.name = "MyBot"

    event = make_event(
        text="@_user_1 帮我查天气",
        content=json.dumps({"text": "@_user_1 帮我查天气"}),
        chat_type="group",
        mentions=[m],
    )
    result = FeishuChannel.parse_event_extended(event, app_id="cli_test_bot")
    assert result is not None
    assert result.is_mentioned is True
    assert len(result.mentions) == 1
    assert result.mentions[0].key == "@_user_1"
    assert result.clean_text == "帮我查天气"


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


# --- _on_receive group chat @mention filtering ------------------------------


def _bot_mention(key: str = "_user_1", app_id: str = "app_test") -> Mention:
    m = Mention()
    m.key = key
    m.id = app_id
    m.id_type = "app_id"
    m.name = "TestBot"
    return m


def _user_mention(key: str = "_user_2", user_id: str = "ou_user") -> Mention:
    m = Mention()
    m.key = key
    m.id = user_id
    m.id_type = "open_id"
    m.name = "User"
    return m


def _group_event(text: str, mentions: list[Mention] | None = None) -> P2ImMessageReceiveV1:
    return make_event(
        text=text,
        content=json.dumps({"text": text}),
        chat_type="group",
        mentions=mentions,
    )


async def test_on_receive_group_with_mention_dispatches():
    """Group chat with bot @mention dispatches to handler with clean_text."""
    channel = FeishuChannel("app_test", "secret")
    received: list[tuple[str, str, str, str]] = []

    def handler(chat_id, msg_id, text, sender_id):
        received.append((chat_id, msg_id, text, sender_id))

    await channel.on_message(handler)
    channel._on_receive(_group_event("@_user_1 查天气", mentions=[_bot_mention()]))

    assert len(received) == 1
    _, _, text, _ = received[0]
    assert text == "查天气"  # clean text without @mention


async def test_on_receive_group_without_mention_drops():
    """Group chat without bot @mention is silently dropped."""
    channel = FeishuChannel("app_test", "secret")
    received: list[tuple[str, str, str, str]] = []

    def handler(chat_id, msg_id, text, sender_id):
        received.append((chat_id, msg_id, text, sender_id))

    await channel.on_message(handler)
    # User @mention, no bot @mention
    channel._on_receive(_group_event("@_user_2 hello", mentions=[_user_mention()]))

    assert len(received) == 0  # not dispatched


async def test_on_receive_group_no_mentions_drops():
    """Group chat with zero mentions at all is silently dropped."""
    channel = FeishuChannel("app_test", "secret")
    received: list[tuple[str, str, str, str]] = []

    def handler(*args):
        received.append(args)

    await channel.on_message(handler)
    channel._on_receive(_group_event("hello everyone"))

    assert len(received) == 0


async def test_on_receive_group_other_bot_mention_drops():
    """Group chat with a *different* bot @mentioned is dropped."""
    channel = FeishuChannel("app_our", "secret")
    received: list[tuple[str, str, str, str]] = []

    def handler(*args):
        received.append(args)

    await channel.on_message(handler)
    channel._on_receive(
        _group_event(
            "@_other_bot hi", mentions=[_bot_mention(key="_other_bot", app_id="app_other")]
        )
    )

    assert len(received) == 0


async def test_on_receive_p2p_unaffected_by_group_filtering():
    """Private (p2p) messages are dispatched as before, regardless of text."""
    channel = FeishuChannel("app_test", "secret")
    received: list[tuple[str, str, str, str]] = []

    def handler(chat_id, msg_id, text, sender_id):
        received.append((chat_id, msg_id, text, sender_id))

    await channel.on_message(handler)
    # p2p event with no chat_type set (defaults to None/P2P)
    channel._on_receive(make_event(text="private msg"))

    assert len(received) == 1
    _, _, text, _ = received[0]
    assert text == "private msg"


async def test_on_receive_group_without_handler_drops():
    """Group message without registered handler does not raise."""
    channel = FeishuChannel("app_test", "secret")
    channel._on_receive(_group_event("hi", mentions=[_bot_mention()]))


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


async def test_send_reply_failure_raises_channel_error(caplog):
    """Defect 2: send_reply raises on failure so the engine can retry delivery
    instead of silently dropping the reply. (Previously it only logged.)"""
    mock_client = MagicMock()
    mock_response = MagicMock()
    mock_response.success.return_value = False
    mock_response.code = 230002
    mock_response.msg = "invalid receive_id"
    mock_client.im.v1.message.create.return_value = mock_response
    channel = FeishuChannel("app", "secret", client=mock_client)

    with caplog.at_level("ERROR"), pytest.raises(ChannelError, match="send_reply failed"):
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
