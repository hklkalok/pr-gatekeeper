"""Trivial fixes — the only changes the agent applies by itself.

Scope is deliberately tiny and safe:
  * trailing whitespace on lines the PR itself added;
  * a missing newline at end of file, for files the PR touched.

Anything else (renames, logic changes, formatting) is left to the human:
the agent reports it as a suggestion instead. Fixes are only ever applied
to files in the diff, inside the checkout, after the scope guard approves
them — and only kept if the test suite still passes afterwards.
"""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Fix:
    path: str
    line: int
    kind: str  # "trailing-whitespace" | "missing-eof-newline"
    before: str
    after: str


def find_fixes(checkout_dir: str, added_by_path: dict[str, list[int]]) -> list[Fix]:
    """Find trivial fixes in the PR's added lines. Pure inspection, no writes."""
    fixes: list[Fix] = []
    for path, linenos in added_by_path.items():
        full = os.path.join(checkout_dir, path)
        if not os.path.isfile(full):
            continue
        try:
            with open(full, encoding="utf-8", errors="strict") as fh:
                lines = fh.readlines()
        except (UnicodeDecodeError, OSError):
            continue  # binary or unreadable: skip
        wanted = set(linenos)
        for lineno in sorted(wanted):
            if 1 <= lineno <= len(lines):
                text = lines[lineno - 1]
                stripped = text.rstrip("\n")
                if stripped != stripped.rstrip(" \t"):
                    fixes.append(Fix(
                        path=path, line=lineno,
                        kind="trailing-whitespace",
                        before=stripped, after=stripped.rstrip(" \t"),
                    ))
        if lines and not lines[-1].endswith("\n"):
            fixes.append(Fix(
                path=path, line=len(lines),
                kind="missing-eof-newline",
                before=lines[-1], after=lines[-1] + "\n",
            ))
    return fixes


def apply_fixes(checkout_dir: str, fixes: list[Fix]) -> list[Fix]:
    """Apply fixes to files in the checkout. Returns the fixes applied."""
    by_path: dict[str, list[Fix]] = {}
    for fix in fixes:
        by_path.setdefault(fix.path, []).append(fix)
    applied: list[Fix] = []
    for path, path_fixes in by_path.items():
        full = os.path.join(checkout_dir, path)
        with open(full, encoding="utf-8") as fh:
            lines = fh.readlines()
        for fix in path_fixes:
            if fix.kind == "trailing-whitespace":
                lines[fix.line - 1] = fix.after + "\n"
            elif fix.kind == "missing-eof-newline":
                lines[fix.line - 1] = fix.after
            applied.append(fix)
        with open(full, "w", encoding="utf-8") as fh:
            fh.writelines(lines)
    return applied
