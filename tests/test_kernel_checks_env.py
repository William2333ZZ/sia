"""After approval, what the step "the existing checks on the candidate" can run in its own environment (a throwaway home,
no login, environment variables written from nothing).

a-0353 (2026-12-11): the first candidate to reach this step and run the full checks was refused, with 59 failing, and not one was the candidate's fault:
51 needed "the running Kernel is a git repository", which the copy used for the checks is not; 8 needed the login in
the real home. The old Kernel fails them there too.

Rerun with one command: python3 -m unittest tests.test_kernel_checks_env -v
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import kernel_box, kernel_checks, kernel_gate
from tests.test_kernel_flow import GIT, Case, make_repo
from tests.test_parallel import REPO

PROBE = "tests/test_env_probe.py"
PROBE_TEXT = '''import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Probe(unittest.TestCase):
    def test_the_kernel_under_test_is_a_git_repository(self):
        r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_needs_the_real_home(self):
        self.assertTrue((Path.home() / ".sia-probe-real-home").exists())

    def test_what_the_candidate_can_break(self):
        from kernel import query
        self.assertTrue(callable(query.versions))
'''


def row(i: str, status: str) -> dict:
    return {"id": i, "status": status}


class OnlyWhatTheCandidateBroke(unittest.TestCase):
    def test_a_failure_the_old_kernel_also_has_here_is_set_aside_and_named(self):
        old = [row("a", "ok"), row("b", "fail"), row("c", "error"), row("d", "skip")]
        new = [row("a", "ok"), row("b", "fail"), row("c", "fail"), row("d", "skip")]
        self.assertEqual(kernel_checks._broken_by_candidate(old, new), ([], ["b", "c"]))

    def test_a_failure_only_the_candidate_has_counts(self):
        old = [row("a", "ok"), row("b", "fail")]
        new = [row("a", "fail"), row("b", "fail")]
        self.assertEqual(kernel_checks._broken_by_candidate(old, new), (["a"], ["b"]))

    def test_without_a_baseline_every_failure_counts(self):
        self.assertEqual(kernel_checks._broken_by_candidate(None, [row("a", "fail")]), (["a"], []))


class EmptyCandidate(unittest.TestCase):
    """This repository, handed in unchanged, passes the Kernel's own checks after approval: the rule tests mean the
    same in the check environment as here. a-0581 (2026-12-13): every candidate was refused because the copy the
    existing checks run in holds back tests/added/*.py, and tests.test_language then read two rows as files gone."""

    def test_an_empty_candidate_passes_the_checks_before_the_swap(self):
        work = Path(tempfile.mkdtemp(prefix="sia-empty-candidate-"))
        self.addCleanup(kernel_box.remove, work)
        tree = work / "tree"
        kernel_box.copy(REPO, tree)
        events: list[tuple[str, dict]] = []
        k = SimpleNamespace(home=work / "home", runs_dir=work / "runs", stop_requested=lambda: False,
                            record=SimpleNamespace(event=lambda name, _id, **kw: events.append((name, kw))))
        a = {"id": "a-0001", "workspace": str(work / "a-0001"), "kernel_line": {}}
        ending, reason, _ = kernel_checks.checks(k, a, tree, tree, kernel_gate.Settings(), lambda: 3600.0)
        self.assertEqual((ending, reason), ("finished", ""), f"logs: {k.runs_dir / 'a-0001'}")
        self.assertEqual([kw for name, kw in events if name == "kernel_checks_not_runnable_here"], [])


HEAD = "import os\nimport unittest\n\n\n"


def case(name: str, up: str = "", body: str = "pass") -> str:
    """A test class with one test, and with up a setUpClass that runs it."""
    fixture = f"    @classmethod\n    def setUpClass(cls):\n        {up}\n\n" if up else ""
    return f"class {name}(unittest.TestCase):\n{fixture}    def test_one(self):\n        {body}\n"


def made(name: str, up: str = "pass") -> str:
    """The same with a test that is made while the module loads: no reading of the file shows it."""
    return case(name, up).replace("    def test_one(self):\n        pass\n", f"\nsetattr({name}, 'test_made', lambda self: None)\n")


class EveryTestAskedForGivesAResult(unittest.TestCase):
    """bin/test writes no result for a test whose class, module or process broke, and does not name a module that does
    not import. Such a test counts as not passed, unless the old Kernel gives no result for it here either. Before,
    one other test that cannot run here was enough for the bad exit code to be forgiven, and the Kernel was installed.

    The real bin/test on two copies of this repository; only the round trip is left out."""
    BLOCKED = {"tests/test_zz_blocked.py": HEAD + case("Zz", body="self.fail('no login here')")}  # on both Kernels

    def checked(self, old: dict, new: dict, names: tuple, run=None) -> tuple[str, dict]:
        """(why the candidate is refused, "" when it goes on; what the Run keeps about the Kernel Line)."""
        work = Path(tempfile.mkdtemp(prefix="sia-no-result-")).resolve()
        self.addCleanup(kernel_box.remove, work)
        for name, files in (("base", old), ("cand", {**old, **new})):
            kernel_box.copy(REPO, work / name)
            for rel, text in files.items():
                (work / name / rel).write_text(text)
        k = SimpleNamespace(home=work / "home", runs_dir=work / "runs", stop_requested=lambda: False,
                            record=SimpleNamespace(event=lambda *a, **kw: None))
        a = {"id": "a-0001", "workspace": str(work / "a-0001"), "kernel_line": {}}
        real = kernel_box.run

        def no_round_trip(k_, command, *rest):
            return ("finished", 0, 0) if "kernel.roundtrip_check" in command else (run or real)(k_, command, *rest)
        with mock.patch.object(kernel_box, "run", no_round_trip):
            ending, why, _ = kernel_checks.checks(k, a, work / "base", work / "cand",
                                                  kernel_gate.Settings(suite_names=names), lambda: 3600.0)
        self.assertEqual(ending, "finished")
        return why, a["kernel_line"]

    def test_what_breaks_a_test_before_it_gives_a_result_on_the_candidate_only_is_refused(self):
        good = {f"tests/test_zz_{x}.py": HEAD + case("Zz") for x in ("class", "module", "import", "crash")}
        broken = {"tests/test_zz_class.py": HEAD + case("Zz", up="raise ValueError('records is broken')"),
                  "tests/test_zz_module.py": HEAD + "def setUpModule():\n    raise ValueError('x')\n\n\n" + case("Zz"),
                  "tests/test_zz_import.py": "import no_such_module\n" + HEAD + case("Zz"),
                  "tests/test_zz_crash.py": HEAD + case("Zz", body="os._exit(3)"),
                  # and one the old Kernel does not have, so it is no witness that it cannot run here
                  "tests/test_zz_added.py": HEAD + case("Zz", up="raise ValueError('x')")}
        why, _ = self.checked({**self.BLOCKED, **good}, broken, ("tests.test_zz_blocked", *(f"tests.{Path(r).stem}" for r in broken)))
        self.assertIn("gave no result", why)
        for rel in broken:
            self.assertIn(f"tests.{Path(rel).stem}.Zz.test_one", why)

    def test_a_module_that_does_not_import_is_refused_with_nothing_else_wrong(self):
        why, _ = self.checked({"tests/test_zz_a.py": HEAD + case("Zz"), "tests/test_zz_b.py": HEAD + case("Zz")},
                              {"tests/test_zz_a.py": "import no_such_module\n" + HEAD + case("Zz")},
                              ("tests.test_zz_a", "tests.test_zz_b"))
        self.assertIn("tests.test_zz_a.Zz.test_one", why)

    def test_a_test_the_old_kernel_fails_here_must_still_give_a_result(self):
        why, _ = self.checked({**self.BLOCKED, "tests/test_zz_b.py": HEAD + case("Zz")},
                              {"tests/test_zz_blocked.py": HEAD + case("Zz", up="raise ValueError('x')")},
                              ("tests.test_zz_blocked", "tests.test_zz_b"))
        self.assertIn("tests.test_zz_blocked.Zz.test_one", why)

    GOOD = {"tests/test_zz_b.py": HEAD + case("Zz")}
    # On both Kernels alike, no result: bin/test ends with exit code 1 for the first two and 0 for the last.
    NO_RESULT = {"tests/test_zz_class.py": HEAD + case("Zz", up="raise ValueError('no login here')"),
                 "tests/test_zz_skip.py": HEAD + case("Zz", up="raise unittest.SkipTest('no login here')"),
                 "tests/test_zz_import.py": "import no_such_module\n" + HEAD + case("Zz")}

    def test_what_gives_no_result_on_the_old_kernel_either_is_named_where_the_exit_code_never_stopped_it(self):
        imports = {"tests/test_zz_import.py": self.NO_RESULT["tests/test_zz_import.py"]}
        for these in ({**self.BLOCKED, **self.NO_RESULT}, imports):  # a test that cannot run here explains the exit code; exit code 0
            why, line = self.checked({**self.GOOD, **these}, {}, ("tests.test_zz_b", *(f"tests.{Path(r).stem}" for r in these)))
            self.assertEqual(why, "")
            self.assertEqual(line["not_runnable_here"], sorted(f"tests.{Path(r).stem}.Zz.test_one" for r in these))

    def test_tests_no_reading_of_the_files_shows_are_missed_too(self):
        loaded = HEAD + ("class Made(unittest.TestCase):\n    def runTest(self):\n        pass\n\n\n"
                         "def load_tests(loader, tests, pattern):\n    return unittest.TestSuite([Made()])\n")
        old = {"tests/test_zz_made.py": HEAD + made("Zz"), "tests/test_zz_load.py": loaded, "tests/test_zz_up.py": HEAD + made("Zz")}
        new = {**{rel: "import no_such_module\n" + old[rel] for rel in ("tests/test_zz_made.py", "tests/test_zz_load.py")},
               "tests/test_zz_up.py": HEAD + made("Zz", up="raise ValueError('x')"),
               "tests/test_zz_new.py": "import no_such_module\n" + HEAD + made("Zz")}
        why, _ = self.checked({**self.BLOCKED, **old}, new, ("tests.test_zz_blocked", *(f"tests.{Path(r).stem}" for r in new)))
        for test in ("tests.test_zz_made.Zz.test_made", "tests.test_zz_load.Made.runTest", "tests.test_zz_up.Zz.test_made", "tests.test_zz_new"):
            self.assertIn(test, why)

    def test_a_name_nothing_comes_of_stops_nothing_when_no_test_was_missed(self):
        """A module that does not import on either Kernel, a class that is no test, and a module whose tests the
        candidate took out, which tests_kept tells the approver."""
        old = {"tests/test_zz_made.py": "import no_such_module\n" + HEAD + made("Zz"),
               "tests/test_zz_help.py": HEAD + "class Helper:\n    pass\n\n\n" + case("Other"), "tests/test_zz_out.py": HEAD + case("Zz")}
        why, line = self.checked({**self.GOOD, **old}, {"tests/test_zz_out.py": HEAD},
                                 ("tests.test_zz_b", "tests.test_zz_made", "tests.test_zz_help.Helper", "tests.test_zz_out"))
        self.assertEqual((why, line["not_runnable_here"]), ("", ["tests.test_zz_made"]))

    def test_a_new_test_refused_for_giving_no_result_says_what_to_write_instead(self):
        new = HEAD + "import sys\n\nif sys.platform == 'no such system':\n    class There(unittest.TestCase):\n        def test_one(self):\n            pass\n"
        why, _ = self.checked(self.GOOD, {"tests/test_zz_new.py": new}, ("tests.test_zz_b", "tests.test_zz_new"))
        self.assertIn("tests.test_zz_new.There.test_one", why)
        for told in ("in tests/added/", "ONLY_ON", "inside another class"):
            self.assertIn(told, why)

    def test_a_bad_exit_code_no_failed_test_explains_is_refused_whatever_the_old_kernel_does(self):
        for rel in ("tests/test_zz_class.py", "tests/test_zz_skip.py"):
            with self.subTest(rel):
                why, _ = self.checked({**self.GOOD, rel: self.NO_RESULT[rel]}, {}, ("tests.test_zz_b", f"tests.{Path(rel).stem}"))
                self.assertIn("did not finish normally", why)

    def test_a_failed_test_is_compared_without_the_tests_that_gave_no_result(self):
        """On the old Kernel Aa's fixture breaks and leaves BUSY behind, which fails Bb there, but only when both are run."""
        def module(body: str) -> dict:
            return {"tests/test_zz_two.py": HEAD + "BUSY = []\n\n\ndef setUpModule():\n    pass\n\n\n"
                    + case("Aa", up="BUSY.append(1); raise ValueError('x')") + "\n\n" + case("Bb", body=body)}
        why, _ = self.checked({**self.GOOD, **module("self.assertFalse(BUSY)")}, module("self.fail('broken')"),
                              ("tests.test_zz_b", "tests.test_zz_two"))
        self.assertIn("tests.test_zz_two.Bb.test_one", why)

    def test_what_the_time_budget_or_suite_names_leave_out_is_not_missing(self):
        def run(k_, command, cwd, log, *rest):
            out = Path(command[command.index("--json") + 1])
            out.write_text(json.dumps([{"id": "tests.test_zz_b.Zz.test_one", "status": "ok"},
                                       {"id": "tests.test_zz_late.Zz.test_one", "status": "late"}]))
            log.write_text("")
            return "finished", 0, 0
        files = {f"tests/test_zz_{x}.py": HEAD + case("Zz") for x in ("b", "late", "not_named")}
        why, line = self.checked(files, {}, ("tests.test_zz_b", "tests.test_zz_late"), run)
        self.assertEqual((why, line["not_reached"], line["not_runnable_here"]), ("", ["tests.test_zz_late.Zz.test_one"], []))


class InTheCheckEnvironment(Case):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        (cls.repo / PROBE).write_text(PROBE_TEXT, encoding="utf-8")
        subprocess.run([*GIT, "-C", str(cls.repo), "add", "-A"], check=True)
        subprocess.run([*GIT, "-C", str(cls.repo), "commit", "-q", "-m", "probe"], check=True)
        subprocess.run([*GIT, "-C", str(cls.repo), "tag", "-f", "k1"], check=True, capture_output=True)

    def approve(self) -> dict:
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        return self.run_()

    def test_what_cannot_run_there_is_set_aside_and_said_and_the_candidate_is_installed(self):
        query = (REPO / "kernel" / "query.py").read_text() + "\n# one more line of notes\n"
        self.start({"kernel/query.py": query}, line={"suite_names": ["tests.test_env_probe"]})
        a = self.approve()
        self.assertEqual(a["status"], "succeeded", a["reason"])
        e, = self.home.events("kernel_checks_not_runnable_here")
        self.assertEqual(e["tests"], ["tests.test_env_probe.Probe.test_needs_the_real_home"])  # the git one can run
        self.assertIn("1 of the existing checks", a["reason"])
        self.assertIn("fail on the old Kernel too", a["reason"])

    def test_what_the_candidate_breaks_is_still_refused(self):
        query = (REPO / "kernel" / "query.py").read_text() + "\n\nversions = None\n"
        self.start({"kernel/query.py": query}, line={"suite_names": ["tests.test_env_probe"]})
        a = self.approve()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("test_what_the_candidate_can_break", a["reason"])
        self.assertNotIn("test_needs_the_real_home", a["reason"].split("not counted")[0])


if __name__ == "__main__":
    unittest.main()
