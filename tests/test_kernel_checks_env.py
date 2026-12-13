"""After approval, what the step "the existing checks on the candidate" can run in its own environment (a throwaway home,
no login, environment variables written from nothing).

a-0353 (2026-12-11): the first candidate to reach this step and run the full checks was refused, with 59 failing, and not one was the candidate's fault:
51 needed "the running Kernel is a git repository", which the copy used for the checks is not; 8 needed the login in
the real home. The old Kernel fails them there too.

Rerun with one command: python3 -m unittest tests.test_kernel_checks_env -v
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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
