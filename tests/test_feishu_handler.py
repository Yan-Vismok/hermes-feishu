"""Tests for the Feishu channel adapter and card builders.

All tests are mock-based: no real Feishu credentials or network access is
required. lark-oapi ``im.message.receive_v1`` (P2) event objects are faked with
``SimpleNamespace`` and the REST send path is exercised against a ``Mock``
client.
"""

from __future__ import annotations

import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from hermes_feishu.channel.base import NullChannel
from hermes_feishu.channel.cards import approval_card, clarify_card, text_card
from hermes_feishu.channel.feishu import FeishuChannel, SendParams


def _make_event(
    *,
    message_type: str = "text",
    content: str | None = None,
    chat_id: str = "oc_chat1",
    msg_id: str = "om_msg1",
    open_id: str = "ou_sender1",
) -> SimpleNamespace:
    """Build a fake ``im.message.receive_v1`` (P2) event for parsing."""
    if content is None and message_type == "text":
        content = json.dumps({"text": "hello world"})
    return SimpleNamespace(
        event=SimpleNamespace(
            message=SimpleNamespace(
                chat_id=chat_id,
                message_id=msg_id,
                message_type=message_type,
                content=content,
            ),
            sender=SimpleNamespace(
                sender_id=SimpleNamespace(open_id=open_id, user_id="u1", union_id="un1"),
                sender_type="user",
            ),
        )
    )


# --------------------------------------------------------------------- parse


def test_parse_event_text():
    event = _make_event()
    assert FeishuChannel.parse_event(event) == (
        "oc_chat1",
        "om_msg1",
        "hello world",
        "ou_sender1",
    )


def test_parse_event_non_text_returns_none():
    event = _make_event(message_type="image", content=json.dumps({"image_key": "k"}))
    assert FeishuChannel.parse_event(event) is None


def test_parse_event_empty_content_text_is_empty_string():
    event = _make_event(message_type="text", content="")
    assert FeishuChannel.parse_event(event) == ("oc_chat1", "om_msg1", "", "ou_sender1")


def test_parse_event_missing_event_returns_none():
    assert FeishuChannel.parse_event(SimpleNamespace()) is None


def test_parse_event_missing_message_returns_none():
    event = SimpleNamespace(
        event=SimpleNamespace(
            message=None,
            sender=SimpleNamespace(sender_id=SimpleNamespace(open_id="x")),
        )
    )
    assert FeishuChannel.parse_event(event) is None


# -------------------------------------------------------------- inbound dispatch


@pytest.mark.asyncio
async def test_on_message_registers_handler():
    ch = FeishuChannel("id", "secret")

    async def handler(chat_id, msg_id, text, sender_id):
        pass

    await ch.on_message(handler)
    assert ch._handler is handler


@pytest.mark.asyncio
async def test_on_lark_receive_dispatches_to_handler():
    ch = FeishuChannel("id", "secret")
    received: list[tuple[str, str, str, str]] = []

    async def handler(chat_id, msg_id, text, sender_id):
        received.append((chat_id, msg_id, text, sender_id))

    await ch.on_message(handler)
    ch._loop = asyncio.get_running_loop()
    # Simulate the SDK invoking the sync callback on its ws thread.
    ch._on_lark_receive(_make_event())
    # Let the coroutine scheduled via run_coroutine_threadsafe run on this loop.
    await asyncio.sleep(0.05)
    assert received == [("oc_chat1", "om_msg1", "hello world", "ou_sender1")]


@pytest.mark.asyncio
async def test_on_lark_receive_non_text_is_dropped():
    ch = FeishuChannel("id", "secret")
    called: list[tuple] = []

    async def handler(*args):
        called.append(args)

    await ch.on_message(handler)
    ch._loop = asyncio.get_running_loop()
    ch._on_lark_receive(_make_event(message_type="image", content="{}"))
    await asyncio.sleep(0.02)
    assert called == []


@pytest.mark.asyncio
async def test_on_lark_receive_without_handler_is_noop():
    ch = FeishuChannel("id", "secret")
    ch._loop = asyncio.get_running_loop()
    # Must not raise even though no handler is registered.
    ch._on_lark_receive(_make_event())


# -------------------------------------------------------------- send params


def test_build_send_params_text():
    p = FeishuChannel.build_send_params("oc_c", "hi there", None)
    assert p == SendParams("chat_id", "oc_c", "text", json.dumps({"text": "hi there"}))


def test_build_send_params_card():
    card = text_card("T", "body")
    p = FeishuChannel.build_send_params("oc_c", "ignored", card)
    assert p.receive_id_type == "chat_id"
    assert p.receive_id == "oc_c"
    assert p.msg_type == "interactive"
    assert json.loads(p.content) == card


# -------------------------------------------------------------- send_reply


def _channel_with_mock_client() -> tuple[FeishuChannel, MagicMock]:
    ch = FeishuChannel("id", "secret")
    client = MagicMock()
    client.im.v1.message.create.return_value.success.return_value = True
    ch._client = client
    return ch, client


@pytest.mark.asyncio
async def test_send_reply_text_calls_api_with_text_payload():
    ch, client = _channel_with_mock_client()
    await ch.send_reply("oc_chat1", "hi")
    client.im.v1.message.create.assert_called_once()
    req = client.im.v1.message.create.call_args[0][0]
    assert req.receive_id_type == "chat_id"
    assert req.request_body.receive_id == "oc_chat1"
    assert req.request_body.msg_type == "text"
    assert json.loads(req.request_body.content) == {"text": "hi"}


@pytest.mark.asyncio
async def test_send_reply_card_calls_api_with_interactive_payload():
    ch, client = _channel_with_mock_client()
    card = approval_card("Approve?", "please review", ref="r1")
    await ch.send_reply("oc_chat1", "ignored", card=card)
    client.im.v1.message.create.assert_called_once()
    req = client.im.v1.message.create.call_args[0][0]
    assert req.request_body.msg_type == "interactive"
    assert req.request_body.receive_id == "oc_chat1"
    assert json.loads(req.request_body.content) == card


@pytest.mark.asyncio
async def test_send_reply_raises_on_api_failure():
    ch, client = _channel_with_mock_client()
    resp = client.im.v1.message.create.return_value
    resp.success.return_value = False
    resp.code = 9499
    resp.msg = "bad"
    with pytest.raises(RuntimeError, match="9499"):
        await ch.send_reply("oc_chat1", "hi")


@pytest.mark.asyncio
async def test_send_reply_reuses_single_client():
    ch, client = _channel_with_mock_client()
    await ch.send_reply("oc_c", "a")
    await ch.send_reply("oc_c", "b")
    assert client.im.v1.message.create.call_count == 2


# -------------------------------------------------------------- start / creds


@pytest.mark.asyncio
async def test_start_rejects_empty_credentials():
    ch = FeishuChannel("", "")
    with pytest.raises(RuntimeError, match="FEISHU_APP_ID"):
        await ch.start()


@pytest.mark.asyncio
async def test_start_builds_ws_client_and_thread(monkeypatch):
    ch = FeishuChannel("id", "secret")
    created: dict = {}

    class FakeWS:
        """Stand-in for lark.ws.Client that blocks start() until _disconnect."""

        def __init__(self, app_id, app_secret, **kwargs):
            created["app_id"] = app_id
            created["event_handler"] = kwargs.get("event_handler")
            self._stop = threading.Event()

        def start(self):
            created["started"] = True
            self._stop.wait(timeout=5.0)

        def _disconnect(self):
            self._stop.set()

    monkeypatch.setattr("lark_oapi.ws.Client", FakeWS)
    await ch.start()
    assert created["app_id"] == "id"
    assert created["event_handler"] is ch._dispatcher
    assert ch._ws_thread is not None and ch._ws_thread.is_alive()
    await asyncio.sleep(0.05)  # let the ws thread enter start()
    assert created.get("started") is True
    await ch.stop()
    assert not ch._ws_thread.is_alive()


# -------------------------------------------------------------- cards


def test_text_card_shape():
    card = text_card("Title", "**body**")
    assert card["header"]["title"]["content"] == "Title"
    assert card["elements"][0]["text"]["content"] == "**body**"


def test_approval_card_has_approve_reject_buttons():
    card = approval_card("Review", "pls", ref="r1")
    actions = card["elements"][-1]["actions"]
    labels = [a["text"]["content"] for a in actions]
    assert labels == ["Approve", "Reject"]
    assert actions[0]["value"] == {"action": "approve", "ref": "r1"}
    assert actions[1]["value"] == {"action": "reject", "ref": "r1"}
    assert actions[0]["type"] == "primary"
    assert actions[1]["type"] == "danger"


def test_clarify_card_one_button_per_option():
    card = clarify_card("Which?", "pick", ["A", "B", "C"], ref="r2")
    actions = card["elements"][-1]["actions"]
    assert [a["text"]["content"] for a in actions] == ["A", "B", "C"]
    assert actions[0]["value"] == {"action": "clarify", "ref": "r2", "choice": "A"}


def test_cards_are_json_serializable():
    # send_reply json.dumps()s the card; every skeleton must serialize.
    for card in (
        text_card("T", "b"),
        approval_card("T", "b"),
        clarify_card("T", "b", ["x"]),
    ):
        json.dumps(card)


# -------------------------------------------------------------- NullChannel


@pytest.mark.asyncio
async def test_null_channel_implements_interface():
    ch = NullChannel()
    await ch.on_message(lambda *_: None)  # type: ignore[arg-type]
    # send_reply must accept the card kwarg without raising.
    await ch.send_reply("oc_c", "hi", card=text_card("T", "b"))
    await ch.start()
    await ch.stop()
