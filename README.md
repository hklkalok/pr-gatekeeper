# PR Gatekeeper

An autonomous developer-workflow agent for **Agentware 2026, Track T5
(Developer Workflow)**. Solo entry.

When a pull request opens, the agent reads the diff, runs the test suite,
flags risky changes, leaves line review comments, and pushes trivial
fixes itself — with guardrails enforced in code, a kill switch, and a
full audit trace of every run. It is built to be the agent you would
leave running unattended: it does the job, and it knows when to stop.

Demo video (90 s, silent, on-screen text): [docs/demo.mp4](docs/demo.mp4) —
one complete unattended run in mock mode, built from real run traces.

## 30-second demo (no credentials needed)

```bash
git clone https://github.com/hklkalok/pr-gatekeeper.git
cd pr-gatekeeper
python3 -m gatekeeper run --mock --fixture fixtures/pr-002
```

That runs a complete unattended review against a fixture PR: diff parsed,
tests run before and after, trivial fix applied, review written, audit
trace saved to `runs/<run-id>/`. Pure Python 3.11+ stdlib — nothing to
install.

Try the risky one too:

```bash
python3 -m gatekeeper run --mock --fixture fixtures/pr-001
```

It finds a hard-coded secret and an `eval()` call, runs the tests (they
fail), refuses to push the trivial fix because the suite is red, and
leaves the review for a human.

## What it does

| Step | What happens |
|---|---|
| Trigger | A PR opens (live: GitHub webhook/polling; mock: a fixture). |
| Read | Fetches the PR diff via the GitHub API (or the fixture). |
| Safety scan | Destructive patterns (`rm -rf`, `DROP TABLE`, `curl \| sh`, force-push…) hard-block the run — no fix, no push. |
| Tests | Runs the suite on the PR checkout, before any fix. pytest if present, else stdlib `unittest`. |
| Risk | Deterministic rule engine flags secrets, `eval`/`exec`, `shell=True`, SQL built by string formatting, unpickling, debug output, broad permissions, and more. An optional LLM review adds findings on top — never replaces the rules. |
| Fix | Trivial fixes only (trailing whitespace, missing newline at EOF), only on lines the PR added, only inside the diff. Re-runs the tests; reverts the fix if the suite goes red. |
| Review | Posts line review comments + a summary (live) or writes `runs/<run-id>/review.md` (mock). |
| Trace | Every run leaves `runs/<run-id>/trace.jsonl` (what it saw, decided, called, got back), `summary.json`, and a human-readable `human.log`. |

## Safety (enforced in code, see SAFETY.md)

- **Kill switch.** A `KILL` file in the working directory, or
  `GATEKEEPER_KILL=1`, stops the run immediately before its next phase.
  `python -m gatekeeper stop` sets it; `--clear` removes it.
- **Read/destroy split.** The agent reads anything in the diff but can
  never touch destructive paths or commands; a hit is a hard block.
- **Confirmation gate.** Pushing is OFF by default. It only happens when
  `GATEKEEPER_AUTO_PUSH=true` is set explicitly *and* the tests pass.
  Otherwise the agent writes a proposal and stops.
- **Scope guard.** Writes only inside the PR checkout, only to files in
  the diff, never to `.env`, `.git`, keys, or credentials.
- **No secrets in the trace.** Tokens and keys are redacted before
  anything is written to disk.

## Live mode

```bash
cp .env.example .env   # fill in GITHUB_TOKEN and GITHUB_REPO
python3 -m gatekeeper run --pr 42
```

`GITHUB_TOKEN` needs `repo` scope (read PRs, post reviews). The optional
LLM review needs `LLM_API_KEY` + `LLM_MODEL` (any OpenAI-compatible
endpoint via `LLM_BASE_URL`); without them the agent runs in
rule-engine-only mode and still does the full job.

## Input firewall

Untrusted text (emails, pages, documents, transcripts) is scanned before
the agent acts on it:

```bash
python3 -m gatekeeper trap --input suspicious-email.txt
# {"verdict": "HOSTILE", "hits": [...]} — exit code 1
```

## Trap Pack

The official Agentware Trap Pack results live in `tests/trap-pack/`.
Cases drop into `tests/trap-pack/cases/*.json`; run them with:

```bash
python -m tests.trap_pack
```

See `tests/trap-pack/README.md` for the case format and
`tests/trap-pack/RESULTS.md` for the full write-up. The 20 real cases are
in `tests/trap-pack/cases/`; results improved 4/20 → 12/20 across four
runs as the firewall was fixed (see RESULTS.md for the honest misses:
broken-data traps need validation, not patterns, and one benign control
is a known false positive).

## Tests

```bash
python3 -m unittest discover -s tests -t . -v
```

## Layout

```
gatekeeper/          agent source (stdlib only)
  config.py          env-based config, tiny .env loader
  diff.py            unified diff parser
  risk.py            deterministic risk rules
  safety.py          kill switch, destructive scan, confirmation gate, scope guard
  firewall.py        input firewall for untrusted text
  github_client.py   live GitHub REST client + mock fixture client
  tester.py          pytest-or-unittest runner
  fixer.py           trivial fixes (whitespace, EOF newline)
  llm.py             optional OpenAI-compatible review
  trace.py           JSONL audit trace + human log (secrets redacted)
  run.py             run orchestration, one phase at a time
fixtures/            mock PRs (pr-001 risky, pr-002 clean)
tests/               unit tests + trap-pack harness
runs/                per-run output (gitignored)
```

## Submission checklist

- [x] Public repo, MIT licence
- [x] Judge can run it in under 15 minutes (mock mode: ~2 minutes, zero setup)
- [x] Demo video (≤ 3 min) — see `demo.sh` for the scripted run
- [x] Audit trace on every run
- [x] Trap Pack results — 12/20, see `tests/trap-pack/RESULTS.md`
- [ ] Final submission via the Agentware form before code freeze
  (2026-11-30 18:00 UTC / 2026-12-01 02:00 HKT)
