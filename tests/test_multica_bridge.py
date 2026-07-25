"""Tests for the Multica CLI wrapper and backend adapter (M1-C).

The CLI wrapper is tested by monkeypatching ``subprocess.run``; the backend is
tested with a fake :class:`MulticaCli`. No real ``multica`` binary or network.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from hermes_feishu.backend.multica import MulticaBackend
from hermes_feishu.cli import MulticaCli, MulticaCliError


def _completed(stdout: str = "", stderr: str = "", rc: int = 0) -> types.SimpleNamespace:
    return types.SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


# --- MulticaCli (subprocess wrapper) ---------------------------------------


def test_create_issue_builds_command_and_parses_id(monkeypatch):
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return _completed(stdout=json.dumps({"id": "iss-9", "identifier": "KAP-9"}))

    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", fake_run)

    cli = MulticaCli("multica")
    issue_id = cli.create_issue(
        assignee_id="agent-1", title="hello", description_file="state/d.txt", status="todo"
    )
    assert issue_id == "iss-9"

    cmd = captured["cmd"]
    assert cmd[0] == "multica"
    assert cmd[1:3] == ["issue", "create"]
    assert "--assignee-id" in cmd and "agent-1" in cmd
    assert "--title" in cmd and "hello" in cmd
    assert "--description-file" in cmd and "state/d.txt" in cmd
    assert "--status" in cmd and "todo" in cmd
    assert "--output" in cmd and "json" in cmd


def test_create_issue_raises_when_no_id_returned(monkeypatch):
    monkeypatch.setattr(
        "hermes_feishu.cli.subprocess.run",
        lambda *a, **k: _completed(stdout=json.dumps({"identifier": "KAP-9"})),
    )
    cli = MulticaCli()
    with pytest.raises(MulticaCliError, match="no id"):
        cli.create_issue(assignee_id="a", title="t", description_file="d.txt")


def test_list_comments_returns_list(monkeypatch):
    monkeypatch.setattr(
        "hermes_feishu.cli.subprocess.run",
        lambda *a, **k: _completed(stdout=json.dumps([{"id": "c1"}, {"id": "c2"}])),
    )
    cli = MulticaCli()
    comments = cli.list_comments("iss-1", since="2026-07-24T00:00:00Z")
    assert [c["id"] for c in comments] == ["c1", "c2"]


def test_list_comments_passes_since_flag(monkeypatch):
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        return _completed(stdout="[]")

    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", fake_run)
    MulticaCli().list_comments("iss-1", since="2026-07-24T00:00:00Z")
    assert "--since" in captured["cmd"]
    assert "2026-07-24T00:00:00Z" in captured["cmd"]


def test_cli_raises_on_nonzero_exit(monkeypatch):
    monkeypatch.setattr(
        "hermes_feishu.cli.subprocess.run",
        lambda *a, **k: _completed(stdout="", stderr="boom", rc=1),
    )
    with pytest.raises(MulticaCliError, match="failed"):
        MulticaCli().list_comments("iss-1")


def test_cli_raises_when_binary_missing(monkeypatch):
    def boom(*a, **k):
        raise FileNotFoundError("no such binary")

    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", boom)
    with pytest.raises(MulticaCliError, match="not found"):
        MulticaCli("no-such-bin").list_comments("iss-1")


def test_cli_raises_on_non_json_output(monkeypatch):
    monkeypatch.setattr(
        "hermes_feishu.cli.subprocess.run",
        lambda *a, **k: _completed(stdout="not json"),
    )
    with pytest.raises(MulticaCliError, match="non-JSON"):
        MulticaCli().list_comments("iss-1")


# --- MulticaBackend --------------------------------------------------------


async def test_trigger_agent_writes_description_and_returns_id(tmp_path):
    captured: dict = {}
    cli = MagicMock()

    def fake_create(**kwargs):
        captured["kwargs"] = kwargs
        captured["content"] = Path(kwargs["description_file"]).read_text(encoding="utf-8")
        return "issue-xyz"

    cli.create_issue.side_effect = fake_create

    backend = MulticaBackend(cli, tmp_path)
    issue_id = await backend.trigger_agent("agent-1", "hello world")

    assert issue_id == "issue-xyz"
    assert captured["content"] == "hello world"
    assert captured["kwargs"]["assignee_id"] == "agent-1"
    assert captured["kwargs"]["status"] == "todo"
    assert captured["kwargs"]["title"] == "hello world"
    # temp description file cleaned up after the call
    assert not list(tmp_path.glob("trigger_*.txt"))


async def test_trigger_agent_title_truncated_from_first_line(tmp_path):
    cli = MagicMock()
    cli.create_issue.return_value = "i"
    backend = MulticaBackend(cli, tmp_path, title_max=5)
    await backend.trigger_agent("agent-1", "1234567890\nsecond line")
    assert cli.create_issue.call_args.kwargs["title"] == "12345"


async def test_await_reply_returns_latest_agent_reply():
    cli = MagicMock()
    cli.list_comments.return_value = [
        {"author_type": "user", "content": "question", "created_at": "2026-07-24T10:00:00Z"},
        {
            "author_type": "agent",
            "content": "old reply",
            "id": "c-old",
            "created_at": "2026-07-24T10:01:00Z",
        },
        {
            "author_type": "agent",
            "content": "new reply",
            "id": "c-new",
            "created_at": "2026-07-24T10:05:00Z",
        },
    ]
    backend = MulticaBackend(cli, ".")
    reply = await backend.await_reply("iss", since="2026-07-24T10:02:00Z")
    assert reply is not None
    assert reply.content == "new reply"
    assert reply.comment_id == "c-new"
    # ``since`` is a query-window hint only; it must NOT filter client-side,
    # so a reply whose timestamp predates ``since`` is still returned when it
    # is the only/latest agent reply (no same-second / skew drop).
    cli.list_comments.return_value = [
        {
            "author_type": "agent",
            "content": "same-second reply",
            "id": "c-same",
            "created_at": "2026-07-24T10:02:00Z",
        },
    ]
    reply = await backend.await_reply("iss", since="2026-07-24T10:02:00Z")
    assert reply is not None
    assert reply.content == "same-second reply"


async def test_await_reply_skips_already_delivered_comment_id():
    cli = MagicMock()
    cli.list_comments.return_value = [
        {
            "author_type": "agent",
            "content": "already sent",
            "id": "c-delivered",
            "created_at": "2026-07-24T10:02:00Z",
        },
    ]
    backend = MulticaBackend(cli, ".")
    # The delivered comment id is excluded by exact id, not by timestamp - the
    # old strict ``cts <= since`` filter lived here and masked defect 1.
    assert await backend.await_reply("iss", skip_comment_id="c-delivered") is None


async def test_await_reply_none_when_no_agent_comments():
    cli = MagicMock()
    cli.list_comments.return_value = [
        {"author_type": "user", "content": "q", "created_at": "2026-07-24T10:00:00Z"},
    ]
    backend = MulticaBackend(cli, ".")
    assert await backend.await_reply("iss", since="2026-07-24T09:00:00Z") is None


async def test_await_reply_none_when_no_comments():
    cli = MagicMock()
    cli.list_comments.return_value = []
    backend = MulticaBackend(cli, ".")
    assert await backend.await_reply("iss") is None
