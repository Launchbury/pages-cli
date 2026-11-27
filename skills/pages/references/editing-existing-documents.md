# Editing a document that already has content

Read this before changing text in an existing document. The working rules in SKILL.md
(back up, never close every document, Pages autosaves in place) apply throughout.

## Reading a file without opening Pages

```bash
pages-cli document read-file "<file>.pages" --numbered   # add --other for text boxes, headers, footnotes; --json for structure
```

Needs no running Pages. Table cell text is not included. Paragraphs are separated by
line feeds, but a line feed is not the only paragraph break: Pages also breaks
paragraphs at U+0004 and U+0005 (stored in real documents) and, by test, at U+000B,
U+000C, U+000D and U+2029. `--numbered` and the JSON `paragraphs` list apply that rule,
and the numbering matched live Pages exactly on a 632-paragraph document containing
51 U+0005 and 8 U+0004 characters. (A plain split on line feeds gave 573 paragraphs
there, so never number paragraphs yourself from `body`.) U+2028 soft breaks and U+FFFC
object anchors stay inside their paragraph. Other stored control characters such as
U+000E are left inline, unchecked. It reads the saved file, so unsaved edits in an
open window do not appear, and Pages may not yet have autosaved a recent edit.

## Small text fixes

Pages' scripting can replace a word or character in place and the paragraph keeps its
style. Replacing the whole body (`text set`) resets styles, so don't use it for edits.
Scripting cannot set paragraph styles at all, and assigning to a character *range*
corrupts the text -- larger rewrites and style changes go through the person.

```bash
pages-cli --json text find "phrase" --ignore-case       # paragraph + character positions
pages-cli text replace "old" "new" --paragraph 3 --occurrence 1
pages-cli text replace-word 3 2 "new"                    # paragraph, word (Pages' own word boundaries)
pages-cli text replace-char 3 14 ","
pages-cli text delete-range 3 10 20                      # inclusive
```

Each edit re-reads every paragraph and reports a mismatch instead of hiding it. The
commands don't call save, but Pages autosaves (see Working rules in SKILL.md). A line
feed in the new text starts a new paragraph in the same style. Text is matched exactly,
so a straight quote will not match a curly one.

For more than a handful of edits, do not repeat these commands in a loop: see "Many edits
at once (batch them)" below.

Tested on a copy of a bilingual document (632 paragraphs, thousands of combining marks,
mixed fonts and styles inside paragraphs). These results were measured on one setup
(macOS 27.2, Pages Creator Studio 15.4); timings and Pages' behaviour may differ on
other versions, so treat them as observations to re-check, not guarantees:
- Positions are Pages' own characters: they equalled Python's code-point counts in all
  632 paragraphs, including those with combining marks.
- Style survives: an italic run, a bold-italic run shortened by a letter, a right-to-left
  word in its own font replaced by a shorter one, and a lone combining mark deleted all
  kept their fonts and sizes, and later runs shifted correctly.
- A replacement that straddles a style change takes the style of the first character
  of the span; the untouched remainder keeps its own. Replace each styled run
  separately if that matters.
- Speed (changed 26 Nov 2026): each replaced span is two Apple events, a range delete
  plus one character set, not one event per character; both keep surrounding styles
  (checked inside and across an italic run). 39 sentence-sized edits on a 13-page paper
  took 6.6 s in all. Editing a document in place while it is open on screen, in an
  iCloud-synced folder, ran ~10x slower per event and timed out part-way.
- **Saved documents are now edited via a copy by default** (`text replace`,
  `text replace-many`): pages-cli refuses if the document has unsaved changes, else
  closes it, edits a hidden copy in a temp folder, checks the result in Pages and on
  disk, then moves the original to a backup (`--backup-dir`, else the temp folder;
  the path is reported) and swaps the copy in. The document is then left closed and Pages hidden; add `--reopen`
  to reopen it (John, 26 Nov 2026: reopening it after every edit was annoying).
  A failure never touches the original. `--in-place` restores the old behaviour.
- If a batch fails midway the error says how many assignments were applied: the
  document is then partly edited, so restore the backup.

Routine: (1) copy the `.pages` file with `cp -R` as the backup; (2) make the edits;
(3) if a check fails, close the document and copy the backup back over the file, then
report; (4) otherwise confirm on disk with `document read-file` (allow up to ~30 s for
the autosave, or `document save`); (5) delete the backup.

## Many edits at once (batch them)

Each `text replace` call re-reads **every paragraph** of the document to verify the
result, so the cost is per call, not per character. On a 647-paragraph document with
combining marks that is several seconds per call: 14 separate replaces ran for minutes and
were interrupted part-way, leaving the document in an unknown partial state. The same 12
edits sent as one batch took 14 seconds, with one verification.

So for more than a handful of edits, do not loop over `pages-cli text replace`. Use
`text replace-many` **(new, fork only)**: it takes a JSON list of edits, checks them all
first (any edit with no match, an out-of-range occurrence, or an overlap with another edit
changes nothing), sends them in one script, and verifies the whole document once.

```bash
cat > edits.json <<'EOF'
[{"old": "tasted of the water", "new": "tasted the water"},
 {"old": "quitted", "new": "quit", "paragraph": 340},
 {"old": "cat", "new": "dog", "occurrence": 2}]
EOF
pages-cli text replace-many edits.json        # or: ... replace-many -  (JSON on stdin)
```

Each object has `old` and `new`, and optionally `paragraph`, `occurrence` and
`ignore_case`, with the same meaning as in `text replace`. Check `pages-cli text --help`
lists `replace-many` before relying on it. Measured on the 647-paragraph document: 2 edits
took 12 s, 12 edits took 14 s (the cost is the fixed read and verify, not the edit count).

Notes from using this:
- Every edit is matched against the document **as it is before any edit**, so an edit
  never sees another edit's output. Several matches in one paragraph are fine, but two
  edits that overlap are rejected.
- Paragraph numbers come from the open document (`text find` or `document read-file
  --numbered` after saving). `new` may contain `\n` (starts a new paragraph in the same
  style, so later paragraph numbers shift) or U+2028 (a soft line break that stays inside
  the paragraph, as used to put a second line inside a glossary entry). Generate the JSON
  with a short Python script when the strings contain Hebrew pointing, so the combining
  marks are copied from the document text instead of retyped.
- To turn one paragraph into many entries, fill the existing paragraphs one-to-one and put
  the surplus entries, newline-separated, into the last paragraph.
- Deleting whole paragraphs works through AppleScript (tested on a scratch copy and a real
  document: exactly that paragraph disappeared, nothing else moved):
  `osascript -e 'tell application "Pages" to delete paragraph N of body text of document "NAME"'`.
  Delete from the bottom up so earlier numbers stay valid, take the numbers from a fresh
  `read-file --numbered`, and diff before and after. Empty paragraphs are not a substitute:
  they still take a line of space. In zsh a variable holding "108 88 85" is not split when
  unquoted, so write the numbers out (`for n in 108 88 85`) or the command is malformed.
- After the batch, save, close only that document, and verify on disk: `read-file
  --numbered` before and after, and check the only differences are the intended ones
  (apply the same regex to the "before" lines and compare).
- Say before opening Pages, back up with `cp -R` first, and work on a copy. If the user
  interrupts a long run, the file may be partly edited: re-read it from disk before
  deciding what is left, and never repeat edits blindly.

## Saving to a new path

`document save --path P` writes the file, but a document that was edited by script
before its first save-as can stay an **Untitled** window that is not linked to the
file (observed on macOS 27.2 / Pages Creator Studio 15.4); opening the file again then
gives a second copy. The command warns when this happens. Use
`document save --path P --reopen` to close that window without saving and open the
written file. Pages may leave an extra `Untitled.pages` autosave behind (see
pitfalls.md).
