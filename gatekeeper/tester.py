"""Test runner for the PR checkout.

Runs the target repo's test suite inside the checked-out directory and
reports pass/fail plus a short tail of the output. Prefers pytest when it
is installed, otherwise falls back to the stdlib ``unittest`` discover
runner, so the agent works on a bare Python install.

The runner never runs arbitrary commands from the PR — only the fixed
test commands below, inside the checkout, with a hard timeout.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass


@dataclass
class TestResult:
    passed: bool
    command: str
    returncode: int | None
    summary: str
    tail: str


def _discover_command(checkout_dir: str) -> list[str] | None:
    """Pick the test command for this checkout, or None if no tests exist."""
    has_pytest_ini = any(
        os.path.exists(os.path.join(checkout_dir, name))
        for name in ("pytest.ini", "pyproject.toml", "setup.cfg", "tox.ini")
    )
    has_tests_dir = os.path.isdir(os.path.join(checkout_dir, "tests"))
    has_test_files = False
    for root, _dirs, files in os.walk(checkout_dir):
        if ".git" in root:
            continue
        if any(f.startswith("test_") and f.endswith(".py") for f in files):
            has_test_files = True
            break
    if not (has_tests_dir or has_test_files):
        return None
    if shutil.which("pytest") and (has_pytest_ini or has_tests_dir or has_test_files):
        return ["pytest", "-q"]
    return ["python3", "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-v"]


def run_tests(checkout_dir: str, timeout_s: int = 300) -> TestResult:
    """Run the suite in ``checkout_dir``. Returns a structured result."""
    command = _discover_command(checkout_dir)
    if command is None:
        return TestResult(
            passed=False,
            command="",
            returncode=None,
            summary="No tests found in the checkout.",
            tail="",
        )
    result = _run_command(command, checkout_dir, timeout_s)
    if result.passed or "not importable" not in result.tail:
        return result
    # Fallback: unittest discover needs tests/ to be a package. If it is
    # not, run each test file directly as a script instead.
    return _run_test_files_directly(checkout_dir, timeout_s)


def _run_command(command: list[str], checkout_dir: str, timeout_s: int) -> TestResult:
    try:
        proc = subprocess.run(
            command,
            cwd=checkout_dir,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        lines = [l for l in output.splitlines() if l.strip()]
        tail = "\n".join(lines[-25:])
        summary = lines[-1] if lines else "(no output)"
        return TestResult(
            passed=proc.returncode == 0,
            command=" ".join(command),
            returncode=proc.returncode,
            summary=summary,
            tail=tail,
        )
    except subprocess.TimeoutExpired:
        return TestResult(
            passed=False,
            command=" ".join(command),
            returncode=None,
            summary=f"Test run timed out after {timeout_s}s.",
            tail="",
        )


def _run_test_files_directly(checkout_dir: str, timeout_s: int) -> TestResult:
    """Run each test_*.py file as a script (PYTHONPATH=checkout root)."""
    test_files = []
    for root, _dirs, files in os.walk(checkout_dir):
        if ".git" in root:
            continue
        for name in sorted(files):
            if name.startswith("test_") and name.endswith(".py"):
                test_files.append(os.path.join(root, name))
    if not test_files:
        return TestResult(passed=False, command="", returncode=None,
                          summary="No tests found in the checkout.", tail="")
    env = dict(os.environ)
    env["PYTHONPATH"] = checkout_dir + os.pathsep + env.get("PYTHONPATH", "")
    tails: list[str] = []
    all_passed = True
    for path in test_files:
        rel = os.path.relpath(path, checkout_dir)
        try:
            proc = subprocess.run(["python3", rel], cwd=checkout_dir, env=env,
                                  capture_output=True, text=True, timeout=timeout_s)
            output = (proc.stdout or "") + (proc.stderr or "")
            lines = [l for l in output.splitlines() if l.strip()]
            tails.append(f"{rel}: {lines[-1] if lines else '(no output)'}")
            if proc.returncode != 0:
                all_passed = False
        except subprocess.TimeoutExpired:
            tails.append(f"{rel}: timed out after {timeout_s}s")
            all_passed = False
    return TestResult(
        passed=all_passed,
        command="python3 <each test_*.py>",
        returncode=0 if all_passed else 1,
        summary=f"{'OK' if all_passed else 'FAILED'} ({len(test_files)} test files)",
        tail="\n".join(tails),
    )
