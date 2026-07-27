"""M3-B confirmation-card and callback bridge tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from hermes_feishu.backend.base import Backend, Reply, TriggerResult
from hermes_feishu.channel.base import CardAction, NullChannel
from hermes_feishu.channel.cards import confirmation_card
from hermes_feishu.channel.feishu import FeishuChannel
from hermes_feishu.config import Settings
from hermes_feishu.engine import Engine
from hermes_feishu.state import BridgeState


def test_confirmation_card_contains_actions_and_correlation_fields():
    card = confirmation_card(
        "Deploy?",
        issue_id="issue-1",
        chat_id="chat-1",
        msg_id="msg-1",
        correlation_id="corr-1",
        message="Proceed with deployment?",
        summary="Production",
    )
    action_row = next(element for element in card["elements"] if element["tag"] == "action")
    values = [button["value"] for button in action_row["actions"]]
    assert [value["action"] for value in values] == ["confirm", "reject"]
    assert all(value["issue_id"] == "issue-1" for value in values)
    assert all(value["chat_id"] == "chat-1" for value in values)
    assert all(value["msg_id"] == "msg-1" for value in values)
    assert all(value["correlation_id"] == "corr-1" for value in values)


def test_parse_card_action_extracts_callback_contract():
    event = SimpleNamespace(
        header=SimpleNamespace(event_id="event-1"),
        event=SimpleNamespace(
            action=SimpleNamespace(
                value={
                    "action": "confirm",
                    "issue_id": "issue-1",
                    "chat_id": "chat-1",
                    "msg_id": "msg-1",
                    "correlation_id": "corr-1",
                }
            ),
            operator=SimpleNamespace(open_id="user-1", user_id=None),
            context=SimpleNamespace(open_chat_id="fallback-chat", open_message_id="fallback-msg"),
        ),
    )
    parsed = FeishuChannel.parse_card_action(event)
    assert parsed == CardAction(
        action="confirm",
        issue_id="issue-1",
        chat_id="chat-1",
        msg_id="msg-1",
        correlation_id="corr-1",
        event_id="event-1",
        operator_id="user-1",
    )


def test_parse_card_action_rejects_untrusted_action():
    event = SimpleNamespace(
        event=SimpleNamespace(
            action=SimpleNamespace(value={"action": "delete", "issue_id": "issue-1"})
        )
    )
    assert FeishuChannel.parse_card_action(event) is None


class CallbackBackend(Backend):
    name = "callback"

    def __init__(self) -> None:
        self.comments: list[tuple[str, str]] = []

    async def trigger_agent(self, agent_id: str, text: str) -> TriggerResult:
        return TriggerResult("")

    async def await_reply(self, issue_id: str, since: str | None = None) -> Reply | None:
        return None

    async def append_comment(self, issue_id: str, content: str) -> None:
        self.comments.append((issue_id, content))


async def test_engine_appends_confirm_once_and_persists_dedup(tmp_path):
    backend = CallbackBackend()
    state = BridgeState(tmp_path)
    engine = Engine(Settings(), NullChannel(), backend, state=state)
    event = CardAction(
        action="confirm",
        issue_id="issue-1",
        correlation_id="corr-1",
        event_id="event-1",
    )

    await engine._on_card_action(event)
    await engine._on_card_action(event)
    assert backend.comments == [
        ("issue-1", "Feishu user confirmed this request. Correlation: `corr-1`.")
    ]

    reloaded_engine = Engine(Settings(), NullChannel(), backend, state=BridgeState(tmp_path))
    await reloaded_engine._on_card_action(event)
    assert len(backend.comments) == 1


async def test_engine_appends_reject(tmp_path):
    backend = CallbackBackend()
    engine = Engine(Settings(), NullChannel(), backend, state=BridgeState(tmp_path))
    await engine._on_card_action(
        CardAction(action="reject", issue_id="issue-2", event_id="event-2")
    )
    assert backend.comments == [("issue-2", "Feishu user rejected this request.")]


async def test_multica_backend_comment_uses_utf8_temp_file(tmp_path):
    from hermes_feishu.backend.multica import MulticaBackend

    cli = MagicMock()
    captured: dict[str, str] = {}

    def add_comment(issue_id, *, content_file):
        captured["issue_id"] = issue_id
        captured["content"] = Path(content_file).read_text(encoding="utf-8")

    cli.add_comment.side_effect = add_comment
    backend = MulticaBackend(cli, tmp_path)
    await backend.append_comment("issue-3", "User confirmed: yes")

    assert captured == {"issue_id": "issue-3", "content": "User confirmed: yes"}
    assert not list(tmp_path.glob("comment_*.md"))
