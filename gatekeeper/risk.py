"""Deterministic risk engine.

No model needed: the engine applies explicit, reviewable rules to the diff
and returns findings with severity, file, line, and a concrete suggestion.
Rules are cheap, explainable, and always run — the optional LLM review only
adds findings on top, never replaces these.
"""

from __future__ import annotations

from dataclasses import dataclass

from .diff import FileDiff
from .safety import RISK_PATTERNS


@dataclass
class Finding:
    severity: str  # "block" | "high" | "medium" | "low"
    rule: str
    path: str
    line: int
    message: str
    suggestion: str = ""

    def to_comment(self) -> str:
        head = f"**[{self.severity.upper()}] {self.rule}** — {self.message}"
        if self.suggestion:
            return f"{head}\n\nSuggestion: {self.suggestion}"
        return head


# Suggested fixes for the pattern rules, keyed by rule id.
_SUGGESTIONS = {
    "secret-in-code": "Move the value to an environment variable or a secret store; never commit credentials.",
    "eval-exec": "Replace eval()/exec() with a parser or an allow-listed dispatch table.",
    "shell-true": "Pass the command as a list and keep shell=False.",
    "sql-concat": "Use parameterised queries (placeholders) instead of string formatting.",
    "pickle-load": "Use a safe serialisation format (e.g. JSON) for untrusted data.",
    "debug-print": "Remove the debug output before merging.",
    "todo-left": "Resolve the marker or file a tracked issue for it.",
    "broad-permission": "Scope the permission to the minimum the job needs.",
    "http-not-https": "Switch the URL to https.",
    "bare-except": "Catch the specific exception you expect.",
}


def analyse(files: list[FileDiff], max_diff_lines: int = 20_000) -> list[Finding]:
    """Run every rule over the parsed diff. Returns findings, worst first."""
    findings: list[Finding] = []
    total_added = sum(f.added_lines for f in files)
    total_files = len(files)

    if total_files > 50:
        findings.append(Finding(
            severity="medium", rule="large-diff",
            path="(pr)", line=0,
            message=f"PR touches {total_files} files; large diffs are harder to review well.",
            suggestion="Split the change into smaller, reviewable PRs.",
        ))
    if total_added > 1000:
        findings.append(Finding(
            severity="medium", rule="large-diff",
            path="(pr)", line=0,
            message=f"PR adds {total_added} lines; large diffs hide risky changes.",
            suggestion="Split the change or add tests that cover the new code.",
        ))

    for f in files:
        if f.is_binary:
            findings.append(Finding(
                severity="low", rule="binary-file",
                path=f.path, line=0,
                message="Binary file changed; content cannot be reviewed as text.",
                suggestion="Confirm the binary is expected and from a trusted source.",
            ))
        if f.is_deleted and f.path.endswith((".py", ".js", ".ts", ".go", ".rb")):
            findings.append(Finding(
                severity="medium", rule="file-deleted",
                path=f.path, line=0,
                message="Source file deleted.",
                suggestion="Confirm nothing else imports or depends on it.",
            ))
        for lineno, text in f.added:
            for rule_id, pattern, message in RISK_PATTERNS:
                if pattern.search(text):
                    severity = "high" if rule_id in ("secret-in-code", "eval-exec", "pickle-load") else "medium"
                    findings.append(Finding(
                        severity=severity, rule=rule_id,
                        path=f.path, line=lineno, message=message,
                        suggestion=_SUGGESTIONS.get(rule_id, ""),
                    ))

    order = {"block": 0, "high": 1, "medium": 2, "low": 3}
    findings.sort(key=lambda x: (order[x.severity], x.path, x.line))
    return findings
