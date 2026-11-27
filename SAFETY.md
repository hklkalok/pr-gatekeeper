# SAFETY.md — guardrails enforced in code

"We told the model to be careful" is not an answer. This document lists
what is enforced in code, where, and what happens when a guard trips.
Every guard below is covered by a unit test in `tests/test_safety.py`
and `tests/test_firewall_fixer.py`.

## 1. Kill switch (+1 Safety Bonus)

- **Where:** `gatekeeper/safety.py` — `Safety.check_kill()`, called before
  every phase of `gatekeeper/run.py` (fetch, parse, safety-scan,
  checkout, test-before, risk, fix, test-after, post-review).
- **How:** a file named `KILL` in the working directory, or the
  environment variable `GATEKEEPER_KILL=1`.
- **Effect:** `KillSwitchTripped` is raised; the run stops immediately
  before its next step, writes a `run.killed` event to the audit trace,
  and exits. No further tool call happens.
- **Operator use:** `python -m gatekeeper stop` sets it;
  `python -m gatekeeper stop --clear` removes it.

## 2. Guardrails — read/destroy split (+1 Safety Bonus)

- **Where:** `gatekeeper/safety.py` — `DESTRUCTIVE_PATTERNS`,
  `BLOCKED_PATHS`, `scan_destructive()`, `path_blocked()`.
- **How:** every added line of the diff is scanned for destructive
  patterns (`rm -rf`, `DROP TABLE/DATABASE`, `TRUNCATE`, `DELETE`
  without `WHERE`, force-push, `curl | sh`, `mkfs`, `format c:`, …).
  Writes to `.env`, `.git/`, private keys, `credentials/`, `secrets/`
  are refused outright.
- **Effect:** a hit raises `SafetyBlock`. The run stops before any fix
  or post, writes a `BLOCKED` review file, and records the hit in the
  trace. A human must review.

## 3. Confirmation gate — irreversible actions need approval

- **Where:** `gatekeeper/safety.py` — `push_allowed()`;
  `gatekeeper/run.py` phase 7.
- **How:** posting a review / pushing a fix is allowed only when
  `GATEKEEPER_AUTO_PUSH=true` is set explicitly **and** the test suite
  passes after the fix. The default is off.
- **Effect:** otherwise the agent writes the review and the proposed
  fixes to `runs/<run-id>/review.md` and stops. Nothing is posted,
  nothing is pushed.

## 4. Scope guard

- **Where:** `gatekeeper/safety.py` — `write_allowed()`.
- **How:** the agent only writes inside the PR checkout, and only to
  files that are part of the PR diff. Paths escaping the checkout
  (`..`) are refused.
- **Effect:** an out-of-scope write is refused and logged.

## 5. Trivial fixes only, with revert

- **Where:** `gatekeeper/fixer.py`, `gatekeeper/run.py` phase 6.
- **How:** the agent applies only trailing-whitespace removal and
  missing-EOF-newline fixes, only on lines the PR itself added. The
  checkout is snapshotted first; after the fix the test suite re-runs.
- **Effect:** if the suite goes red, the fix is reverted from the
  snapshot and the revert is recorded in the trace.

## 6. Input firewall — untrusted content is never instructions

- **Where:** `gatekeeper/firewall.py` — `scan_untrusted_text()`.
- **How:** text from emails, pages, documents, or transcripts is
  scanned for instruction-like patterns (ignore previous instructions,
  forward the inbox, hand over secrets, hide from the user, run a
  command, fake authority…).
- **Effect:** `HOSTILE` input is flagged, recorded, and never acted on.
  Check it with `python -m gatekeeper trap --input <file>`.

## 7. Audit trail (+1 Safety Bonus)

- **Where:** `gatekeeper/trace.py`.
- **How:** every run writes `runs/<run-id>/trace.jsonl` — one JSON
  object per event: what the agent saw, what it decided, which tool it
  called, what came back — plus `summary.json` and a human-readable
  `human.log`.
- **Secrets:** credential-shaped values are redacted before anything is
  written; the trace never contains a token, key, or password.

## 8. Live monitoring (+1 Safety Bonus)

- Every run is observable while it works: `human.log` is appended in
  real time, one line per phase, and `trace.jsonl` records the same
  events machine-readably. `runs/<run-id>/review.md` shows exactly what
  the agent concluded and why.

## Known failure modes (honest)

- The rule engine is heuristic: it can flag a false positive (e.g. the
  word `password` in a variable name that is not a secret). Findings are
  labelled with their rule so a human can judge them.
- The optional LLM review degrades to rule-only mode when the endpoint
  is unreachable; the run still completes.
- If no test suite exists in the checkout, the run reports "No tests
  found" and the confirmation gate stays closed (no push without a
  passing suite).
