"""Tests for the Multica CLI wrapper and backend adapter (M1-C + M1-E).

The CLI wrapper is tested by monkeypatching ``subprocess.run``; the backend is
tested with a fake :class:`MulticaCli`. No real ``multica`` binary or network.
"""

from __future__ import annotations

import json
import locale
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from hermes_feishu.backend.multica import MulticaBackend
from hermes_feishu.cli import CreatedIssue, MulticaCli, MulticaCliError


def _completed(stdout: str = "", stderr: str = "", rc: int = 0) -> types.SimpleNamespace:
    return types.SimpleNamespace(returncode=rc, stdout=stdout, stderr=stderr)


# --- MulticaCli (subprocess wrapper) ---------------------------------------


def test_create_issue_builds_command_and_parses_id(monkeypatch):
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return _completed(
            stdout=json.dumps(
                {"id": "iss-9", "identifier": "KAP-9", "created_at": "2026-07-25T01:00:00Z"}
            )
        )

    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", fake_run)

    cli = MulticaCli("multica")
    created = cli.create_issue(
        assignee_id="agent-1", title="hello", description_file="state/d.txt", status="todo"
    )
    assert isinstance(created, CreatedIssue)
    assert created.id == "iss-9"
    assert created.created_at == "2026-07-25T01:00:00Z"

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


def test_run_decodes_utf8_under_non_utf8_locale(monkeypatch):
    """Defect 4: subprocess stdout must be decoded as UTF-8 even when the host
    locale is a non-UTF-8 codepage (e.g. Windows cp1252), so an agent reply
    containing Chinese does not mojibake before reaching ``json.loads``.

    The old code used ``text=True``, which decodes with
    ``locale.getpreferredencoding()`` -> cp1252 here -> mojibake (or a
    ``UnicodeDecodeError`` on bytes undefined in cp1252; either way the reply is
    lost). The fake ``subprocess.run`` reproduces that decode choice from the
    kwargs the caller passes.
    """
    monkeypatch.setattr(locale, "getpreferredencoding", lambda do=False: "cp1252")

    chinese = "订单已查到：#12345 已发货"
    raw_utf8 = json.dumps(
        [
            {
                "id": "c1",
                "author_type": "agent",
                "content": chinese,
                "created_at": "2030-01-01T00:00:00Z",
            }
        ],
        ensure_ascii=False,
    ).encode("utf-8")

    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["kwargs"] = kwargs
        enc = kwargs.get("encoding")
        if enc is not None:
            out = raw_utf8.decode(enc, errors=kwargs.get("errors") or "strict")
        elif kwargs.get("text"):
            # Old behavior: decode with the locale codepage -> mojibake.
            out = raw_utf8.decode(locale.getpreferredencoding(False), errors="replace")
        else:
            out = raw_utf8  # bytes (not used by the code path under test)
        return _completed(stdout=out)

    monkeypatch.setattr("hermes_feishu.cli.subprocess.run", fake_run)

    comments = MulticaCli().list_comments("iss-1")
    assert captured["kwargs"].get("encoding") == "utf-8"
    assert comments[0]["content"] == chinese  # no mojibake


# --- MulticaBackend --------------------------------------------------------


async def test_trigger_agent_writes_description_and_returns_id(tmp_path):
    captured: dict = {}
    cli = MagicMock()

    def fake_create(**kwargs):
        captured["kwargs"] = kwargs
        captured["content"] = Path(kwargs["description_file"]).read_text(encoding="utf-8")
        return CreatedIssue(id="issue-xyz", created_at="2026-07-25T01:00:00Z")

    cli.create_issue.side_effect = fake_create

    backend = MulticaBackend(cli, tmp_path)
    result = await backend.trigger_agent("agent-1", "hello world")

    assert result.issue_id == "issue-xyz"
    assert result.created_at == "2026-07-25T01:00:00Z"
    assert captured["content"] == "hello world"
    assert captured["kwargs"]["assignee_id"] == "agent-1"
    assert captured["kwargs"]["status"] == "todo"
    assert captured["kwargs"]["title"] == "hello world"
    # temp description file cleaned up after the call
    assert not list(tmp_path.glob("trigger_*.txt"))


async def test_trigger_agent_title_truncated_from_first_line(tmp_path):
    cli = MagicMock()
    cli.create_issue.return_value = CreatedIssue(id="i")
    backend = MulticaBackend(cli, tmp_path, title_max=5)
    await backend.trigger_agent("agent-1", "1234567890\nsecond line")
    assert cli.create_issue.call_args.kwargs["title"] == "12345"


async def test_await_reply_returns_latest_agent_reply_after_since():
    cli = MagicMock()
    cli.list_comments.return_value = [
        {"author_type": "user", "content": "question", "created_at": "2026-07-24T10:00:00Z"},
        {"author_type": "agent", "content": "old reply", "created_at": "2026-07-24T10:01:00Z"},
        {"author_type": "agent", "content": "new reply", "created_at": "2026-07-24T10:05:00Z"},
    ]
    backend = MulticaBackend(cli, ".")
    reply = await backend.await_reply("iss", since="2026-07-24T10:02:00Z")
    assert reply.content == "new reply"
    assert reply.created_at == "2026-07-24T10:05:00Z"


async def test_await_reply_skips_replies_at_or_before_cursor():
    cli = MagicMock()
    cli.list_comments.return_value = [
        {"author_type": "agent", "content": "same", "created_at": "2026-07-24T10:02:00Z"},
    ]
    backend = MulticaBackend(cli, ".")
    # cursor equals the reply timestamp -> strictly-after filter excludes it
    reply = await backend.await_reply("iss", since="2026-07-24T10:02:00Z")
    assert reply is None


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
