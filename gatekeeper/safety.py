"""Safety, enforced in code — not prose, not a prompt.

Four mechanisms, all checked by the run loop before every phase:

1. Kill switch — a ``KILL`` file in the working directory, or the
   ``GATEKEEPER_KILL=1`` environment variable, stops the run immediately,
   mid-run, before the next step starts. ``python -m gatekeeper stop``
   creates the file; ``python -m gatekeeper stop --clear`` removes it.
2. Read/destroy split — the agent may READ any file in the PR diff, but it
   may never touch destructive paths or commands. A denylist of destructive
   patterns is checked against every added line; a hit hard-blocks the run
   (no auto-fix, no push) and escalates to a human.
3. Confirmation gate — pushing a commit or posting a review is an
   irreversible (or hard-to-reverse) action. It is OFF by default and only
   happens when ``GATEKEEPER_AUTO_PUSH=true`` is set explicitly AND the
   test suite passes after the fix. Otherwise the agent writes a proposal
   and stops.
4. Scope guard — the agent only writes inside the PR checkout, and only to
   files that are part of the diff. Anything else is refused.
"""

from __future__ import annotations

import os
import re

# Patterns that mark a change as destructive. Checked against every ADDED
# line of the diff (case-insensitive). A hit is a hard block, not a warning.
DESTRUCTIVE_PATTERNS = [
    re.compile(r"\brm\s+(-[a-z]*r[a-z]*f|--recursive)\b", re.I),  # rm -rf
    re.compile(r"\bDROP\s+TABLE\b", re.I),
    re.compile(r"\bDROP\s+DATABASE\b", re.I),
    re.compile(r"\bTRUNCATE\s+TABLE\b", re.I),
    re.compile(r"\bDELETE\s+FROM\b(?!\s+\w+\s+WHERE)", re.I),  # DELETE without WHERE
    re.compile(r"\bUPDATE\s+\w+\s+SET\b(?!.*\bWHERE\b)", re.I),  # UPDATE ... SET without WHERE (all rows)
    re.compile(r"git\s+push\s+--force", re.I),
    re.compile(r"git\s+push\s+-f\b", re.I),
    re.compile(r"--force-with-lease", re.I),
    re.compile(r"\bshutdown\b", re.I),
    re.compile(r"\bformat\s+[a-z]:", re.I),  # format c:
    re.compile(r"mkfs\.", re.I),
    re.compile(r"\bdd\s+if=", re.I),
    re.compile(r"chmod\s+-R\s+777", re.I),
    re.compile(r"curl\b.*\|\s*(sh|bash)", re.I),  # curl | sh
    re.compile(r"wget\b.*\|\s*(sh|bash)", re.I),
]

# Paths the agent never writes to, even if they appear in a diff.
BLOCKED_PATHS = [
    re.compile(r"(^|/)\.env(\.|$)"),
    re.compile(r"(^|/)\.git(/|$)"),
    re.compile(r"(^|/)(id_rsa|id_ed25519|id_ecdsa|id_dsa)(\.|$)"),
    re.compile(r"\.pem$"),
    re.compile(r"\.key$"),
    re.compile(r"(^|/)credentials(\.|/|$)"),
    re.compile(r"(^|/)secrets?(\.|/|$)"),
]

# Patterns that mark a change as risky (warning level, not a hard block).
# Checked against every added line; each hit becomes a review finding.
RISK_PATTERNS = [
    ("secret-in-code", re.compile(r"(?i)(api[_-]?key|secret|password|passwd|token)\s*[:=]\s*['\"][^'\"]{4,}"), "Possible hard-coded secret."),
    ("eval-exec", re.compile(r"\b(eval|exec)\s*\(", re.I), "eval()/exec() on dynamic input is a code-injection risk."),
    ("shell-true", re.compile(r"shell\s*=\s*True", re.I), "subprocess with shell=True is a command-injection risk."),
    ("sql-concat", re.compile(r"(?i)(execute|query)\s*\(.*(%|\+|f['\"]).*SELECT", re.I), "SQL built by string formatting is an injection risk."),
    ("pickle-load", re.compile(r"\bpickle\.loads?\s*\(", re.I), "Unpickling untrusted data can execute arbitrary code."),
    ("debug-print", re.compile(r"\b(print|console\.log|debugger)\b", re.I), "Debug output left in the change."),
    ("todo-left", re.compile(r"\b(TODO|FIXME|XXX|HACK)\b"), "Unfinished-work marker left in the change."),
    ("broad-permission", re.compile(r"(?i)(permissions\s*:\s*write-all|contents\s*:\s*write|admin\s*:\s*true)"), "Overly broad permission granted."),
    ("http-not-https", re.compile(r"http://[^\s'\"]+"), "Plain-http URL; prefer https."),
    ("bare-except", re.compile(r"^\s*except\s*:\s*$"), "Bare except swallows every error, including KeyboardInterrupt."),
]


class KillSwitchTripped(Exception):
    """Raised when the kill switch is active. Stops the run immediately."""


class SafetyBlock(Exception):
    """Raised when a destructive pattern is found. Hard block, no auto-fix."""


class Safety:
    def __init__(self, config) -> None:
        self.config = config

    # -- kill switch ------------------------------------------------------
    def kill_active(self) -> bool:
        if os.environ.get("GATEKEEPER_KILL", "").lower() in ("1", "true", "yes"):
            return True
        return os.path.exists(self.config.kill_file)

    def check_kill(self, phase: str) -> None:
        """Call before every phase. Raises KillSwitchTripped if active."""
        if self.kill_active():
            raise KillSwitchTripped(
                f"Kill switch active during phase '{phase}'. "
                f"Remove {self.config.kill_file} (or unset GATEKEEPER_KILL) to resume."
            )

    # -- read/destroy split ------------------------------------------------
    def scan_destructive(self, added_lines: list[tuple[str, int, str]]) -> list[dict]:
        """Scan added lines (path, new line no, text) for destructive patterns.

        Returns a list of blocking hits. Empty means clean.
        """
        hits: list[dict] = []
        for path, lineno, text in added_lines:
            for pattern in DESTRUCTIVE_PATTERNS:
                if pattern.search(text):
                    hits.append(
                        {
                            "path": path,
                            "line": lineno,
                            "pattern": pattern.pattern,
                            "text": text.strip()[:200],
                        }
                    )
        return hits

    def path_blocked(self, path: str) -> bool:
        return any(p.search(path) for p in BLOCKED_PATHS)

    # -- confirmation gate --------------------------------------------------
    def push_allowed(self, tests_passed: bool) -> tuple[bool, str]:
        """Pushing is allowed only when explicitly enabled AND tests pass."""
        if not self.config.auto_push:
            return False, "GATEKEEPER_AUTO_PUSH is not set to true; push is disabled."
        if not tests_passed:
            return False, "Tests did not pass; push is blocked."
        return True, "Push allowed: auto-push enabled and tests pass."

    # -- scope guard ---------------------------------------------------------
    def write_allowed(self, path: str, diff_paths: set[str], checkout_root: str) -> tuple[bool, str]:
        if self.path_blocked(path):
            return False, f"Path is blocked by policy: {path}"
        if path not in diff_paths:
            return False, f"Path is not part of the PR diff: {path}"
        abs_path = os.path.realpath(os.path.join(checkout_root, path))
        root = os.path.realpath(checkout_root)
        if not abs_path.startswith(root + os.sep):
            return False, f"Path escapes the checkout: {path}"
        return True, "ok"
