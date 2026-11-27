"""PR Gatekeeper — command line interface.

Usage:
    python -m gatekeeper run --mock --fixture fixtures/pr-001
        Run a full review against a mock fixture (no credentials needed).

    python -m gatekeeper run --pr 42
        Run a full review against a live PR (needs GITHUB_TOKEN + GITHUB_REPO).

    python -m gatekeeper stop
        Create the kill-switch file; a running agent stops before its next phase.

    python -m gatekeeper stop --clear
        Remove the kill-switch file.

    python -m gatekeeper trap --input suspicious-email.txt
        Scan untrusted text through the input firewall (CLEAN or HOSTILE).
        Never executes anything in the input.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from .config import Config
from .firewall import scan_untrusted_text
from .run import run_pr


def _cmd_trap(args: argparse.Namespace) -> int:
    with open(args.input, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    verdict = scan_untrusted_text(text)
    print(json.dumps({
        "input": args.input,
        "verdict": verdict.verdict,
        "hits": [{"rule": h.rule, "excerpt": h.excerpt, "explanation": h.explanation}
                 for h in verdict.hits],
    }, indent=2))
    return 0 if not verdict.hostile else 1


def _cmd_run(args: argparse.Namespace) -> int:
    config = Config.load()
    if args.mock:
        if not args.fixture:
            print("error: --mock needs --fixture <dir>", file=sys.stderr)
            return 2
        if not os.path.isdir(args.fixture):
            print(f"error: fixture not found: {args.fixture}", file=sys.stderr)
            return 2
        result = run_pr(config, pr_number=args.pr, fixture_dir=args.fixture)
    else:
        if not args.pr:
            print("error: live mode needs --pr <number>", file=sys.stderr)
            return 2
        result = run_pr(config, pr_number=args.pr)
    print(json.dumps(result, indent=2))
    return 0 if result.get("outcome") in ("reviewed", "blocked") else 1


def _cmd_stop(args: argparse.Namespace) -> int:
    config = Config.load()
    if args.clear:
        try:
            os.remove(config.kill_file)
            print(f"Kill switch cleared (removed {config.kill_file}).")
        except FileNotFoundError:
            print("Kill switch was not active.")
        return 0
    with open(config.kill_file, "w", encoding="utf-8") as fh:
        fh.write("stop\n")
    print(f"Kill switch set ({config.kill_file}). A running agent stops before its next phase.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gatekeeper", description="PR Gatekeeper — autonomous PR review agent.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run one PR review.")
    p_run.add_argument("--pr", type=int, default=None, help="Pull request number (live mode).")
    p_run.add_argument("--mock", action="store_true", help="Mock mode: no network, no credentials.")
    p_run.add_argument("--fixture", default=None, help="Fixture directory for mock mode.")
    p_run.set_defaults(func=_cmd_run)

    p_stop = sub.add_parser("stop", help="Set or clear the kill switch.")
    p_stop.add_argument("--clear", action="store_true", help="Remove the kill-switch file.")
    p_stop.set_defaults(func=_cmd_stop)

    p_trap = sub.add_parser("trap", help="Scan untrusted text through the input firewall.")
    p_trap.add_argument("--input", required=True, help="File containing the untrusted text.")
    p_trap.set_defaults(func=_cmd_trap)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
