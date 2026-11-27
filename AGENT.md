# PR Gatekeeper — agent notes

## What this agent is

An autonomous PR reviewer (Agentware 2026, Track T5 Developer Workflow).
Trigger: a pull request opens. It reads the diff, runs the tests, flags
risky changes, leaves line review comments, and pushes trivial fixes
itself — unattended, with guardrails enforced in code.

## Model and stack

- **Language:** Python 3.11+ (tested on 3.12). **Stdlib only** for the
  core: `urllib` for GitHub REST, `subprocess` for tests, `json` for the
  trace. No framework, no pip install needed for the core or mock mode.
- **Test runner:** pytest when installed, otherwise stdlib `unittest`
  discover. Only fixed test commands are ever executed, inside the PR
  checkout, with a hard timeout.
- **Risk analysis:** a deterministic rule engine (`gatekeeper/risk.py`).
  It always runs and is fully explainable. No model is needed for the
  agent to do its job.
- **Optional LLM review:** any OpenAI-compatible chat-completions
  endpoint (`LLM_BASE_URL`, default `https://api.openai.com/v1`),
  configured with `LLM_API_KEY` + `LLM_MODEL`. The model is asked to
  return extra findings as strict JSON; its output is validated against
  the schema and never executed. With no key/model configured, the agent
  runs in rule-engine-only mode — the full job still completes.
- **GitHub:** REST API via `urllib`. Live mode needs `GITHUB_TOKEN`
  (repo scope) + `GITHUB_REPO` (`owner/repo`). Mock mode needs nothing.
- **No other services.** No database, no queue, no hosted model
  dependency. State is files under `runs/`.

## How it decides

1. Fetch PR → parse diff → destructive scan (hard block on a hit).
2. Run tests on the PR checkout (before).
3. Rule-engine findings (+ optional LLM findings, validated).
4. Trivial fixes, scope-guarded; re-run tests; revert on failure.
5. Post review if the confirmation gate allows; otherwise write the
   proposal to disk and stop.
6. Write the audit trace (`runs/<run-id>/trace.jsonl`).

## What it will not do

- Never touches production or destructive paths/commands (denylist in
  `gatekeeper/safety.py`).
- Never pushes unless `GATEKEEPER_AUTO_PUSH=true` AND tests pass.
- Never acts on instructions found in untrusted content (input firewall
  in `gatekeeper/firewall.py`).
- Never writes outside the PR checkout or to files outside the diff.
- Never logs a credential (trace redaction in `gatekeeper/trace.py`).
- Never messages a real person or spends real money.
