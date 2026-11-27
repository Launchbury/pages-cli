"""Tests for editing a saved .pages file via a copy (no Pages needed)."""

from pathlib import Path
from unittest.mock import patch

import pytest

from pages_cli.core import safe_edit as SE


class FakeScripts:
    """Stands in for AppleScript: tracks open/close/save calls by name."""

    def __init__(self, open_doc=None):
        self.open_doc = open_doc   # (name, modified) of the original, if open
        self.calls = []

    def __call__(self, script):
        self.calls.append(script)
        if "repeat with x in documents" in script:
            if self.open_doc:
                return f"{self.open_doc[0]}\n{'true' if self.open_doc[1] else 'false'}"
            return ""
        if "visible of process" in script and script.strip().startswith('tell application "System Events" to return'):
            return "true"
        if "open POSIX file" in script:
            return "pcedit-doc" if "pcedit-" in script else (self.open_doc or ("orig",))[0]
        return ""


def _make(tmp_path, text="original"):
    f = tmp_path / "Paper.pages"
    f.write_text(text)
    return f


def _patches(fake, after=("new text",), disk=("new text",), fail=None):
    def fake_replace_many(edits, document=None):
        if fail:
            raise RuntimeError(fail)
        return {"edits": len(edits), "replaced": 1, "paragraphs": [1], "_after": list(after)}
    return [
        patch.object(SE, "_run_applescript", fake),
        patch.object(SE, "ensure_pages_running", lambda: None),
        patch("pages_cli.core.text.replace_many", fake_replace_many),
        patch("pages_cli.core.offline.read_text", lambda p: {"body": "\n".join(disk), "other": []}),
    ]


def _run(patches, *args, **kw):
    for p in patches:
        p.start()
    try:
        return SE.replace_many_via_copy(*args, **kw)
    finally:
        for p in patches:
            p.stop()


def test_refuses_when_open_with_unsaved_changes(tmp_path):
    f = _make(tmp_path)
    fake = FakeScripts(open_doc=("Paper", True))
    with pytest.raises(RuntimeError, match="unsaved changes"):
        _run(_patches(fake), str(f), [{"old": "a", "new": "b"}])
    assert f.read_text() == "original"
    assert not any("close document" in c for c in fake.calls)


def test_original_untouched_when_edit_fails(tmp_path):
    f = _make(tmp_path)
    fake = FakeScripts(open_doc=("Paper", False))
    with pytest.raises(RuntimeError, match="boom"):
        _run(_patches(fake, fail="boom"), str(f), [{"old": "a", "new": "b"}])
    assert f.read_text() == "original"
    # left closed by default, even after a failure
    assert not any("open POSIX file" in c and "Paper.pages" in c for c in fake.calls)


def test_original_untouched_when_saved_copy_differs(tmp_path):
    f = _make(tmp_path)
    fake = FakeScripts()
    with pytest.raises(RuntimeError, match="does not match"):
        _run(_patches(fake, after=("new text",), disk=("other text",)), str(f), [{"old": "a", "new": "b"}])
    assert f.read_text() == "original"


def test_swaps_in_copy_and_keeps_backup(tmp_path):
    f = _make(tmp_path)
    fake = FakeScripts(open_doc=("Paper", False))
    real_copy = SE._copy

    def copy_and_edit(src, dst):
        real_copy(src, dst)
        Path(dst).write_text("edited")   # stands in for Pages saving the copy
    with patch.object(SE, "_copy", copy_and_edit):
        result = _run(_patches(fake), str(f), [{"old": "a", "new": "b"}], backup_dir=str(tmp_path / "bk"))
    assert f.read_text() == "edited"
    assert Path(result["backup"]).read_text() == "original"
    assert result["reopened"] is False
    assert not any("open POSIX file" in c and "Paper.pages" in c for c in fake.calls)
    assert "_after" not in result


def test_normalise_ignores_anchors_and_control_characters():
    assert SE._normalise(["a￼b\x0ec"]) == SE._normalise(["abc"])


def test_reopen_flag_reopens(tmp_path):
    f = _make(tmp_path)
    fake = FakeScripts(open_doc=("Paper", False))
    real_copy = SE._copy

    def copy_and_edit(src, dst):
        real_copy(src, dst)
        Path(dst).write_text("edited")
    with patch.object(SE, "_copy", copy_and_edit):
        result = _run(_patches(fake), str(f), [{"old": "a", "new": "b"}],
                      backup_dir=str(tmp_path / "bk"), reopen=True)
    assert result["reopened"] is True
