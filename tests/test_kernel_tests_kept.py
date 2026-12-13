"""A candidate Kernel that loses or weakens a test of the running Kernel says so before approval
(kernel_line.compare_tests).

Lost means: the test is gone from what bin/test collects (deleted, its file or package deleted, renamed or moved out of
discovery, its class no longer a test case or now defined under an if / try / with), a skip the running Kernel does not
have now reaches it, or its body became pass, return or a skip (or returns before it calls anything). Weakened means its
decorators, its classes' bases, the assertion helpers or run machinery on the way, or the module's patches of unittest
changed, or it asserts less. The summary names them at the top, a whole file or package in one entry, and the checks
tier does not approve by itself; a person still may. A test renamed with the same body, the same discovery and the same
class around it is said to be renamed, not lost; with anything around it changed it is weakened, "moved to" its new id.
Reading that fails says so instead. One Run compares the same two trees once.

The first half starts no instance; the last tests are full Runs on a throwaway home. Rerun with one command:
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

from kernel import kernel_approval as ka, kernel_flow, kernel_line, kernel_summary
from tests.test_kernel_line_open import Real
from tests.test_kernel_scope_all import Case as ScopeAllCase
from tests.test_parallel import REPO

OLD_TEST = "tests/test_review_copy_ignored.py"
MODULE = "tests.test_review_copy_ignored"
GONE, SKIPPED, EMPTIED = "no longer collected", "skip added or changed", "body emptied"
ENTRY = r"`([^`]+)` \(([^)]+)\)"  # one test as the summary names it: `id` (how)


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

    def first_lines(self, fn, *lines: str) -> str:
        at = fn.body[0].lineno
        return self.splice(at, at - 1, [_indent(self.text.split("\n")[at - 1]) + line for line in lines])

    def top_level(self, *lines: str, text: str | None = None) -> str:
        """lines at the top of the module, just before the first class."""
        return self.splice(self.cls.lineno, self.cls.lineno - 1, [*lines, "", ""], text)

    def under(self, *header: str) -> str:
        """The test case class, as it is, defined inside a block whose first lines are header."""
        start = min([self.cls.lineno] + [d.lineno for d in self.cls.decorator_list])
        lines = self.text.split("\n")[start - 1:self.cls.end_lineno]
        return self.splice(start, self.cls.end_lineno, [*header, *("    " + x if x else x for x in lines)])

    def in_class(self, *lines: str) -> str:
        return self.splice(self.cls.lineno + 1, self.cls.lineno, ["    " + line for line in lines])

    def ids(self) -> list[str]:
        return [self.id(fn) for fn in self.tests]


class Seen:
    """What the top of the approver's summary says about the tests (kernel_summary.write, the lines before its headers)."""

    def __init__(self, summary: str) -> None:
        self.summary = summary
        lines = summary.split("\n")[2:]
        self.top = lines[:next(i for i, line in enumerate(lines) if line.startswith(("# ", "**What changed**")))]
        self.kept = f"{kernel_summary.LABELS['tests_kept']}: passed" in summary.split("**Checks passed**")[1]

    def line(self, head: str) -> str:
        return next((x for x in self.top if re.match(rf"\*\*[\d,]+ tests? {head}:\*\* ", x)), "")

    @property
    def removed(self) -> list[tuple[str, str]]:
        return re.findall(ENTRY, self.line("removed"))

    @property
    def files(self) -> list[tuple[str, str, int]]:
        """Whole files or packages: (path, "removed" or "still there", how many tests)."""
        return [(p, w, int(n.replace(",", ""))) for p, w, n in
                re.findall(r"`([^`]+)` (removed|still there): ([\d,]+) tests?", self.line("removed"))]

    @property
    def weakened(self) -> list[tuple[str, str]]:
        return re.findall(ENTRY, self.line("weakened"))

    @property
    def renamed(self) -> list[tuple[str, str]]:
        line = next((x for x in self.top if re.match(r"[\d,]+ tests? renamed ", x)), "")
        return re.findall(r"`([^`]+)` renamed to `([^`]+)`", line)


def write(root: Path, files: dict) -> Path:
    for rel, text in files.items():
        if text is None:
            (root / rel).unlink(missing_ok=True)  # a file only the changed running Kernel has (seen, base=)
        else:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
    return root


class Shown(Real):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.e = Edits()

    def seen(self, files: dict, base: dict | None = None) -> Seen:
        """The approver's summary of a candidate with files changed, against the running Kernel (with base changed)."""
        old = self.base
        if base:
            old = self.tmp / "base2"
            shutil.rmtree(old, ignore_errors=True)
            write(shutil.copytree(self.base, old, symlinks=True), base)
        return Seen(kernel_summary.write(old, write(self.candidate(), files), run="a-0001",
                                         evidence={"gate": True, "guard": True}, scope_all=True))


class EachWayATestStopsChecking(Shown):
    def lost(self, files: dict) -> list[tuple[str, str]]:
        seen = self.seen(files)
        self.assertEqual(seen.kept, not seen.removed and not seen.files and not seen.weakened)
        return seen.removed

    def test_a_deleted_test_is_named(self):
        self.assertEqual(self.lost({OLD_TEST: self.e.dropped(self.e.a)}), [(self.e.id(self.e.a), GONE)])

    def test_a_deleted_test_file_is_named_once_with_every_test_it_held(self):
        every = collected(REPO, MODULE)  # what unittest itself collects from that file
        self.assertGreater(len(every), 3)
        seen = self.seen({OLD_TEST: None})
        self.assertEqual((seen.files, seen.removed), ([(OLD_TEST, "removed", len(every))], []))
        self.assertIn(f"**{len(every)} tests removed:** `{OLD_TEST}` removed: {len(every)} tests no longer collected",
                      seen.top)

    def test_a_test_renamed_out_of_discovery_is_named(self):
        e = self.e
        self.assertEqual(self.lost({OLD_TEST: e.renamed(e.a, "check_" + e.a.name)}), [(e.id(e.a), GONE)])
        moved = self.seen({OLD_TEST: None, "tests/review_copy_ignored_cases.py": e.text})  # discovery loads test*.py only
        self.assertEqual(moved.files, [(OLD_TEST, "removed", len(collected(REPO, MODULE)))])
        line = e.text.split("\n")[e.cls.lineno - 1]
        not_a_case = e.splice(e.cls.lineno, e.cls.lineno, [line.replace("(unittest.TestCase)", "(object)", 1)])
        self.assertNotEqual(not_a_case, e.text)
        self.assertEqual(self.lost({OLD_TEST: not_a_case}), sorted((t, GONE) for t in e.ids()))

    def test_a_class_put_under_a_condition_is_named(self):
        e = self.e
        for header in (["if False:"], ["from typing import TYPE_CHECKING", "", "", "if TYPE_CHECKING:"]):
            with self.subTest(header[-1]):
                text = e.under(*header)
                ran = collected(write(self.candidate(), {OLD_TEST: text}), MODULE)
                self.assertEqual(set(ran) & set(e.ids()), set())  # unittest itself finds none of them
                self.assertEqual(self.lost({OLD_TEST: text}), sorted((t, GONE) for t in e.ids()))
                self.assertEqual(self.lost({OLD_TEST: text, "tests/test_zz_new.py": e.text.replace(e.cls.name, "Another")}),
                                 sorted((t, GONE) for t in e.ids()))  # not a rename into a class unittest does not find
                self.assertEqual(self.seen({OLD_TEST: text}, base={OLD_TEST: text}).top, [])  # it was so already

    def test_unittest_rebound_after_its_import_loses_every_test_of_the_file(self):
        seen = self.seen({OLD_TEST: self.e.top_level("unittest = types.SimpleNamespace(TestCase=object)")})
        self.assertEqual(seen.files, [(OLD_TEST, "still there", len(collected(REPO, MODULE)))])

    def test_an_added_skip_is_named(self):
        e = self.e
        self.assertEqual(self.lost({OLD_TEST: e.decorated(e.a, "@unittest.skip('later')")}), [(e.id(e.a), SKIPPED)])
        self.assertEqual(self.lost({OLD_TEST: e.first_line(e.a, "self.skipTest('later')")}), [(e.id(e.a), SKIPPED)])
        self.assertEqual(self.lost({OLD_TEST: e.decorated(e.cls, "@unittest.skip('later')")}),
                         sorted((t, SKIPPED) for t in e.ids()))
        quiet = "QUIET = unittest.skipUnless(False, 'never')"  # a module's own name for a skip counts as one
        self.assertEqual(self.lost({OLD_TEST: e.top_level(quiet, text=e.decorated(e.a, "@QUIET"))}), [(e.id(e.a), SKIPPED)])

    def test_a_skip_helper_of_another_module_is_a_skip_however_it_is_reached(self):
        e = self.e
        helper = {"tests/quiet_help.py": "def quiet(case):\n    case.skipTest('not today')\n"}
        for imported, call in (("from tests import quiet_help", "quiet_help.quiet(self)"),
                               ("import tests.quiet_help", "tests.quiet_help.quiet(self)"),
                               ("from tests.quiet_help import quiet", "quiet(self)")):
            with self.subTest(imported):
                text = e.top_level(imported, text=e.first_line(e.a, call))
                self.assertEqual(self.lost({**helper, OLD_TEST: text}), [(e.id(e.a), SKIPPED)])

    def test_a_skip_whose_condition_is_redefined_is_named(self):
        def module(condition: str) -> dict:
            return {"tests/test_zz_cond.py": f"import unittest\n\n{condition}\n\n\nclass Cond(unittest.TestCase):\n"
                                             "    @unittest.skipUnless(on(), 'needs it on')\n"
                                             "    def test_x(self):\n        self.assertTrue(on())\n"}
        on, off = module("def on():\n    return True"), module("def on():\n    return False")
        self.assertEqual(self.seen(off, base=on).removed, [("tests.test_zz_cond.Cond.test_x", SKIPPED)])
        self.assertEqual(self.seen(on, base=on).removed, [])

    def test_an_emptied_body_is_named(self):
        e = self.e
        self.assertEqual(self.lost({OLD_TEST: e.body(e.a, "pass")}), [(e.id(e.a), EMPTIED)])
        self.assertEqual(self.lost({OLD_TEST: e.body(e.a, '"""Checked elsewhere."""', "return")}), [(e.id(e.a), EMPTIED)])
        self.assertEqual(self.lost({OLD_TEST: e.first_line(e.b, "return")}), [(e.id(e.b), EMPTIED)])
        # a bare return anywhere before the first call: what comes after it never runs
        self.assertEqual(self.lost({OLD_TEST: e.first_lines(e.b, "ready = True", "if ready:", "    return")}),
                         [(e.id(e.b), EMPTIED)])
        self.assertEqual(self.lost({OLD_TEST: e.first_lines(e.b, "if os.environ.get('X'):", "    return")}), [])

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


class Weakened(Shown):
    """Changes that leave a test collected and its body as it was, but have it check less."""

    def weakened(self, files: dict) -> list[tuple[str, str]]:
        seen = self.seen(files)
        self.assertEqual((seen.removed, seen.kept), ([], not seen.weakened))
        return seen.weakened

    def test_a_decorator_the_running_kernel_does_not_have(self):
        e = self.e
        text = e.top_level("def quietly(f):", "    return lambda self: None", text=e.decorated(e.a, "@quietly"))
        self.assertEqual(self.weakened({OLD_TEST: text}), [(e.id(e.a), "decorators changed")])

    def test_assertions_redefined_in_the_class_or_patched_at_the_top(self):
        e = self.e
        self.assertEqual(self.weakened({OLD_TEST: e.in_class("assertIn = lambda *a, **k: None")}),
                         [(t, "assertion helpers or run machinery changed") for t in sorted(e.ids())])
        patched = self.weakened({OLD_TEST: e.top_level("unittest.TestCase.assertIn = lambda *a, **k: None")})
        self.assertEqual(patched, [(t, "assertion helpers or run machinery changed") for t in collected(REPO, MODULE)])

    def test_a_base_that_runs_nothing(self):
        e = self.e
        line = e.text.split("\n")[e.cls.lineno - 1]
        text = e.top_level("class Quiet:", "    def run(self, result=None):", "        return result",
                           text=e.splice(e.cls.lineno, e.cls.lineno, [line.replace("(unittest.TestCase)", "(Quiet, unittest.TestCase)", 1)]))
        self.assertEqual(self.weakened({OLD_TEST: text}),
                         [(t, "its classes' bases changed, assertion helpers or run machinery changed") for t in sorted(e.ids())])

    def test_fewer_assertions(self):
        e = self.e
        one = e.a.body[1]
        self.assertTrue(ast.unparse(one).startswith("self.assert"))
        self.assertEqual(self.weakened({OLD_TEST: e.splice(one.lineno, one.end_lineno, [])}),
                         [(e.id(e.a), f"assertions {kernel_line._asserts(e.a)} -> {kernel_line._asserts(e.a) - 1}")])


class RenamedOrTheSame(Shown):
    def test_a_test_renamed_with_the_same_body_is_kept_and_said_to_be_renamed(self):
        e = self.e
        seen = self.seen({OLD_TEST: e.renamed(e.a, "test_renamed")})
        self.assertEqual((seen.removed, seen.weakened, seen.kept), ([], [], True))
        self.assertEqual(seen.renamed, [(e.id(e.a), f"{MODULE}.{e.cls.name}.test_renamed")])
        moved = self.seen({OLD_TEST: None, "tests/test_review_copy_moved.py": e.text})
        self.assertEqual((moved.files, moved.removed, moved.kept), ([], [], True))
        self.assertEqual(moved.renamed, sorted((t, t.replace(MODULE, "tests.test_review_copy_moved")) for t in collected(REPO, MODULE)))

    def test_a_renamed_test_that_now_skips_is_not_a_rename(self):
        e = self.e
        text = e.renamed(e.a, "test_renamed")
        seen = self.seen({OLD_TEST: e.splice(e.a.lineno, e.a.lineno - 1, ["    @unittest.skip('later')"], text)})
        self.assertEqual((seen.removed, seen.renamed), ([(e.id(e.a), GONE)], []))

    def test_a_rename_into_another_discovery_or_with_other_fixtures_is_a_weakening(self):
        def module(setup: str = "self.v = 1", check: str = "self.assertEqual(self.v, 1)", test: str = "test_x") -> str:
            return ("import unittest\n\n\nclass Kept(unittest.TestCase):\n"
                    f"    def setUp(self):\n        {setup}\n\n    def check(self):\n        {check}\n\n"
                    f"    def {test}(self):\n        self.check()\n        self.assertTrue(self.v)\n")
        was, old = {"tests/test_zz_kept.py": module()}, "tests.test_zz_kept.Kept.test_x"
        for why, files, new in (
                ("another discovery, tests/added/ runs only with bin/test --added",
                 {"tests/test_zz_kept.py": None, "tests/added/test_zz_kept.py": module()}, "sia_added_test_zz_kept.Kept.test_x"),
                ("the fixtures or methods it calls on self differ",
                 {"tests/test_zz_kept.py": module(setup="self.v = 2", test="test_y")}, "tests.test_zz_kept.Kept.test_y"),
                ("the fixtures or methods it calls on self differ",
                 {"tests/test_zz_kept.py": module(check="pass", test="test_y")}, "tests.test_zz_kept.Kept.test_y")):
            with self.subTest(why, new=new):
                seen = self.seen(files, base=was)
                self.assertEqual((seen.removed, seen.renamed, seen.kept), ([], [], False))
                self.assertEqual(seen.weakened, [(old, f"moved to {new}: {why}")])
        same = self.seen({"tests/test_zz_kept.py": None, "tests/test_zz_kept_here.py": module(test="test_y")}, base=was)
        self.assertEqual((same.renamed, same.kept), ([(old, "tests.test_zz_kept_here.Kept.test_y")], True))

    def test_an_alias_of_the_test_case_class_loses_nothing(self):
        e = self.e
        line = e.text.split("\n")[e.cls.lineno - 1]
        text = e.top_level("TC = unittest.TestCase",
                           text=e.splice(e.cls.lineno, e.cls.lineno, [line.replace("(unittest.TestCase)", "(TC)", 1)]))
        seen = self.seen({OLD_TEST: text})
        self.assertEqual((seen.top, seen.kept), ([], True))


class WhatTheApproverIsShown(Real):
    def test_the_summary_names_the_removed_tests_first_and_the_checks_alone_do_not_approve(self):
        e, cand = Edits(), self.candidate()
        self.assertLess(e.a.end_lineno, e.b.lineno)  # b is below a: emptying b first leaves a's lines where they were
        (cand / OLD_TEST).write_text(e.dropped(e.a, e.body(e.b, "pass")), encoding="utf-8")
        summary = kernel_summary.write(self.base, cand, run="a-0001", evidence={"gate": True, "guard": True}, scope_all=True)
        named = sorted([(e.id(e.a), "no longer collected"), (e.id(e.b), "body emptied")])
        self.assertEqual(summary.split("\n")[2], "**2 tests removed:** " + ", ".join(f"`{t}` ({how})" for t, how in named))
        self.assertLess(summary.index("2 tests removed"), summary.index("# Scope all"))
        self.assertIn(kernel_summary.LABELS["tests_kept"] + ": failed", summary.split("**Checks passed**")[1])
        self.assertIn("every existing test kept", summary.split("**The automatic check will not let it through**")[1])
        clean = kernel_summary.write(self.base, self.candidate(), run="a-0001", evidence={"gate": True, "guard": True})
        self.assertNotIn("removed:", clean)
        self.assertIn(kernel_summary.LABELS["tests_kept"] + ": passed", clean)

    def test_a_whole_package_lost_is_one_entry_and_the_summary_stays_small(self):
        every = [t for t in kernel_line.test_inventory(self.base) if not t.startswith("sia_added_")]
        self.assertGreater(len(every), 1000)
        cand = write(self.candidate(), {"tests/__init__.py": None})
        summary = kernel_summary.write(self.base, cand, run="a-0001", evidence={"gate": True, "guard": True}, scope_all=True)
        seen = Seen(summary)
        self.assertEqual(seen.files, [("tests/__init__.py", "removed", len(every))])
        self.assertRegex(seen.top[0], rf"^\*\*[\d,]+ tests removed:\*\* `tests/__init__.py` removed: {len(every):,} tests no longer collected")
        self.assertLess(len(summary), kernel_flow.MAX_SUMMARY_CHARS)

    def test_a_long_list_names_the_first_entries_and_how_many_more(self):
        many = kernel_line.TestsCompared(lost=tuple((f"tests.test_x.T.test_{i:03d}", GONE) for i in range(57)))
        line = kernel_line.tests_text(many)[0]
        self.assertTrue(line.startswith("**57 tests removed:** `tests.test_x.T.test_000` (no longer collected)"), line)
        self.assertEqual(len(re.findall(ENTRY, line)), kernel_line.SHOWN)
        self.assertTrue(line.endswith(f", ... and {57 - kernel_line.SHOWN} more"), line)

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


class ComparedOncePerRun(Shown):
    def test_the_same_two_trees_are_read_once_and_a_changed_candidate_again(self):
        from unittest import mock
        kernel_line._COMPARED.clear()
        cand = self.candidate()
        with mock.patch.object(kernel_line._Tests, "inventory", autospec=True,
                               side_effect=kernel_line._Tests.inventory) as read:
            first = kernel_line.compare_tests(self.base, cand)  # _verify, then the summary: the same pair
            self.assertIs(kernel_line.compare_tests(self.base, cand), first)
            self.assertEqual((read.call_count, first.kept), (2, True))
            write(cand, {OLD_TEST: self.e.dropped(self.e.a)})
            again = kernel_line.compare_tests(self.base, cand)
            self.assertEqual((read.call_count, again.lost), (4, ((self.e.id(self.e.a), GONE),)))


DEEP = "self.skipTest(" + "-" * 400 + "1)"  # nested deeper than Python's own recursion limit lets a copy of it be made


class FailsClosed(Shown):
    """Reading that fails, on either tree and for whatever reason, says so and counts as not kept; it never raises."""

    def test_a_tree_the_kernel_cannot_read_through_is_said_to_be_undetermined(self):
        e = self.e
        for which, files, base in (("the candidate", {OLD_TEST: e.first_line(e.a, DEEP)}, None),
                                   ("the running Kernel", {}, {OLD_TEST: e.first_line(e.a, DEEP)})):
            with self.subTest(which):
                seen = self.seen(files, base=base)
                self.assertEqual(seen.top[0], f"**Tests kept: could not be determined** - the tests of {which} could not "
                                              f"be listed (reading {OLD_TEST}): RecursionError.")
                self.assertFalse(seen.kept)
                self.assertIn("The automatic approval does not let this through", seen.top[2])

    def test_anything_at_all_that_goes_wrong_is_caught(self):
        from unittest import mock
        kernel_line._COMPARED.clear()  # a comparison made earlier would be given back without reading
        with mock.patch.object(kernel_line._Tests, "inventory", side_effect=MemoryError):
            c = kernel_line.compare_tests(self.base, self.candidate())
        self.assertEqual((c.kept, c.error), (False, "the tests of the running Kernel could not be listed: MemoryError"))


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

    def test_a_candidate_whose_tests_cannot_be_read_waits_for_a_person_and_says_why(self):
        e = Edits()
        deep = "self.skipTest(" + "\\\n".join(["-" * 100] * 4) + "1)"  # within the gate's line width, as deep as DEEP
        self.begin({OLD_TEST: e.first_line(e.a, deep)})
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertIs(a["kernel_line"]["evidence"]["tests_kept"], False)
        text = self.home.sia("kernel-pending").stdout
        self.assertIn("**Tests kept: could not be determined** - the tests of the candidate could not be listed", text)


if __name__ == "__main__":
    unittest.main()
