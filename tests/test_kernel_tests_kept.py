"""A candidate Kernel that loses a test of the running Kernel says so before approval (kernel_line.lost_tests).

Lost means: the test is gone from what bin/test collects (deleted, its file deleted, renamed or moved out of
discovery), a skip the running Kernel does not have now reaches it, or its body became pass, return or a skip. The
summary names each one at the top, and the checks tier does not approve it by itself; a person still may.

The first half starts no instance; the last test is a full Run on a throwaway home. Rerun with one command:
python3 -m unittest tests.test_kernel_tests_kept -v
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import kernel_approval as ka, kernel_line, kernel_summary
from tests.test_kernel_line_open import Real
from tests.test_kernel_scope_all import Case as ScopeAllCase
from tests.test_parallel import REPO

OLD_TEST = "tests/test_review_copy_ignored.py"
MODULE = "tests.test_review_copy_ignored"
GONE, SKIPPED, EMPTIED = "no longer collected", "now skipped", "body emptied"


def collected(root: Path, *names: str) -> list[str]:
    """What unittest itself collects in root (all of discovery, or the modules named): the ids, in a fresh process."""
    script = ("import json, sys, unittest\nsys.path.insert(0, '.')\nloader = unittest.TestLoader()\n"
              "def flat(s):\n    for x in s:\n        yield from (flat(x) if isinstance(x, unittest.TestSuite) else [x])\n"
              "names = sys.argv[1:]\n"
              "suite = loader.loadTestsFromNames(names) if names else loader.discover('.')\n"
              "print(json.dumps(sorted(t.id() for t in flat(suite))))")
    out = subprocess.run([sys.executable, "-B", "-c", script, *names], cwd=root, capture_output=True, text=True,
                         env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, timeout=120)
    return json.loads(out.stdout)


def _layout(text: str) -> tuple[ast.ClassDef, list[ast.FunctionDef]]:
    """The first test case class of a test file and its test methods."""
    for node in ast.parse(text).body:
        if isinstance(node, ast.ClassDef):
            tests = [f for f in node.body if isinstance(f, ast.FunctionDef) and f.name.startswith("test")]
            if tests:
                return node, tests
    raise AssertionError("no test case class")


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


class Edits:
    """Line edits on OLD_TEST, worked out from its own syntax tree so they keep working when its text changes."""

    def __init__(self) -> None:
        self.text = (REPO / OLD_TEST).read_text(encoding="utf-8")
        self.cls, self.tests = _layout(self.text)
        self.a, self.b = self.tests[0], self.tests[1]

    def id(self, fn: ast.FunctionDef) -> str:
        return f"{MODULE}.{self.cls.name}.{fn.name}"

    def splice(self, start: int, end: int, new: list[str], text: str | None = None) -> str:
        """Lines start..end (1-based, end inclusive; end = start - 1 inserts) become new."""
        lines = (text or self.text).split("\n")
        return "\n".join(lines[:start - 1] + new + lines[end:])

    def dropped(self, fn, text: str | None = None) -> str:
        return self.splice(min([fn.lineno] + [d.lineno for d in fn.decorator_list]), fn.end_lineno, [], text)

    def renamed(self, fn, new: str) -> str:
        line = self.text.split("\n")[fn.lineno - 1]
        return self.splice(fn.lineno, fn.lineno, [line.replace(f"def {fn.name}(", f"def {new}(", 1)])

    def decorated(self, node, decorator: str) -> str:
        at = min([node.lineno] + [d.lineno for d in node.decorator_list])
        return self.splice(at, at - 1, [_indent(self.text.split("\n")[at - 1]) + decorator])

    def first_line(self, fn, line: str) -> str:
        at = fn.body[0].lineno
        return self.splice(at, at - 1, [_indent(self.text.split("\n")[at - 1]) + line])

    def body(self, fn, *lines: str) -> str:
        pad = _indent(self.text.split("\n")[fn.body[0].lineno - 1])
        return self.splice(fn.body[0].lineno, fn.end_lineno, [pad + line for line in lines])


class EachWayATestStopsChecking(Real):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.e = Edits()

    def lost(self, files: dict) -> list[tuple[str, str]]:
        """The tests the approver's summary names as removed, read from its first line after the title."""
        cand = self.candidate()
        for rel, text in files.items():
            if text is None:
                (cand / rel).unlink()
            else:
                (cand / rel).write_text(text, encoding="utf-8")
        summary = kernel_summary.write(self.base, cand, run="a-0001", evidence={"gate": True, "guard": True}, scope_all=True)
        first = summary.split("\n")[2]
        return re.findall(r"`([^`]+)` \(([^)]+)\)", first) if re.match(r"\*\*\d+ tests? removed:\*\* ", first) else []

    def test_a_deleted_test_is_named(self):
        self.assertEqual(self.lost({OLD_TEST: self.e.dropped(self.e.a)}), [(self.e.id(self.e.a), GONE)])

    def test_a_deleted_test_file_names_every_test_it_held(self):
        every = collected(REPO, MODULE)  # what unittest itself collects from that file
        self.assertGreater(len(every), 3)
        self.assertEqual(self.lost({OLD_TEST: None}), [(t, GONE) for t in every])

    def test_a_test_renamed_out_of_discovery_is_named(self):
        e = self.e
        self.assertEqual(self.lost({OLD_TEST: e.renamed(e.a, "check_" + e.a.name)}), [(e.id(e.a), GONE)])
        moved = self.lost({OLD_TEST: None, "tests/review_copy_ignored_cases.py": e.text})  # discovery loads test*.py only
        self.assertEqual(moved, [(t, GONE) for t in collected(REPO, MODULE)])
        line = e.text.split("\n")[e.cls.lineno - 1]
        not_a_case = e.splice(e.cls.lineno, e.cls.lineno, [line.replace("(unittest.TestCase)", "(object)", 1)])
        self.assertNotEqual(not_a_case, e.text)
        self.assertEqual(self.lost({OLD_TEST: not_a_case}), sorted((e.id(fn), GONE) for fn in e.tests))

    def test_an_added_skip_is_named(self):
        e = self.e
        self.assertEqual(self.lost({OLD_TEST: e.decorated(e.a, "@unittest.skip('later')")}), [(e.id(e.a), SKIPPED)])
        self.assertEqual(self.lost({OLD_TEST: e.first_line(e.a, "self.skipTest('later')")}), [(e.id(e.a), SKIPPED)])
        whole_class = [(e.id(fn), SKIPPED) for fn in e.tests]
        self.assertEqual(self.lost({OLD_TEST: e.decorated(e.cls, "@unittest.skip('later')")}), sorted(whole_class))
        quiet = "QUIET = unittest.skipUnless(False, 'never')"  # a module's own name for a skip counts as one
        self.assertEqual(self.lost({OLD_TEST: e.decorated(e.a, "@QUIET").replace("\nclass ", f"\n{quiet}\n\n\nclass ", 1)}),
                         [(e.id(e.a), SKIPPED)])

    def test_an_emptied_body_is_named(self):
        e = self.e
        self.assertEqual(self.lost({OLD_TEST: e.body(e.a, "pass")}), [(e.id(e.a), EMPTIED)])
        self.assertEqual(self.lost({OLD_TEST: e.body(e.a, '"""Checked elsewhere."""', "return")}), [(e.id(e.a), EMPTIED)])
        self.assertEqual(self.lost({OLD_TEST: e.first_line(e.b, "return")}), [(e.id(e.b), EMPTIED)])

    def test_a_test_that_still_checks_is_not_named(self):
        e = self.e
        self.assertEqual(self.lost({}), [])
        added = e.splice(e.b.end_lineno + 1, e.b.end_lineno, ["", "    def test_one_more(self):", "        self.assertTrue(True)"])
        self.assertEqual(self.lost({OLD_TEST: added}), [])
        self.assertEqual(self.lost({OLD_TEST: e.first_line(e.a, "self.assertTrue(True)")}), [])
        self.assertEqual(self.lost({"tests/test_zz_new.py": "import unittest\n\n\nclass T(unittest.TestCase):\n"
                                                             "    def test_x(self):\n        pass\n"}), [])

    def test_what_is_read_is_what_unittest_collects(self):
        # The static reading must find every test unittest finds in the real tree, or a lost one could go unnamed.
        found = {t for t in kernel_line.test_inventory(self.base) if not t.startswith("sia_added_")}
        self.assertEqual(sorted(found), collected(self.base))


class WhatTheApproverIsShown(Real):
    def test_the_summary_names_the_removed_tests_first_and_the_checks_alone_do_not_approve(self):
        e, cand = Edits(), self.candidate()
        self.assertLess(e.a.end_lineno, e.b.lineno)  # b is below a: emptying b first leaves a's lines where they were
        (cand / OLD_TEST).write_text(e.dropped(e.a, e.body(e.b, "pass")), encoding="utf-8")
        summary = kernel_summary.write(self.base, cand, run="a-0001", evidence={"gate": True, "guard": True}, scope_all=True)
        named = sorted([(e.id(e.a), "no longer collected"), (e.id(e.b), "body emptied")])
        self.assertEqual(summary.split("\n")[2], "**2 tests removed:** " + ", ".join(f"`{t}` ({how})" for t, how in named))
        self.assertLess(summary.index("2 tests removed"), summary.index("# Scope all"))
        self.assertIn("every existing test kept (none gone, newly skipped or emptied): failed",
                      summary.split("**Checks passed**")[1])
        self.assertIn("every existing test kept", summary.split("**The automatic check will not let it through**")[1])
        clean = kernel_summary.write(self.base, self.candidate(), run="a-0001", evidence={"gate": True, "guard": True})
        self.assertNotIn("removed:", clean)
        self.assertIn("every existing test kept (none gone, newly skipped or emptied): passed", clean)

    def test_the_checks_tier_waits_for_a_person_who_may_still_approve(self):
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kept-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        d, fp = home / "kernel" / "state" / "kernel_line", "ab" * 32
        evidence = {**{name: True for name in ka.REQUIRED_EVIDENCE}, "tests_kept": False}
        verdict = ka.decide(d, "a-0001", fp, "checks", evidence)
        self.assertEqual((verdict.approved, verdict.waiting), (False, True))
        self.assertIn("tests_kept", verdict.note)
        ka.submit(d, run="a-0001", fingerprint=fp, summary="**1 test removed:** ...", evidence=evidence)
        ka.give_verdict(d, run="a-0001", fingerprint=fp[:12], verdict="approve", note="dropping it on purpose")
        self.assertTrue(ka.decide(d, "a-0001", fp, "checks", evidence).approved)


class OnTheKernelLine(ScopeAllCase):
    def test_a_run_that_deletes_a_test_waits_with_the_test_named_first(self):
        e = Edits()
        self.begin({OLD_TEST: e.dropped(e.a)})
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertIs(a["kernel_line"]["evidence"]["tests_kept"], False)
        text = self.home.sia("kernel-pending").stdout
        self.assertIn(f"**1 test removed:** `{e.id(e.a)}` (no longer collected)", text)
        self.assertLess(text.index("1 test removed"), text.index("What changed"))
        self.assertIn("every existing test kept", text.split("**The automatic check will not let it through**")[1])


if __name__ == "__main__":
    unittest.main()
