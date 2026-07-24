"""Tests for the Multica CLI wrapper and backend adapter (M1-C).

All tests mock the multica subprocess (via an injectable runner) - no real
``multica`` invocation, no network, no issue creation.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import pytest

from hermes_feishu.backend.multica import MulticaBackend
from hermes_feishu.multica_cli import (
    Comment,
    MulticaCLI,
    MulticaCLIError,
    extract_issue_id,
)

# --- helpers ---------------------------------------------------------------


class FakeRunner:
    """Records argvs and returns queued stdout responses (or raises)."""

    def __init__(self, responses: list[str | BaseException]) -> None:
        self._responses = list(responses)
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> str:
        self.calls.append(list(argv))
        if not self._responses:
            raise MulticaCLIError("no queued response")
        resp = self._responses.pop(0)
        if isinstance(resp, BaseException):
            raise resp
        return resp


def comment(
    *,
    cid: str = "c1",
    issue_id: str = "iss-1",
    author_id: str = "agent-uuid",
    author_type: str = "agent",
    content: str = "reply",
    created_at: str = "2026-07-24T08:05:00Z",
    parent_id: str | None = None,
) -> dict:
    return {
        "id": cid,
        "issue_id": issue_id,
        "author_id": author_id,
        "author_type": author_type,
        "content": content,
        "created_at": created_at,
        "parent_id": parent_id,
        "attachments": [],
        "reactions": [],
        "type": "comment",
    }


# --- MulticaCLI ------------------------------------------------------------


def test_create_issue_builds_correct_argv():
    runner = FakeRunner([json.dumps({"id": "iss-1", "created_at": "2026-07-24T08:00:00Z"})])
    cli = MulticaCLI("multica", runner=runner)
    data = cli.create_issue(
        assignee_id="agent-uuid", title="hi there", description_file="msg.md"
    )
    assert data["id"] == "iss-1"

    argv = runner.calls[0]
    assert argv[0] == "multica"
    assert argv[1:3] == ["issue", "create"]
    assert "--assignee-id" in argv and "agent-uuid" in argv
    assert "--status" in argv and "todo" in argv
    assert "--title" in argv and "hi there" in argv
    assert "--description-file" in argv and "msg.md" in argv
    assert "--output" in argv and "json" in argv


def test_list_comments_forces_json_and_since():
    payload = json.dumps([comment(cid="c1", content="hello")])
    runner = FakeRunner([payload])
    cli = MulticaCLI(runner=runner)
    out = cli.list_comments(issue_id="iss-1", since="2026-07-24T08:00:00Z")
    assert isinstance(out, list) and len(out) == 1
    assert isinstance(out[0], Comment)
    assert out[0].id == "c1"
    assert out[0].content == "hello"

    argv = runner.calls[0]
    assert argv[1:4] == ["issue", "comment", "list"]
    assert "iss-1" in argv
    assert "--output" in argv and "json" in argv
    assert "--since" in argv and "2026-07-24T08:00:00Z" in argv


def test_list_comments_empty_returns_empty_list():
    runner = FakeRunner(["[]"])
    cli = MulticaCLI(runner=runner)
    assert cli.list_comments(issue_id="iss-1") == []


def test_list_comments_omits_since_when_none():
    runner = FakeRunner(["[]"])
    cli = MulticaCLI(runner=runner)
    cli.list_comments(issue_id="iss-1")
    assert "--since" not in runner.calls[0]


def test_non_json_output_raises():
    runner = FakeRunner(["not json at all"])
    cli = MulticaCLI(runner=runner)
    with pytest.raises(MulticaCLIError):
        cli.list_comments(issue_id="iss-1")


def test_default_runner_raises_on_missing_bin():
    cli = MulticaCLI("definitely-not-a-real-bin-xyz-12345")
    assert cli.is_available() is False
    with pytest.raises(MulticaCLIError):
        cli.list_comments(issue_id="iss-1")


def test_extract_issue_id_flat_and_wrapped():
    assert extract_issue_id({"id": "iss-1"}) == "iss-1"
    assert extract_issue_id({"issue": {"id": "iss-2"}}) == "iss-2"
    assert extract_issue_id({"data": {"id": "iss-3"}}) == "iss-3"
    with pytest.raises(MulticaCLIError):
        extract_issue_id({"no": "id"})


# --- MulticaBackend --------------------------------------------------------


async def test_trigger_agent_creates_issue_and_seeds_cursor(tmp_path):
    runner = FakeRunner([json.dumps({"id": "iss-1", "created_at": "2026-07-24T08:00:00Z"})])
    backend = MulticaBackend(cli=MulticaCLI(runner=runner), tmp_dir=tmp_path)

    issue_id = await backend.trigger_agent("agent-uuid", "请帮我做X\n第二行")

    assert issue_id == "iss-1"
    assert backend._issue_agents["iss-1"] == "agent-uuid"
    assert backend._cursors["iss-1"] == "2026-07-24T08:00:00Z"
    # description file is cleaned up after the call
    assert list(tmp_path.iterdir()) == []
    # title is a single-line summary of the message
    argv = runner.calls[0]
    title = argv[argv.index("--title") + 1]
    assert "请帮我做X" in title
    assert "\n" not in title


async def test_await_reply_returns_assigned_agent_reply_and_advances_cursor(tmp_path):
    create = json.dumps({"id": "iss-1", "created_at": "2026-07-24T08:00:00Z"})
    replies = json.dumps([comment(cid="c1", content="done", created_at="2026-07-24T08:05:00Z")])
    empty = "[]"
    runner = FakeRunner([create, replies, empty])
    backend = MulticaBackend(cli=MulticaCLI(runner=runner), tmp_dir=tmp_path)

    await backend.trigger_agent("agent-uuid", "hi")
    assert await backend.await_reply("iss-1") == "done"
    assert backend._cursors["iss-1"] == "2026-07-24T08:05:00Z"
    assert backend.get_cursor("iss-1") == "2026-07-24T08:05:00Z"

    # second poll: no new comments -> None, cursor unchanged
    assert await backend.await_reply("iss-1") is None
    assert backend._cursors["iss-1"] == "2026-07-24T08:05:00Z"


async def test_await_reply_filters_non_agent_and_other_agents(tmp_path):
    create = json.dumps({"id": "iss-1", "created_at": "2026-07-24T08:00:00Z"})
    comments = json.dumps(
        [
            comment(cid="c1", author_id="member-1", author_type="member", content="user msg"),
            comment(cid="c2", author_id="other-agent", author_type="agent", content="other"),
            comment(cid="c3", author_id="agent-uuid", author_type="agent", content="real reply"),
        ]
    )
    runner = FakeRunner([create, comments])
    backend = MulticaBackend(cli=MulticaCLI(runner=runner), tmp_dir=tmp_path)

    await backend.trigger_agent("agent-uuid", "hi")
    assert await backend.await_reply("iss-1") == "real reply"


async def test_await_reply_dedups_same_comment_across_polls(tmp_path):
    create = json.dumps({"id": "iss-1", "created_at": "2026-07-24T08:00:00Z"})
    same = json.dumps([comment(cid="c1", content="reply1", created_at="2026-07-24T08:05:00Z")])
    # The fake runner returns the same comment on every poll (simulating a
    # --since boundary that re-surfaces it); the seen-id set must suppress it.
    runner = FakeRunner([create, same, same])
    backend = MulticaBackend(cli=MulticaCLI(runner=runner), tmp_dir=tmp_path)

    await backend.trigger_agent("agent-uuid", "hi")
    assert await backend.await_reply("iss-1") == "reply1"
    assert await backend.await_reply("iss-1") is None


async def test_await_reply_returns_latest_when_multiple_new(tmp_path):
    create = json.dumps({"id": "iss-1", "created_at": "2026-07-24T08:00:00Z"})
    comments = json.dumps(
        [
            comment(cid="c1", content="first", created_at="2026-07-24T08:05:00Z"),
            comment(cid="c2", content="final", created_at="2026-07-24T08:06:00Z"),
        ]
    )
    runner = FakeRunner([create, comments])
    backend = MulticaBackend(cli=MulticaCLI(runner=runner), tmp_dir=tmp_path)

    await backend.trigger_agent("agent-uuid", "hi")
    assert await backend.await_reply("iss-1") == "final"
    assert backend._cursors["iss-1"] == "2026-07-24T08:06:00Z"
