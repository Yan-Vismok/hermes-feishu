"""Unit tests for persistent bridge state (KAP-19 / M1-D supplement).

``BridgeState`` owns the two pieces of runtime state that make the bridge
idempotent: the Feishu-message -> Multica-issue map (so a duplicate inbound
message does not create a second issue) and the per-issue reply cursor (so
polling does not re-deliver the same reply). These behaviors were previously
exercised only indirectly through the engine; here they are pinned directly,
including persistence across instances and corrupt-file resilience.
"""

from __future__ import annotations

from hermes_feishu.state import BridgeState, ensure_state_dir, load_json, save_json


def test_has_msg_false_until_set(tmp_path):
    state = BridgeState(tmp_path)
    assert state.has_msg("om_1") is False
    state.set_msg("om_1", "iss-1")
    assert state.has_msg("om_1") is True
    assert state.get_issue_id("om_1") == "iss-1"


def test_set_msg_overwrites_previous_issue(tmp_path):
    state = BridgeState(tmp_path)
    state.set_msg("om_1", "iss-1")
    state.set_msg("om_1", "iss-2")
    assert state.get_issue_id("om_1") == "iss-2"


def test_cursor_get_set_roundtrip(tmp_path):
    state = BridgeState(tmp_path)
    assert state.get_cursor("iss-1") is None
    state.set_cursor("iss-1", "2026-07-24T10:00:00Z")
    assert state.get_cursor("iss-1") == "2026-07-24T10:00:00Z"


def test_state_persists_across_instances(tmp_path):
    s1 = BridgeState(tmp_path)
    s1.set_msg("om_1", "iss-1")
    s1.set_cursor("iss-1", "2026-07-24T10:00:00Z")

    # A new instance pointing at the same dir must reload the saved state.
    s2 = BridgeState(tmp_path)
    assert s2.has_msg("om_1") is True
    assert s2.get_issue_id("om_1") == "iss-1"
    assert s2.get_cursor("iss-1") == "2026-07-24T10:00:00Z"


def test_state_empty_when_no_file(tmp_path):
    state = BridgeState(tmp_path)
    assert state.has_msg("anything") is False
    assert state.get_cursor("anything") is None
    assert state.get_issue_id("anything") is None


def test_state_tolerates_corrupt_json(tmp_path):
    # A garbage state file must not crash the bridge on startup.
    (tmp_path / BridgeState.FILENAME).write_text("{not valid json", encoding="utf-8")
    state = BridgeState(tmp_path)
    assert state.has_msg("anything") is False  # treated as empty


def test_state_tolerates_non_dict_json(tmp_path):
    (tmp_path / BridgeState.FILENAME).write_text("[]", encoding="utf-8")
    state = BridgeState(tmp_path)
    assert state.has_msg("anything") is False


def test_state_isolates_messages_and_cursors(tmp_path):
    state = BridgeState(tmp_path)
    state.set_msg("om_1", "iss-1")
    state.set_msg("om_2", "iss-2")
    state.set_cursor("iss-1", "2026-07-24T10:00:00Z")
    state.set_cursor("iss-2", "2026-07-24T11:00:00Z")
    assert state.get_issue_id("om_1") == "iss-1"
    assert state.get_issue_id("om_2") == "iss-2"
    assert state.get_cursor("iss-1") != state.get_cursor("iss-2")


def test_json_helpers_roundtrip(tmp_path):
    d = ensure_state_dir(tmp_path / "sub")
    f = d / "x.json"
    save_json(f, {"a": 1, "中文": "ok"})
    assert load_json(f) == {"a": 1, "中文": "ok"}


def test_load_json_default_on_missing(tmp_path):
    assert load_json(tmp_path / "missing.json", default={"d": 1}) == {"d": 1}


def test_load_json_default_on_corrupt(tmp_path):
    f = tmp_path / "bad.json"
    f.write_text("garbage", encoding="utf-8")
    assert load_json(f, default=None) is None
