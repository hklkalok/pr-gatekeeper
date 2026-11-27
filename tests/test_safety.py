"""Unit tests for the risk engine and the safety gates."""

import os
import unittest

from gatekeeper.config import Config
from gatekeeper.diff import parse_diff
from gatekeeper.risk import analyse
from gatekeeper.safety import Safety, SafetyBlock

FIXTURES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures")


def _files(name):
    with open(os.path.join(FIXTURES, name, "diff.patch"), encoding="utf-8") as fh:
        return parse_diff(fh.read())


class TestRisk(unittest.TestCase):
    def test_pr001_flags_eval_and_secret(self):
        findings = analyse(_files("pr-001"))
        rules = {(f.rule, f.severity) for f in findings}
        self.assertIn(("eval-exec", "high"), rules)
        self.assertIn(("secret-in-code", "high"), rules)
        self.assertIn(("debug-print", "medium"), rules)

    def test_pr002_is_clean(self):
        findings = analyse(_files("pr-002"))
        self.assertEqual(findings, [])


class TestSafety(unittest.TestCase):
    def setUp(self):
        self.safety = Safety(Config.load())

    def test_destructive_scan_blocks_rm_rf(self):
        hits = self.safety.scan_destructive([("x.sh", 3, "rm -rf /data")])
        self.assertEqual(len(hits), 1)

    def test_destructive_scan_ignores_clean_line(self):
        hits = self.safety.scan_destructive([("x.py", 1, "return a + b")])
        self.assertEqual(hits, [])

    def test_push_gate_defaults_off(self):
        allowed, _ = self.safety.push_allowed(tests_passed=True)
        self.assertFalse(allowed)

    def test_push_gate_needs_passing_tests(self):
        cfg = Config.load()
        cfg.auto_push = True
        allowed, _ = Safety(cfg).push_allowed(tests_passed=False)
        self.assertFalse(allowed)
        allowed, _ = Safety(cfg).push_allowed(tests_passed=True)
        self.assertTrue(allowed)

    def test_kill_switch_file(self):
        kill = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".kill-test")
        cfg = Config.load()
        cfg.kill_file = kill
        safety = Safety(cfg)
        self.assertFalse(safety.kill_active())
        with open(kill, "w") as fh:
            fh.write("stop\n")
        try:
            self.assertTrue(safety.kill_active())
            with self.assertRaises(Exception):
                safety.check_kill("test")
        finally:
            os.remove(kill)

    def test_scope_guard_rejects_non_diff_file(self):
        ok, _ = self.safety.write_allowed("other.py", {"calc.py"}, "/tmp/checkout")
        self.assertFalse(ok)

    def test_scope_guard_rejects_blocked_path(self):
        ok, _ = self.safety.write_allowed(".env", {".env"}, "/tmp/checkout")
        self.assertFalse(ok)

    def test_scope_guard_rejects_escape(self):
        ok, _ = self.safety.write_allowed("../escape.py", {"../escape.py"}, "/tmp/checkout")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
