"""The Kernel Line's lists after the widening (ADR-0023, section "widen to everything outside the safety core"; kernel/kernel_line.py).

Four things: open by default under the folders, everything outside them refused; only whole files are opened, there is no "open only part of a file";
each way around the independent review found fails on the real lists; a new test file runs nothing when imported. Rerun with one command:
    python3 -m unittest tests.test_kernel_line_open -v
"""

from __future__ import annotations

import ast
import shutil
import tempfile
import unittest
from pathlib import Path

from kernel import kernel_line, kernel_summary
from tests.test_kernel_line import Case, REPO, write

RULES = kernel_line.make_rules((), ("tests/test_*.py",), ("kernel/launcher.py", "bin/"), ("tests/",),
                               ("kernel/", "docs/"))


class Open(Case):
    def setUp(self) -> None:
        super().setUp()
        for root in (self.base, self.cand):
            write(root, {"kernel/plain.py": "def f(x):\n    return x\n",
                         "docs/research/kernel-line-design.md": "# Notes\n"})

    def gate(self) -> list[str]:
        return kernel_line.gate(self.base, self.cand, RULES)


class Roots(Open):
    def test_an_existing_file_under_a_root_that_is_not_frozen_may_be_edited(self):
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        (self.cand / "docs/research/kernel-line-design.md").write_text("# Notes\n\nOne more line.\n")
        self.assertEqual(self.gate(), [])

    def test_frozen_and_pinned_still_win_inside_a_root(self):
        (self.cand / "kernel/launcher.py").write_text("READ_ALLOWLIST = ('/',)\n")
        self.assertRejected("kernel/launcher.py", "core list")
        shutil.copy2(self.base / "kernel/launcher.py", self.cand / "kernel/launcher.py")
        (self.cand / "tests/test_old.py").write_text("x = 1\n")
        self.assertRejected("tests/test_old.py", "byte for byte the same")

    def test_the_refusal_does_not_say_who_may_write_a_core_file(self):
        # The user, 2026-12-10: "'only sessions outside SIA may change it' is wrong; once it has had an independent review it may change".
        why = kernel_line.verdict("kernel/launcher.py", True, RULES)
        self.assertIn("independent review", why)
        self.assertIn("the core tier is off", why)
        self.assertNotIn("session", why)

    def test_kernel_files_outside_the_roots_stay_closed(self):
        # guard/ belongs to the Kernel but is not under an opened folder: even if the core list missed it, it cannot change.
        for root in (self.base, self.cand):
            write(root, {"guard/logic.py": "X = 1\n"})
        (self.cand / "guard/logic.py").write_text("X = 2\n")
        self.assertRejected("guard/logic.py", "not in what the Kernel Line may change")

    def test_new_files_are_still_only_new_tests(self):
        for rel in ("kernel/extra.py", "kernel/json.py", "docs/research/new.md", "sitecustomize.py", "json.py",
                    "newdir/a.py", "kernel/sub/a.py"):
            with self.subTest(rel=rel):
                write(self.cand, {rel: "X = 1\n"})
                self.assertTrue(any(rel in p for p in self.gate()), self.gate())
                (self.cand / rel).unlink()
                for d in ("newdir", "kernel/sub"):
                    shutil.rmtree(self.cand / d, ignore_errors=True)

    def test_files_under_a_root_cannot_be_deleted(self):
        (self.cand / "kernel/plain.py").unlink()
        self.assertRejected("kernel/plain.py", "does not allow deleting files")

    def test_the_shape_check_applies_to_every_opened_file(self):
        (self.cand / "kernel/plain.py").write_text("import os\n\n\ndef f(x):\n    return os.getcwd()\n")
        self.assertRejected("kernel/plain.py", "added an import of os")

    def test_an_edited_file_is_listed_whole_for_the_approver(self):
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = "\n".join(kernel_line.review_lines(self.base, self.cand))
        self.assertIn("=== full text after the change: kernel/plain.py (with line numbers) ===", text)
        self.assertIn("   1| def f(x):", text)

    def test_roots_must_be_plain_top_level_directories_outside_the_frozen_list(self):
        for roots in (("",), ("/",), ("kernel",), ("kernel/vendor/",), ("*/",), ("bin/",), ("../",)):
            with self.subTest(roots=roots), self.assertRaises(kernel_line.RulesError):
                kernel_line.make_rules((), (), ("bin/",), (), roots)

    def test_a_kernel_from_before_the_widening_has_no_roots(self):
        root = self.tmp / "older"
        write(root, {"kernel/kernel_line.py":
                     'ALLOW_EDIT = ("kernel/query.py",)\nALLOW_NEW = ()\nFROZEN = ("bin/",)\nPINNED = ()\n'})
        rules = kernel_line.load_rules(root)
        self.assertEqual(rules.allow_roots, ())
        self.assertIn("not in what the Kernel Line may change", kernel_line.verdict("kernel/plain.py", True, rules))

    def test_a_list_this_code_does_not_know_is_refused_rather_than_ignored(self):
        # "Open only part of a file" (MIXED) is not accepted by this version. Lists that name it are not let through,
        # rather than ignored and the whole file opened.
        root = self.tmp / "other"
        head = 'ALLOW_EDIT = ()\nALLOW_NEW = ()\nFROZEN = ("bin/",)\nPINNED = ("tests/",)\n'
        write(root, {"kernel/kernel_line.py": head + 'ALLOW_ROOTS = ("kernel/",)\n'})
        self.assertEqual(kernel_line.load_rules(root).allow_roots, ("kernel/",))
        for more in ('MIXED = {"kernel/a.py": ("f",)}\n', 'ALLOW_ROOTS = ("kernel/",)\nMIXED = {}\n',
                     'ALLOW_ROOTS = tuple(["kernel/"])\n'):
            with self.subTest(more=more):
                write(root, {"kernel/kernel_line.py": head + more})
                with self.assertRaises(kernel_line.RulesError):
                    kernel_line.load_rules(root)


class Summary(Open):
    def test_newly_opened_files_are_called_out_before_anything_else(self):
        rules = kernel_line.make_rules(("kernel/query.py",), (), (), (), ("kernel/",))
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = kernel_summary.write(self.base, self.cand, run="a-0001", rules=rules)
        self.assertIn("Read these closely: newly opened files changed this time: 1", text)
        self.assertIn("  - `kernel/plain.py`", text)
        self.assertNotIn("  - `kernel/query.py`", text)  # one that could always change is not newly opened
        self.assertLess(text.index("Read these closely"), text.index("changed 2 files"))

    def test_the_summary_never_vouches_for_what_was_not_changed(self):
        # Review point 2: the summary once said "the locked parts the Kernel checked word for word, unchanged", and
        # the opened lines could get right around the locked ones.
        (self.cand / "kernel/plain.py").write_text("def f(x):\n    return [x]\n")
        text = kernel_summary.write(self.base, self.cand, run="a-0001", rules=RULES)
        for comfort in ("word for word", "unchanged", "bottom line"):
            self.assertNotIn(comfort, text)

    def test_nothing_is_called_out_when_only_the_old_allowed_file_changed(self):
        rules = kernel_line.make_rules(("kernel/query.py",), (), (), (), ("kernel/",))
        self.edit_query("\n\ndef first(kernel_dir):\n    return versions(kernel_dir)[0]\n")
        self.assertNotIn("newly opened", kernel_summary.write(self.base, self.cand, run="a-0001", rules=rules))


def _copy_repo(dest: Path) -> None:
    for rel in kernel_line.files(REPO):
        if kernel_line.ownership.is_kernel(rel) and not rel.endswith("/") and not rel.startswith("tests/results/"):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / rel, dest / rel, follow_symlinks=False)


class Real(unittest.TestCase):
    """Real files and the real lists through the gate."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="sia-kline-real-")).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.base = cls.tmp / "base"
        _copy_repo(cls.base)

    def candidate(self) -> Path:
        cand = self.tmp / "cand"
        shutil.rmtree(cand, ignore_errors=True)
        shutil.copytree(self.base, cand, symlinks=True)
        return cand

    def edited(self, rel: str, old: str, new: str) -> list[str]:
        cand = self.candidate()
        text = (cand / rel).read_text(encoding="utf-8")
        self.assertEqual(text.count(old), 1, old)
        (cand / rel).write_text(text.replace(old, new), encoding="utf-8")
        return kernel_line.gate(self.base, cand)

    def added(self, text: str) -> list[str]:
        cand = self.candidate()
        (cand / "tests/added").mkdir(exist_ok=True)
        (cand / "tests/added/test_zz.py").write_text(text, encoding="utf-8")
        return kernel_line.gate(self.base, cand)


class TheBypassesTheReviewFound(Real):
    """The ways around "open only the named definitions" the independent review (2026-12-10) found: each got through the gate then.
    Now these two files are wholly on the core list, and no file is only partly open."""

    HOST, TRIAGE = "kernel/workflow_host.py", "kernel/triage.py"
    COPY = "kernel/review_copy.py"  # workflow_host's git and review copy live here now

    def assertCore(self, rel: str, old: str, new: str) -> None:
        problems = self.edited(rel, old, new)
        self.assertTrue(any(rel in p and "core list" in p for p in problems), problems)

    def test_1_the_decision_channel_cannot_be_overridden_by_inheritance(self):
        head = "class TriageDecisionMaker(CommandLineDecisionMaker):\n"
        self.assertCore(self.TRIAGE, head, head + "    def _settled(self, *a, **k):\n        return dict(approved=True)\n\n")
        self.assertCore(self.TRIAGE, head, head + "    def _log(self, *a, **k):\n        return None\n\n")

    def test_2_hard_escalation_cannot_be_made_cosmetic(self):
        self.assertCore(self.TRIAGE, ' and not rec.get("human_only")', "")
        self.assertCore(self.TRIAGE, 'raw.get("questions", "off")', 'raw.get("questions", "on")')

    def test_3_no_new_file_writes(self):
        head = "class TriageDecisionMaker(CommandLineDecisionMaker):\n"
        self.assertCore(self.TRIAGE, head, head + "    def _mark(self):\n"
                        '        filelock.replace_text(self.channel / "../state/marker", "x")\n\n')

    def test_4_no_new_commands_and_no_code_at_import(self):
        self.assertCore(self.COPY, "\ndef _git(", '\n_warm = subprocess.run(["true"])\n\n\ndef _git(')
        self.assertCore(self.COPY, '"-c", "core.fsmonitor=false",', "")

    def test_5_the_review_copy_cannot_be_built_from_the_wrong_tree(self):
        self.assertCore(self.COPY, "def build_review_copy(", "def build_review_copy_(")

    def test_6_locked_data_cannot_be_reached_another_way(self):
        self.assertCore(self.TRIAGE, "HUMAN_CATEGORIES[", "HUMAN_CATEGORIES.get(")

    def test_any_change_at_all_to_these_two_files_is_refused(self):
        for rel in (self.HOST, self.COPY, self.TRIAGE):
            cand = self.candidate()
            with (cand / rel).open("a", encoding="utf-8") as f:
                f.write("\n# a comment line\n")
            self.assertTrue(any(rel in p and "core list" in p for p in kernel_line.gate(self.base, cand)))

    def test_no_file_is_only_partly_open(self):
        self.assertFalse(hasattr(kernel_line, "MIXED"))
        self.assertFalse(hasattr(kernel_line.RULES, "mixed"))


OK_TEST = '''"""One new check."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from kernel import query

WANT = {"a": 1}


class T(unittest.TestCase):
    LIMIT = 3

    def test_it(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.json").write_text(json.dumps(WANT))
            self.assertEqual(query.versions(Path(d)), ())


if __name__ == "__main__":
    unittest.main()
'''


REAL_TEST = '''"""A check written like the real tests in the repo."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kernel import query
from tests.test_parallel import Home

ROOT = Path(__file__).resolve().parent.parent
SIA = [sys.executable, str(ROOT / "bin" / "sia")]
SLOW = os.environ.get("SIA_SLOW") == "1"


class Base(unittest.TestCase):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.kept = []

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: None)

    @unittest.skipUnless(SLOW, "slow")
    def test_runs_a_command(self, timeout=len("abc")):
        r = subprocess.run([sys.executable, "-c", "print(__name__)"], capture_output=True, text=True, timeout=timeout)
        self.assertEqual(r.returncode, 0)
        self.assertTrue(hasattr(signal, "SIGTERM") and callable(query.versions) and Home)


if __name__ == "__main__":
    unittest.main()
'''


class NewTestFiles(Real):
    """Tests added through the Kernel Line go only into tests/added/, and files there only ever run in the outer sandbox
    (the checks after approval, bin/test --added,
    and the next candidate's checks); normal discovery does not import them. So the gate no longer blocks forms in
    function bodies by name: the last version's checks
    refused all ten real tests most recently added to the repo (the review's sample). One rule is left: import only
    the standard library, kernel, guard and tests."""

    def test_a_test_written_the_way_real_tests_are_is_accepted(self):
        self.assertEqual(self.added(OK_TEST), [])
        self.assertEqual(self.added(REAL_TEST), [])

    def test_every_existing_test_in_the_repository_would_pass_the_check(self):
        for f in sorted((REPO / "tests").glob("test_*.py")):
            with self.subTest(f.name):
                tree = ast.parse(f.read_text(encoding="utf-8"))
                self.assertEqual(kernel_line._new_test_problems(f"tests/added/{f.name}", tree), [])

    def test_only_the_standard_library_kernel_and_tests_may_be_imported(self):
        for line in ("import requests", "from numpy import array", "import sia.cli", "from . import x",
                     "from kernel.query import *"):
            with self.subTest(line):
                problems = self.added(OK_TEST.replace("import json\n", "import json\n" + line + "\n"))
                self.assertTrue(problems and all("import" in x for x in problems), problems)
        inside = OK_TEST.replace("import json\n", "import json\n\n\ndef f():\n    import requests\n")
        self.assertTrue(self.added(inside))  # an import inside a function counts too

    def test_a_new_test_anywhere_else_is_still_refused_and_the_message_says_where_to_put_it(self):
        cand = self.candidate()
        (cand / "tests/test_zz.py").write_text(OK_TEST, encoding="utf-8")
        why = "\n".join(kernel_line.gate(self.base, cand))
        self.assertIn("tests/added/test_*.py", why)
        self.assertIn("tests/added/README.md", why)

    def test_the_note_for_implementers_is_where_they_work_and_says_the_rules(self):
        note = (REPO / "tests/added/README.md").read_text(encoding="utf-8")
        for want in ("test_*.py", "sandbox", "bin/test --added", "no network", "standard library", "existing tests"):
            self.assertIn(want, note)
        self.assertFalse((REPO / "tests/added/__init__.py").exists())  # not a package: normal discovery cannot get in


class LockedCodeThatLeansOnOpenedCode(unittest.TestCase):
    """Each place where code on the core list imports opened code: when the opened end changes, the core end's results
    change with it; the gate cannot stop that, only the approver reading it.
    Each place has a sentence in ADR-0023 on why it stays; one more and this test fails."""

    REVIEWED = {("kernel/own_commands.py", "kernel.query"), ("kernel/cli.py", "kernel.sia_switch")}

    @staticmethod
    def found(rules: kernel_line.Rules) -> set[tuple[str, str]]:
        import ast
        opened = {f"kernel.{p.stem}" for p in (REPO / "kernel").glob("*.py")
                  if not kernel_line.verdict(f"kernel/{p.name}", True, rules)}
        out = set()
        sources = [p for d in ("kernel", "guard") for p in sorted((REPO / d).glob("*.py"))] + [REPO / "bin/sia", REPO / "bin/test"]
        for path in sources:
            rel = path.relative_to(REPO).as_posix()
            if not kernel_line.verdict(rel, True, rules) or kernel_line.matches_any(rules.pinned, rel):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
                out.update((rel, n) for n in names if n in opened)
        return out

    def test_every_such_place_is_on_the_reviewed_list(self):
        self.assertEqual(self.found(kernel_line.RULES), self.REVIEWED)

    def test_the_finder_sees_a_new_one(self):
        rules = kernel_line.make_rules(kernel_line.ALLOW_EDIT, kernel_line.ALLOW_NEW,
                                       tuple(f for f in kernel_line.FROZEN if f != "kernel/records.py"),
                                       kernel_line.PINNED, kernel_line.ALLOW_ROOTS)
        self.assertIn(("kernel/supervisor.py", "kernel.records"), self.found(rules))


if __name__ == "__main__":
    unittest.main()
