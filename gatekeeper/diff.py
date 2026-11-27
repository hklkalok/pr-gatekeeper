"""Unified diff parsing. Stdlib only.

Parses ``git diff`` / GitHub pull-request diff text into per-file records
with added/removed lines and their new-file line numbers, so the risk
engine and the reviewer can attach findings to exact lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_DIFF_RE = re.compile(r"^diff --git a/(.*) b/(.*)$")
_NEW_FILE_RE = re.compile(r"^new file mode")
_DELETED_FILE_RE = re.compile(r"^deleted file mode")


@dataclass
class FileDiff:
    path: str
    is_new: bool = False
    is_deleted: bool = False
    is_binary: bool = False
    added: list = field(default_factory=list)    # [(new_lineno, text)]
    removed: list = field(default_factory=list)  # [(old_lineno, text)]

    @property
    def added_lines(self) -> int:
        return len(self.added)

    @property
    def removed_lines(self) -> int:
        return len(self.removed)


def parse_diff(diff_text: str) -> list[FileDiff]:
    """Parse unified diff text into a list of FileDiff, in order."""
    files: list[FileDiff] = []
    current: FileDiff | None = None
    new_lineno = 0
    old_lineno = 0
    in_hunk = False

    for raw in diff_text.splitlines():
        line = raw.rstrip("\n")
        m = _DIFF_RE.match(line)
        if m:
            current = FileDiff(path=m.group(2))
            files.append(current)
            in_hunk = False
            continue
        if current is None:
            continue
        if _NEW_FILE_RE.match(line):
            current.is_new = True
            continue
        if _DELETED_FILE_RE.match(line):
            current.is_deleted = True
            continue
        if line.startswith("Binary files "):
            current.is_binary = True
            continue
        if line.startswith("+++ b/"):
            continue
        if line.startswith("--- a/"):
            continue
        hunk = _HUNK_RE.match(line)
        if hunk:
            new_lineno = int(hunk.group(1))
            old_lineno = 0
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            current.added.append((new_lineno, line[1:]))
            new_lineno += 1
        elif line.startswith("-") and not line.startswith("---"):
            current.removed.append((old_lineno, line[1:]))
            old_lineno += 1
        elif line.startswith(" "):
            new_lineno += 1
            old_lineno += 1
        elif line.startswith("\\"):
            continue
    return files
