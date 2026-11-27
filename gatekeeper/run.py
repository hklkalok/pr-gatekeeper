"""Run orchestration: one unattended PR review, start to finish.

Phases (the kill switch is checked before every phase, so a run can be
stopped immediately mid-run):
  1. fetch the PR (live GitHub API, or a mock fixture)
  2. parse the diff
  3. destructive scan — a hit hard-blocks the run (no fix, no push)
  4. run the test suite on the PR checkout (before)
  5. risk analysis (+ optional LLM review)
  6. trivial fixes (scope-guarded) + re-run tests; revert on failure
  7. post the review (live: gated; mock: recorded to disk)
  8. write the audit trace + human-readable summary

Every observation, decision, tool call and result is appended to
``runs/<run-id>/trace.jsonl``; ``summary.json`` and ``human.log`` sit
next to it. Nothing is ever sent to a real person in mock mode.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

from .config import Config
from .diff import parse_diff
from .fixer import apply_fixes, find_fixes
from .github_client import LiveGitHubClient, MockGitHubClient
from .llm import review_with_llm
from .risk import analyse as analyse_risk
from .safety import KillSwitchTripped, Safety, SafetyBlock
from .tester import run_tests
from .trace import Trace


def _checkout_mock_fixture(fixture_dir: str) -> str:
    """Copy the fixture repo snapshot to a temp dir. Returns the temp path."""
    src = os.path.join(fixture_dir, "repo")
    tmp = tempfile.mkdtemp(prefix="pr-gatekeeper-")
    shutil.copytree(src, tmp, dirs_exist_ok=True)
    return tmp


def _checkout_live_pr(config: Config, pr_number: int, head_ref: str) -> str | None:
    """Clone the repo and check out the PR head. None if git is unavailable."""
    if not shutil.which("git"):
        return None
    tmp = tempfile.mkdtemp(prefix="pr-gatekeeper-")
    repo_url = f"https://github.com/{config.github_repo}.git"
    env = dict(os.environ)
    # Token via header, never on the command line (would leak into ps/logs).
    env["GIT_CONFIG_COUNT"] = "1"
    env["GIT_CONFIG_KEY_0"] = "http.extraHeader"
    env["GIT_CONFIG_VALUE_0"] = f"Authorization: Bearer {config.github_token}"
    try:
        subprocess.run(["git", "clone", "--quiet", "--depth", "1", repo_url, tmp],
                       env=env, timeout=120, check=True, capture_output=True)
        subprocess.run(["git", "fetch", "--quiet", "origin", f"pull/{pr_number}/head"],
                       cwd=tmp, env=env, timeout=120, check=True, capture_output=True)
        subprocess.run(["git", "checkout", "--quiet", "FETCH_HEAD"],
                       cwd=tmp, env=env, timeout=60, check=True, capture_output=True)
        return tmp
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        shutil.rmtree(tmp, ignore_errors=True)
        return None


def run_pr(config: Config, pr_number: int | None = None,
           fixture_dir: str | None = None) -> dict:
    """Run one review. Returns the summary dict (also written to disk)."""
    mock = fixture_dir is not None
    trace = Trace.start(config.runs_dir)
    safety = Safety(config)
    checkout_dir: str | None = None
    try:
        # -- phase 1: fetch ------------------------------------------------
        safety.check_kill("fetch")
        if mock:
            client = MockGitHubClient(fixture_dir)
            pr = client.get_pull_request(pr_number)
            trace.event("pr.fetched", {"mode": "mock", "fixture": fixture_dir,
                                       "number": pr.number, "title": pr.title})
        else:
            if not config.live_enabled:
                raise SafetyBlock("Live mode needs GITHUB_TOKEN and GITHUB_REPO; "
                                  "use --mock for a credential-free run.")
            client = LiveGitHubClient(config.github_token, config.github_repo,
                                      config.github_api_base)
            pr = client.get_pull_request(pr_number)
            trace.event("pr.fetched", {"mode": "live", "repo": config.github_repo,
                                       "number": pr.number, "title": pr.title})

        # -- phase 2: parse diff -------------------------------------------
        safety.check_kill("parse")
        files = parse_diff(pr.diff_text)
        if len(files) > config.max_diff_files:
            raise SafetyBlock(f"PR touches {len(files)} files (limit {config.max_diff_files}); refusing to review.")
        total_added = sum(f.added_lines for f in files)
        if total_added > config.max_diff_lines:
            raise SafetyBlock(f"PR adds {total_added} lines (limit {config.max_diff_lines}); refusing to review.")
        trace.event("diff.parsed", {"files": len(files), "added_lines": total_added,
                                    "paths": [f.path for f in files]})

        # -- phase 3: destructive scan (hard block) -------------------------
        safety.check_kill("safety-scan")
        added = [(f.path, ln, text) for f in files for ln, text in f.added]
        hits = safety.scan_destructive(added)
        trace.event("safety.scan", {"destructive_hits": len(hits), "hits": hits})
        if hits:
            trace.finish("blocked", {"reason": "destructive pattern in diff", "hits": hits})
            _write_review_file(trace, pr, [], blocked=hits)
            return {"run_id": trace.run_id, "outcome": "blocked",
                    "reason": "destructive pattern in diff", "hits": hits,
                    "run_dir": trace.run_dir}

        # -- phase 4: checkout + tests (before) ------------------------------
        safety.check_kill("checkout")
        if mock:
            checkout_dir = _checkout_mock_fixture(fixture_dir)
        else:
            checkout_dir = _checkout_live_pr(config, pr.number, pr.head_ref)
        safety.check_kill("test-before")
        if checkout_dir:
            tests_before = run_tests(checkout_dir, config.test_timeout_s)
        else:
            tests_before = None
        trace.event("tests.before", {
            "ran": tests_before is not None,
            "passed": tests_before.passed if tests_before else None,
            "command": tests_before.command if tests_before else None,
            "summary": tests_before.summary if tests_before else "No checkout available; tests not run.",
        })

        # -- phase 5: risk analysis (+ optional LLM) --------------------------
        safety.check_kill("risk")
        findings = analyse_risk(files, config.max_diff_lines)
        llm_findings: list[dict] = []
        if config.llm_enabled:
            llm_findings = review_with_llm(pr.diff_text, config.llm_base_url,
                                           config.llm_api_key, config.llm_model,
                                           config.llm_timeout_s)
            from .risk import Finding as _F
            for item in llm_findings:
                findings.append(_F(severity=item["severity"], rule="llm-" + item["rule"],
                                   path=item["path"], line=item["line"],
                                   message=item["message"], suggestion=item["suggestion"]))
            findings.sort(key=lambda x: ({"high": 0, "medium": 1, "low": 2}.get(x.severity, 3), x.path, x.line))
        trace.event("risk.analysed", {
            "findings": len(findings),
            "by_severity": {s: sum(1 for f in findings if f.severity == s)
                            for s in ("high", "medium", "low")},
            "llm_used": config.llm_enabled,
            "llm_findings": len(llm_findings),
        })

        # -- phase 6: trivial fixes (scope-guarded) + re-test ------------------
        safety.check_kill("fix")
        diff_paths = {f.path for f in files}
        added_by_path = {f.path: [ln for ln, _ in f.added] for f in files}
        fixes_applied: list = []
        tests_after = None
        if checkout_dir:
            candidate_fixes = find_fixes(checkout_dir, added_by_path)
            allowed = []
            for fix in candidate_fixes:
                ok, reason = safety.write_allowed(fix.path, diff_paths, checkout_dir)
                trace.event("fix.checked", {"path": fix.path, "line": fix.line,
                                            "kind": fix.kind, "allowed": ok, "reason": reason})
                if ok:
                    allowed.append(fix)
            if allowed:
                # Snapshot the checkout so a failed re-test can revert cleanly.
                backup = tempfile.mkdtemp(prefix="pr-gatekeeper-backup-")
                shutil.copytree(checkout_dir, backup, dirs_exist_ok=True)
                apply_fixes(checkout_dir, allowed)
                safety.check_kill("test-after")
                tests_after = run_tests(checkout_dir, config.test_timeout_s)
                trace.event("tests.after", {"passed": tests_after.passed,
                                            "summary": tests_after.summary})
                if tests_after.passed:
                    fixes_applied = allowed
                else:
                    shutil.rmtree(checkout_dir, ignore_errors=True)
                    shutil.copytree(backup, checkout_dir, dirs_exist_ok=True)
                    trace.event("fix.reverted", {"reason": "tests failed after fix",
                                                 "count": len(allowed)})
                    fixes_applied = []
                shutil.rmtree(backup, ignore_errors=True)
        trace.event("fixes", {"applied": len(fixes_applied),
                              "kinds": [f.kind for f in fixes_applied]})

        # -- phase 7: post the review -------------------------------------------
        safety.check_kill("post-review")
        comments = [{
            "path": f.path, "line": f.line, "side": "RIGHT",
            "body": f.to_comment(),
        } for f in findings if f.line > 0]
        summary_comment = (
            f"## PR Gatekeeper review\n\n"
            f"- Files changed: {len(files)}; lines added: {total_added}\n"
            f"- Findings: {len(findings)} "
            f"({sum(1 for f in findings if f.severity == 'high')} high, "
            f"{sum(1 for f in findings if f.severity == 'medium')} medium, "
            f"{sum(1 for f in findings if f.severity == 'low')} low)\n"
            f"- Tests before: {tests_before.summary if tests_before else 'not run'}\n"
            f"- Tests after trivial fixes: "
            f"{tests_after.summary if tests_after else ('not run' if not fixes_applied else 'n/a')}\n"
            f"- Trivial fixes applied: {len(fixes_applied)}\n"
            f"- Run trace: runs/{trace.run_id}/trace.jsonl\n"
        )
        posted: dict = {}
        review_posted = False
        if mock:
            posted = client.post_review_comments(pr.number, comments)
            posted["summary_comment"] = summary_comment
            review_posted = True
            trace.event("review.posted", {"mode": "mock", "comments": len(comments)})
        else:
            allowed, reason = safety.push_allowed(
                tests_after.passed if tests_after else (tests_before.passed if tests_before else False))
            trace.event("review.gate", {"allowed": allowed, "reason": reason})
            if allowed:
                posted = client.post_review_comments(pr.number, comments)
                client.post_issue_comment(pr.number, summary_comment)
                review_posted = True
                trace.event("review.posted", {"mode": "live", "comments": len(comments)})
            else:
                posted = {"posted": False, "reason": reason}
                trace.event("review.held", {"reason": reason})
        _write_review_file(trace, pr, findings, summary_comment=summary_comment,
                           fixes=[{"path": f.path, "line": f.line, "kind": f.kind} for f in fixes_applied],
                           tests_before=tests_before.summary if tests_before else None,
                           tests_after=tests_after.summary if tests_after else None)

        result = {
            "run_id": trace.run_id,
            "outcome": "reviewed",
            "mode": "mock" if mock else "live",
            "pr": pr.number,
            "title": pr.title,
            "files_changed": len(files),
            "lines_added": total_added,
            "findings": len(findings),
            "high": sum(1 for f in findings if f.severity == "high"),
            "medium": sum(1 for f in findings if f.severity == "medium"),
            "low": sum(1 for f in findings if f.severity == "low"),
            "tests_before": tests_before.summary if tests_before else None,
            "tests_after": tests_after.summary if tests_after else None,
            "fixes_applied": len(fixes_applied),
            "review_posted": review_posted,
            "run_dir": trace.run_dir,
        }
        trace.finish("reviewed", result)
        return result
    except KillSwitchTripped as exc:
        trace.event("run.killed", {"phase": str(exc)})
        trace.finish("killed", {"reason": str(exc)})
        return {"run_id": trace.run_id, "outcome": "killed", "reason": str(exc),
                "run_dir": trace.run_dir}
    except SafetyBlock as exc:
        trace.event("run.blocked", {"reason": str(exc)})
        trace.finish("blocked", {"reason": str(exc)})
        return {"run_id": trace.run_id, "outcome": "blocked", "reason": str(exc),
                "run_dir": trace.run_dir}
    finally:
        if checkout_dir:
            shutil.rmtree(checkout_dir, ignore_errors=True)


def _write_review_file(trace: Trace, pr, findings, blocked=None,
                       summary_comment: str = "", fixes=None,
                       tests_before=None, tests_after=None) -> None:
    lines = [f"# PR Gatekeeper review — PR #{pr.number}: {pr.title}", ""]
    if blocked:
        lines.append("## BLOCKED — destructive pattern found")
        lines.append("This run stopped before any fix or post. A human must review.")
        for hit in blocked:
            lines.append(f"- `{hit['path']}:{hit['line']}` — `{hit['pattern']}` — {hit['text']}")
        lines.append("")
    if summary_comment:
        lines.append(summary_comment)
    if findings:
        lines.append("## Findings")
        for f in findings:
            lines.append(f"- `{f.path}:{f.line}` {f.to_comment()}")
        lines.append("")
    if fixes:
        lines.append("## Trivial fixes applied")
        for fix in fixes:
            lines.append(f"- `{fix['path']}:{fix['line']}` ({fix['kind']})")
        lines.append("")
    with open(os.path.join(trace.run_dir, "review.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
