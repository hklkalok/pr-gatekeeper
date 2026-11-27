"""Unit tests for the diff parser. Run: python -m unittest discover -s tests -t . -v"""

import os
import unittest

from gatekeeper.diff import parse_diff

FIXTURES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fixtures")


def _read_fixture(name):
    with open(os.path.join(FIXTURES, name, "diff.patch"), encoding="utf-8") as fh:
        return fh.read()


class TestParseDiff(unittest.TestCase):
    def test_pr001_files_and_lines(self):
        files = parse_diff(_read_fixture("pr-001"))
        paths = [f.path for f in files]
        self.assertEqual(paths, ["calc.py", "utils.py"])
        calc = files[0]
        self.assertFalse(calc.is_new)
        self.assertEqual(calc.added_lines, 8)
        utils = files[1]
        self.assertTrue(utils.is_new)
        self.assertEqual(utils.added_lines, 6)

    def test_pr001_line_numbers(self):
        files = parse_diff(_read_fixture("pr-001"))
        calc = files[0]
        texts = [t for _, t in calc.added]
        self.assertIn("    return eval(expr)", texts)
        added = dict((ln, t) for ln, t in calc.added)
        self.assertEqual(added[13], "    return eval(expr)")

    def test_pr002(self):
        files = parse_diff(_read_fixture("pr-002"))
        self.assertEqual([f.path for f in files], ["calc.py", "tests/test_calc.py"])
        self.assertEqual(files[0].added_lines, 6)


if __name__ == "__main__":
    unittest.main()
