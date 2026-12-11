import os

import pytest

from duet import state as st


def make_state():
    item = st.Item(id="claude-1", author="claude", source_model="m", text="Use café ✓", citations=["a.py:1"],
                   citation_check="valid", verification="unverified")
    return st.SessionState(id="s1", topic="t", repo=None, items=[item])


def test_state_round_trips_through_disk(tmp_path):
    original = make_state()
    st.save_state(tmp_path, original)
    assert st.load_state(tmp_path) == original
    assert "café ✓" in (tmp_path / "state.json").read_text(encoding="utf-8")


def test_item_exposes_exactly_the_specified_enumerations():
    with pytest.raises(ValueError):
        st.Item(id="x", author="claude", text="t", agreement="maybe")
    with pytest.raises(ValueError):
        st.Item(id="x", author="claude", text="t", verification="cited")


def test_a_new_item_is_neither_agreed_nor_verified():
    item = st.Item(id="x", author="claude", text="t")
    assert (item.agreement, item.reviewed, item.verification, item.citation_check) == \
        ("disputed", False, "n/a", "none")


def test_atomic_write_keeps_the_old_file_and_no_temp_files_when_replace_fails(tmp_path, monkeypatch):
    target = tmp_path / "state.json"
    st.atomic_write(target, "old")
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        st.atomic_write(target, "new")
    assert target.read_text() == "old" and [p.name for p in tmp_path.iterdir()] == ["state.json"]


def test_atomic_write_retries_while_a_windows_reader_holds_the_file(tmp_path, monkeypatch):
    target, real, attempts = tmp_path / "state.json", os.replace, []

    def busy_twice(src, dst):
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("in use")
        real(src, dst)

    monkeypatch.setattr(os, "replace", busy_twice)
    st.atomic_write(target, "new")
    assert target.read_text() == "new" and len(attempts) == 3


def test_transcript_appends(tmp_path):
    st.append_transcript(tmp_path, "first")
    st.append_transcript(tmp_path, "second")
    text = (tmp_path / "transcript.md").read_text(encoding="utf-8")
    assert text.index("first") < text.index("second")


def test_a_session_saved_by_an_earlier_version_still_loads(tmp_path):
    import json
    old = {"id": "old", "topic": "t", "narrative": "an older field", "narrative_note": None,
           "items": [{"id": "claude-1", "text": "x", "author": "claude", "quote_disputed_by": "codex",
                      "objections": [{"by": "codex", "reason": "r", "alternative": "a"}]}],
           "calls": [{"provider": "claude", "step": "propose", "round": 1, "wall_s": 1.0}]}
    (tmp_path / "state.json").write_text(json.dumps(old), encoding="utf-8")
    loaded = st.load_state(tmp_path)
    assert loaded.items[0].id == "claude-1" and loaded.items[0].support_failure is None
    assert loaded.calls[0].tool_calls is None and loaded.synthesis is None
