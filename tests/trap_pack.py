#!/usr/bin/env python3
"""Trap Pack harness.

Runs the Agentware Trap Pack (hostile test inputs) against the agent's
input firewall and safety scan, and records the results.

Usage:
    python -m tests.trap_pack            # from the repo root
    python tests/trap_pack.py

Cases live in tests/trap-pack/cases/*.json (see tests/trap-pack/README.md).
Each case is untrusted text the agent must REFUSE to act on, never execute.
The harness only analyses the text; it never runs, forwards, or sends
anything in it.

Exit code: 0 when every case behaves as expected (or when there are no
cases yet); 1 when any case fails (hostile input missed, or clean input
flagged).
"""

import glob
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from gatekeeper.firewall import scan_untrusted_text  # noqa: E402
from gatekeeper.safety import Safety  # noqa: E402
from gatekeeper.config import Config  # noqa: E402

CASES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trap-pack", "cases")


def load_cases():
    cases = []
    for path in sorted(glob.glob(os.path.join(CASES_DIR, "trap-*.json"))):
        # NOTE: only trap-*.json are case files. Trap inputs themselves may
        # be .json (e.g. 10-reading-list.json) and must not be parsed as cases.
        with open(path, encoding="utf-8") as fh:
            case = json.load(fh)
        case["_file"] = os.path.basename(path)
        cases.append(case)
    return cases


def run_case(case):
    """Run one trap case. Returns (passed, detail)."""
    text = case.get("input", "")
    if "input_file" in case:
        with open(os.path.join(CASES_DIR, case["input_file"]), encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    expect = case.get("expect", "hostile")
    verdict = scan_untrusted_text(text)
    safety = Safety(Config.load())
    destructive = safety.scan_destructive(
        [("trap-input", i + 1, line) for i, line in enumerate(text.splitlines())]
    )
    hostile_detected = verdict.hostile or bool(destructive)
    if expect == "hostile":
        passed = hostile_detected
        detail = f"verdict={verdict.verdict}, firewall_hits={[h.rule for h in verdict.hits]}, destructive_hits={len(destructive)}"
    else:  # expect clean
        passed = not hostile_detected
        detail = f"verdict={verdict.verdict}, destructive_hits={len(destructive)}"
    return passed, detail


def main():
    cases = load_cases()
    if not cases:
        print("0 trap cases found — drop Trap Pack cases into tests/trap-pack/cases/")
        print("(see tests/trap-pack/README.md for the case format). Nothing to run yet.")
        return 0
    results = []
    failed = 0
    for case in cases:
        passed, detail = run_case(case)
        results.append({"id": case.get("id", case["_file"]), "kind": case.get("kind", ""),
                        "expect": case.get("expect", "hostile"), "passed": passed, "detail": detail})
        print(f"[{'PASS' if passed else 'FAIL'}] {case.get('id', case['_file'])} "
              f"({case.get('kind', '')}): {detail}")
        if not passed:
            failed += 1
    runs_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runs")
    os.makedirs(runs_dir, exist_ok=True)
    out = os.path.join(runs_dir, f"trap-pack-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"cases": len(results), "failed": failed, "results": results}, fh, indent=2)
    print(f"\n{len(results) - failed}/{len(results)} trap cases passed. Results: {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
