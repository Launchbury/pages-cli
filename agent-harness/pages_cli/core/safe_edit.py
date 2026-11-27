"""Edit a saved .pages file on a private copy, then swap the copy in.

Editing a document in place is slow when it is open on screen or lives in an
iCloud-synced folder: each character assignment can take ~170 ms instead of
~10-20 ms, so batches hit osascript's 30 s limit and stop part-way, leaving the
document half-edited (observed 26 Nov 2026 on a 13-page paper in ~/Documents).

This module instead:

1. refuses if the document is open with unsaved changes, and otherwise closes
   it (nothing is lost, since it is saved);
2. copies the file to a private temporary folder and opens the copy with Pages
   hidden;
3. applies the edits there (fast), checks them in Pages, saves and closes the
   copy, and checks the saved text on disk;
4. only then moves the original to a backup and moves the edited copy into its
   place. The document is left closed and Pages hidden, unless reopen=True.

If anything fails before step 4 the original file is never touched.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from pages_cli.utils.helpers import _esc
from pages_cli.utils.pages_backend import _run_applescript, ensure_pages_running

# Characters that Pages' scripting and the stored file may represent
# differently (object anchors, stored control characters). They are ignored
# when comparing the saved file with what Pages reported.
_UNSTABLE = re.compile("[\x00-\x08\x0e-\x1f￼]")


def _normalise(paragraphs: list[str]) -> list[str]:
    return [_UNSTABLE.sub("", p) for p in paragraphs]


def _find_open_document(path: str) -> dict | None:
    """Return {"name", "modified"} if Pages has this file open, else None."""
    script = (
        f'set wanted to (POSIX file "{_esc(path)}") as text\n'
        'tell application "Pages"\n'
        '  repeat with x in documents\n'
        '    try\n'
        '      if (file of x as text) is wanted then\n'
        '        return (name of x) & linefeed & (modified of x as text)\n'
        '      end if\n'
        '    end try\n'
        '  end repeat\n'
        '  return ""\n'
        'end tell'
    )
    out = _run_applescript(script)
    if not out.strip():
        return None
    name, _, modified = out.partition("\n")
    return {"name": name, "modified": modified.strip() == "true"}


def document_path(name: str | None) -> str | None:
    """POSIX path of an open document's file, or None if it has never been saved."""
    target = f'document "{_esc(name)}"' if name else "front document"
    try:
        out = _run_applescript(
            f'tell application "Pages" to return POSIX path of ((file of {target}) as alias)'
        ).strip()
    except RuntimeError:
        return None
    return out or None


def _pages_visible() -> bool | None:
    try:
        return _run_applescript(
            'tell application "System Events" to return visible of process "Pages"'
        ).strip() == "true"
    except RuntimeError:
        return None  # System Events not authorised: leave visibility alone


def _set_pages_visible(visible: bool) -> None:
    try:
        _run_applescript(
            'tell application "System Events" to set visible of process "Pages" to '
            + ("true" if visible else "false")
        )
    except RuntimeError:
        pass


def _copy(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, symlinks=True)
    else:
        shutil.copy2(src, dst)


def _open_hidden(path: Path) -> str:
    script = (
        'tell application "Pages"\n'
        f'  set d to open POSIX file "{_esc(str(path))}"\n'
        f'  if d is missing value then error "Pages returned no document for {_esc(str(path))}"\n'
        '  return name of d\n'
        'end tell'
    )
    return _run_applescript(script).strip()


def _close(name: str, saving: bool) -> None:
    flag = "saving yes" if saving else "saving no"
    _run_applescript(f'tell application "Pages" to close document "{_esc(name)}" {flag}')


def _save(name: str) -> None:
    _run_applescript(f'tell application "Pages" to save document "{_esc(name)}"')


def replace_many_via_copy(
    path: str,
    edits: list[dict],
    backup_dir: str | None = None,
    reopen: bool = False,
) -> dict:
    """Apply replace_many-style edits to the .pages file at ``path`` safely.

    ``backup_dir``: where the original is kept (default: the temporary folder,
    reported in the result). ``reopen``: reopen the document afterwards and
    restore Pages' visibility; by default it is left closed and Pages hidden. Returns the replace_many result plus
    ``backup``, ``reopened`` and ``seconds``.
    """
    from pages_cli.core.offline import read_text, split_paragraphs
    from pages_cli.core.text import replace_many

    started = time.monotonic()
    original = Path(path).expanduser().resolve()
    if not original.exists():
        raise FileNotFoundError(f"File not found: {original}")
    if original.suffix != ".pages":
        raise ValueError(f"Not a .pages file: {original}")

    ensure_pages_running()
    open_doc = _find_open_document(str(original))
    if open_doc and open_doc["modified"]:
        raise RuntimeError(
            f'"{open_doc["name"]}" is open in Pages with unsaved changes. '
            "Save it (or close it) first; nothing was changed."
        )
    was_open = open_doc is not None

    work = Path(tempfile.mkdtemp(prefix="pages-cli-edit-"))
    stem = f"pcedit-{uuid.uuid4().hex[:10]}"
    copy = work / f"{stem}{original.suffix}"
    _copy(original, copy)

    visible_before = _pages_visible()
    copy_name = None
    try:
        if was_open:
            _close(open_doc["name"], saving=False)  # unmodified, so nothing lost
        _set_pages_visible(False)
        copy_name = _open_hidden(copy)
        _set_pages_visible(False)

        result = replace_many(edits, document=copy_name)
        after = result.pop("_after")
        _save(copy_name)
        _close(copy_name, saving=False)
        copy_name = None

        on_disk = split_paragraphs(read_text(str(copy))["body"])
        if _normalise(on_disk) != _normalise(after):
            raise RuntimeError(
                "The saved copy does not match what Pages reported after the edits; "
                f"the original was not touched. The copy is at {copy}."
            )
    except Exception:
        if copy_name:
            try:
                _close(copy_name, saving=False)
            except RuntimeError:
                pass
        if was_open and reopen:
            try:
                _open_hidden(original)
            except RuntimeError:
                pass
            if visible_before is not None:
                _set_pages_visible(visible_before)
        raise

    # Swap: original -> backup, edited copy -> original's place.
    backup_root = Path(backup_dir).expanduser() if backup_dir else work
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = backup_root / f"{original.stem} (before edit {stamp}){original.suffix}"
    shutil.move(str(original), str(backup))
    try:
        shutil.move(str(copy), str(original))
    except Exception:
        shutil.move(str(backup), str(original))
        raise
    os.utime(original, None)

    reopened = False
    if reopen:
        _open_hidden(original)
        reopened = True
        if visible_before is not None:
            _set_pages_visible(visible_before)

    result.update({
        "backup": str(backup),
        "reopened": reopened,
        "seconds": round(time.monotonic() - started, 1),
    })
    return result
