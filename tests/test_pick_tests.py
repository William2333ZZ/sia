"""Before the swap, run only the tests related to the change (kernel_line.pick_tests, bin/test --start-within)."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from kernel import kernel_checks, kernel_line

REPO = Path(__file__).resolve().parent.parent
TWO = """from kernel import alpha
import unittest

def helper():
    return alpha.x

class Uses(unittest.TestCase):
    def test_a(self):
        helper()

class Doesnt(unittest.TestCase):
    def test_b(self):
        pass

class Inside(unittest.TestCase):
    def test_c(self):
        from kernel.beta import y
"""


class Pick(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sia-pick-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        files = {"kernel/alpha.py": "x = 1\n", "kernel/beta.py": "y = 1\n", "kernel/lone.py": "",
                 "guard/__main__.py": "", "tests/helper.py": "",
                 "tests/test_two.py": TWO, "tests/test_plain.py": "import unittest\n", "tests/test_lone.py": "", "tests/test_guard.py": "",
                 "tests/test_bare.py": "import kernel.alpha\n", "tests/test_help.py": "from tests.helper import z\n",
                 "tests/added/test_old.py": "from kernel import beta\n"}
        for side in ("old", "new"):
            for rel, text in files.items():
                self.write(side, rel, text)

    def write(self, side, rel, text):
        f = self.tmp / side / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    def pick(self, **changed):
        for rel, text in changed.items():
            self.write("new", rel, text)
        p = kernel_line.pick_tests(self.tmp / "old", self.tmp / "new")
        return [n for n, w in p.suite if w != kernel_line.WHY_RULES], [n for n, _ in p.boxed], p

    def test_nothing_changed_runs_only_the_rules(self):
        suite, boxed, p = self.pick()
        self.assertEqual((suite, boxed), ([], []))
        self.assertEqual(tuple(n for n, _ in p.suite), kernel_line.ALWAYS_TESTS)

    def test_only_the_classes_that_use_the_changed_module(self):
        self.assertEqual(self.pick(**{"kernel/alpha.py": "x = 2\n"})[:2], (["tests.test_bare", "tests.test_two.Uses"], []))

    def test_an_import_inside_a_test_counts_and_installed_added_tests_too(self):
        self.assertEqual(self.pick(**{"kernel/beta.py": "y = 2\n"})[:2], (["tests.test_two.Inside"], ["sia_added_test_old"]))

    def test_same_name_and_helpers(self):
        self.assertEqual(self.pick(**{"kernel/lone.py": "1\n"})[0], ["tests.test_lone"])
        self.assertIn("tests.test_guard", self.pick(**{"guard/__main__.py": "1\n"})[0])
        self.assertIn("tests.test_help", self.pick(**{"tests/helper.py": "z = 1\n"})[0])

    def test_new_and_changed_tests_run_whole_and_first(self):
        suite, boxed, p = self.pick(**{"tests/test_plain.py": "# changed\n", "tests/added/test_mine.py": "", "kernel/alpha.py": "x = 3\n"})
        self.assertEqual(suite[0], "tests.test_plain")
        self.assertEqual((boxed, p.fresh), (["sia_added_test_mine"], ("sia_added_test_mine",)))

    def test_a_test_for_another_system_is_named_not_run(self):
        _, boxed, p = self.pick(**{"tests/added/test_mine.py": 'ONLY_ON = "nowhere"\n'})
        self.assertEqual((boxed, p.elsewhere), ([], ("tests/added/test_mine.py",)))
        self.assertEqual(self.pick(**{"tests/added/test_mine.py": f'ONLY_ON = "{sys.platform}"\n'})[1], ["sia_added_test_mine"])

    def test_a_file_that_cannot_be_read_runs_whole(self):
        self.write("old", "tests/test_bad.py", "def (")
        self.assertIn("tests.test_bad", self.pick(**{"tests/test_bad.py": "def (", "kernel/alpha.py": "x = 2\n"})[0])

    def picked_soon(self, **changed) -> list[str]:
        """pick_tests runs in the Kernel's own process, outside any sandbox: it must come back, whatever the tree holds."""
        import threading
        out = []
        t = threading.Thread(target=lambda: out.append(self.pick(**changed)[0]), daemon=True)
        t.start()
        t.join(20)
        self.assertFalse(t.is_alive(), "pick_tests did not come back")
        return out[0]

    def test_a_test_file_that_is_a_link_is_never_read_through(self):
        # The gate refuses links, but the tests run for the reviewer pick before it: a link to a pipe would hold the
        # Kernel's process for good, one to /dev/zero would fill its memory.
        os.mkfifo(self.tmp / "pipe")
        (self.tmp / "new" / "tests" / "test_link.py").symlink_to(self.tmp / "pipe")
        self.assertNotIn("tests.test_link", self.picked_soon(**{"kernel/alpha.py": "x = 2\n"}))

    def test_a_test_file_too_large_to_read_runs_whole(self):
        big = "import unittest\n" + "#" * (kernel_line.MAX_FILE_BYTES + 1) + "\n"
        self.write("old", "tests/test_big.py", big)
        self.assertIn("tests.test_big", self.picked_soon(**{"tests/test_big.py": big, "kernel/alpha.py": "x = 2\n"}))

    def test_without_the_rule_groups_only_what_the_change_touched_is_picked(self):
        self.write("new", "kernel/alpha.py", "x = 2\n")
        self.write("new", "tests/test_boundaries.py", "# a rule group the change touched\n")
        p = kernel_line.pick_tests(self.tmp / "old", self.tmp / "new", rules=())
        self.assertEqual([n for n, _ in p.suite], ["tests.test_boundaries", "tests.test_bare", "tests.test_two.Uses"])

    def test_every_rule_test_exists(self):
        for name in kernel_line.ALWAYS_TESTS:
            self.assertTrue((REPO / (name.replace(".", "/") + ".py")).is_file(), name)


class SkippedOnTheCandidateOnly(unittest.TestCase):
    def test_it(self):
        row = lambda i, s: {"id": i, "status": s}
        new = [row("a", "ok"), row("b", "skip"), row("c", "skip")]
        self.assertEqual(kernel_checks._newly_skipped([row("b", "skip"), row("c", "ok")], new), ["c"])
        self.assertEqual(kernel_checks._newly_skipped(None, new), ["b", "c"])


class StartWithin(unittest.TestCase):
    def run_(self, seconds):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "rows.json"
            r = subprocess.run([sys.executable, "bin/test", "--start-within", seconds, "--json", str(out),
                                "tests.test_pick_tests.SkippedOnTheCandidateOnly"], cwd=REPO, capture_output=True, text=True)
            return r.returncode, [x["status"] for x in json.loads(out.read_text())]

    def test_groups_not_reached_are_named_and_are_not_failures(self):
        self.assertEqual(self.run_("-1"), (0, ["late"]))
        self.assertEqual(self.run_("60"), (0, ["ok"]))


class Slow(unittest.TestCase):
    """For Unfinished: sleeps as long as SIA_TEST_SLOW says, not at all without it."""

    def test_sleeps(self):
        time.sleep(float(os.environ.get("SIA_TEST_SLOW", "0")))


class Unfinished(unittest.TestCase):
    def run_(self, *flags):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "rows.json"
            r = subprocess.run([sys.executable, "bin/test", "--no-retry", "--timeout", "1", *flags, "--json", str(out),
                                "tests.test_pick_tests.Slow"], cwd=REPO, capture_output=True,
                               env={**os.environ, "SIA_TEST_SLOW": "30"})
            return r.returncode, [(x["id"], x["status"]) for x in json.loads(out.read_text())]

    def test_a_group_stopped_at_its_timeout_is_listed_unfinished_only_when_asked_and_still_fails(self):
        self.assertEqual(self.run_("--unfinished"), (1, [("tests.test_pick_tests.Slow.test_sleeps", "unfinished")]))
        self.assertEqual(self.run_(), (1, []))


class Named(unittest.TestCase):
    """For PickedTestsOnly: each test leaves a mark in the folder SIA_TEST_MARKS names, and nothing without it."""

    def mark(self, name: str) -> None:
        if os.environ.get("SIA_TEST_MARKS"):
            (Path(os.environ["SIA_TEST_MARKS"]) / name).touch()

    def test_one(self):
        self.mark("one")

    def test_two(self):
        self.mark("two")


class PickedTestsOnly(unittest.TestCase):
    def test_naming_one_test_runs_that_test_and_not_the_rest_of_its_class(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "bin/test", "tests.test_pick_tests.Named.test_one"], cwd=REPO,
                               capture_output=True, text=True, env={**os.environ, "SIA_TEST_MARKS": d})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertEqual(os.listdir(d), ["one"])

    def test_a_name_that_no_test_has_is_told_of_and_the_others_run(self):
        """The Kernel's checks give names that a change may have taken away, so it is no failure (kernel_flow)."""
        r = subprocess.run([sys.executable, "bin/test", "tests.test_pick_tests:Named", "tests.test_pick_tests.Named"], cwd=REPO,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("\nNot run, because no test has this name: tests.test_pick_tests:Named\nRan 2 tests in ", r.stdout)


if __name__ == "__main__":
    unittest.main()
