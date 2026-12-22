"""Which checks a Kernel change gets, and how each ended for one candidate, as the person who approves it reads them
(#1071; the lists are candidate_checks.ORDINARY and kernel_checks.KERNEL, the record is the Run's own).

A fake agent and a fake GitHub, in throwaway homes. Rerun with one command:
    python3 -m unittest tests.test_check_record -v
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from kernel import (candidate_checks, kernel_approval, kernel_box, kernel_checks, kernel_flow, kernel_gate, kernel_line,
                    roundtrip_check)
from tests.test_kernel_flow import ADDED, GIT, QUICK, Case
from tests.test_kernel_tests_kept import OLD_TEST, Edits
from tests.test_parallel import REPO

ORDINARY = {"ownership", "structure", "own_tests", "self_change"}
OWN = {c.name: c for c in kernel_checks.KERNEL if c.name in ORDINARY}
# The tests that do two ordinary checks on a Kernel change, beside the small part the other flow tests run.
SUITE = [*QUICK, *(c.test for c in OWN.values() if c.test)]
TIMES = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S* to \d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\S*"


class TheTwoLists(unittest.TestCase):
    def test_every_ordinary_check_is_in_the_kernel_list_and_leaving_any_one_out_is_found(self):
        self.assertEqual({c.name for c in candidate_checks.ORDINARY}, ORDINARY)
        self.assertEqual(kernel_checks.lacking(kernel_checks.KERNEL), [])
        for name in sorted(ORDINARY):
            without = tuple(c for c in kernel_checks.KERNEL if c.name != name)
            self.assertEqual(kernel_checks.lacking(without), [name])

    def test_a_check_that_is_not_in_the_list_cannot_be_recorded(self):
        with self.assertRaises(ValueError):
            kernel_checks.begin({"id": "a-0001", "kernel_line": {}}, "a_check_nobody_listed")

    def test_all_the_evidence_an_approval_asks_of_a_candidate_is_in_the_kernel_list(self):
        # "guard" is about the home, not the candidate
        self.assertEqual(set(kernel_approval.REQUIRED_EVIDENCE) - {c.name for c in kernel_checks.KERNEL}, {"guard"})


class TheKernelCheckReallyDoesTheOrdinaryOne(unittest.TestCase):
    """Each ordinary check, broken in a candidate, is stopped by the Kernel check its entry names. Take that step out
    of the Kernel Line and the test for it fails here."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sia-counterpart-")).resolve()
        self.addCleanup(kernel_box.remove, self.tmp)
        self.cand = self.tmp / "cand"
        kernel_box.copy(REPO, self.cand)

    def result_of(self, name: str) -> str:
        """The named test's result on the candidate, run by the name the Kernel picks before every swap."""
        test = OWN[name].test
        self.assertEqual(OWN[name].inside, "old_tests")
        self.assertIn(test.rsplit(".", 2)[0], [n for n, _ in kernel_line.pick_tests(REPO, REPO).suite])
        out = self.tmp / "rows.json"
        subprocess.run([sys.executable, "bin/test", "--no-retry", "--json", str(out), test], cwd=self.cand,
                       capture_output=True, timeout=300)
        row, = json.loads(out.read_text())
        self.assertEqual(row["id"], test)
        return row["status"]

    def test_ownership_is_the_gates(self):
        self.assertEqual(OWN["ownership"].inside, "gate")
        (self.cand / "sia" / "extra.py").write_text("X = 1\n")
        for scope_all in (False, True):
            problems = kernel_line.gate(REPO, self.cand, scope_all=scope_all)
            self.assertIn("belongs to SIA's own part", "; ".join(problems))

    def test_structure_is_a_test_that_always_runs(self):
        self.assertEqual(self.result_of("structure"), "ok")
        (self.cand / "sia" / "extra.py").write_text("from kernel import runs\n")
        self.assertEqual(self.result_of("structure"), "FAIL")

    def test_own_tests_are_run_by_a_test_that_always_runs(self):
        self.assertEqual(self.result_of("own_tests"), "ok")
        (self.cand / "sia" / "tests" / "test_extra.py").write_text(
            "import unittest\n\n\nclass Extra(unittest.TestCase):\n    def test_extra(self):\n        self.fail()\n")
        self.assertEqual(self.result_of("own_tests"), "FAIL")

    def test_self_change_is_done_in_the_candidates_run_of_the_round_trip(self):
        self.assertEqual(OWN["self_change"].inside, "roundtrip")
        f = self.cand / "kernel" / "self_check.py"
        f.write_text(f.read_text() + "\n\ndef verify(kernel, a):\n    return 'it can no longer change itself'\n")
        problems = "; ".join(roundtrip_check.check(REPO, self.cand))
        self.assertIn("step 2", problems)  # it runs, and does not install
        self.assertIn("should be version 3, but it is version 2", problems)


class NoResultIsNotAPass(unittest.TestCase):
    def shown(self, a: dict) -> dict[str, str]:
        return dict(re.findall(r"^- (\w+): (.*)", kernel_checks.record_text(a, ended=False), re.M))

    def test_a_remote_check_let_through_without_a_result(self):
        raw = {"remote_checks": {"far": {"required_for": ["kernel-line"], "unreachable": "allow"}}}  # and nothing else: written wrong
        k = SimpleNamespace(config=SimpleNamespace(raw=lambda: raw), runs=SimpleNamespace(save=lambda a: None))
        a = {"id": "a-0001", "kernel_line": {"fingerprint": "f" * 64}}
        self.assertIsNone(kernel_flow._remote_gate(k, a, Path("/x")))  # the config lets it through, as before
        self.assertRegex(self.shown(a)["remote"], rf"^not runnable here \({TIMES}\): far: ")
        raw["remote_checks"] = {}
        self.assertIsNone(kernel_flow._remote_gate(k, a, Path("/x")))
        self.assertIn("not run", self.shown(a)["remote"])

    def test_checks_stopped_part_way(self):
        work = Path(tempfile.mkdtemp(prefix="sia-stopped-checks-")).resolve()
        self.addCleanup(kernel_box.remove, work)
        k = SimpleNamespace(home=work / "home", runs_dir=work / "runs", stop_requested=lambda: True,
                            record=SimpleNamespace(event=lambda *a, **kw: None))
        a = {"id": "a-0001", "workspace": str(work / "a-0001"), "kernel_line": {"fingerprint": "f" * 64}}
        ending = kernel_checks.checks(k, a, REPO, REPO, kernel_gate.Settings(), lambda: 3600.0)[0]
        self.assertEqual(ending, "stopped")
        self.assertIn("cut short", self.shown(a)["roundtrip"])
        self.assertIn("not run yet", self.shown(a)["old_tests"])


class Shown(Case):
    """What `sia kernel-pending` prints, before approval and after the Run has ended."""

    def lines(self, *args: str) -> dict[str, str]:
        """{check: its line} of the one candidate shown."""
        r = self.home.sia("kernel-pending", *args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.text = r.stdout
        fp = self.run_()["kernel_line"]["fingerprint"]
        part = self.text.split(f"Checks on candidate {fp[:12]}", 1)[1].split("\n\n", 1)[0]
        found = dict(re.findall(r"^- (\w+): (.*(?:\n  .*)*)", part, re.M))
        self.assertEqual(list(found), [c.name for c in kernel_checks.KERNEL])  # every check, run or not
        return found

    def decide(self, verb: str, *note: str) -> dict:
        fp = self.run_()["kernel_line"]["fingerprint"]
        r = self.home.sia(verb, "a-0001", fp[:12], *note)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.serve()
        return self.run_()

    def test_a_candidate_whose_checks_all_run_before_approval_and_after_it_is_installed(self):
        self.start({"tests/added/test_added.py": ADDED}, line={"suite_names": SUITE})
        self.serve()
        before = self.lines()
        for name in ("gate", "tests_kept"):
            self.assertRegex(before[name], rf"^passed \({TIMES}\)")
        self.assertEqual(before["ownership"], "inside gate, with no result or times of its own")
        for name in ("roundtrip", "canary", "self_change", "old_tests", "structure", "own_tests", "new_tests"):
            self.assertIn("not run yet", before[name])
            self.assertNotIn("passed", before[name])
        # Both lists, and the one thing asked of an ordinary change only
        for c in candidate_checks.ORDINARY:
            self.assertIn(f"- {c.name}: {c.what}", self.text)
        self.assertIn("All 4 checks of an ordinary change are among the Kernel change's", self.text)
        self.assertIn("An ordinary change is also refused without a change note, and a Kernel change is not", self.text)

        a = self.decide("approve-kernel")
        self.assertEqual(a["status"], "succeeded", a["reason"])
        after = self.lines("a-0001")
        for name in ("gate", "tests_kept", "roundtrip", "old_tests", "new_tests", "leftovers"):
            self.assertRegex(after[name], rf"^passed \({TIMES}\)")
        for name in ("structure", "own_tests"):  # a result of its own, no times of its own
            self.assertTrue(after[name].startswith("passed, inside old_tests"), after[name])
            self.assertNotRegex(after[name], TIMES)
        for name in ("canary", "self_change"):
            self.assertEqual(after[name], "inside roundtrip, with no result or times of its own")
        for name in ("core_review", "remote"):  # no core file touched, no remote check set up
            self.assertTrue(after[name].startswith("not run"), after[name])
        self.assertEqual({r["fingerprint"] for r in a["kernel_checks"]}, {a["kernel_line"]["fingerprint"]})

        # A Run an older Kernel handled has no such record, and still reads
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        old = json.loads(f.read_text())
        del old["kernel_checks"]
        f.write_text(json.dumps(old))
        r = self.home.sia("kernel-pending", "a-0001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("no record of single checks", r.stdout)
        self.assertNotIn("passed", r.stdout)
        self.assertEqual(self.home.sia("kernel-pending", "a-0002").returncode, 2)

    def test_a_check_that_fails_is_shown_failed_after_the_run_has_ended(self):
        self.start({"tests/added/test_added.py": ADDED.replace("assertTrue(hasattr", "assertFalse(hasattr")})
        self.serve()
        a = self.decide("approve-kernel")
        self.assertEqual(a["status"], "failed", a["reason"])
        after = self.lines("a-0001")
        self.assertRegex(after["new_tests"], rf"^failed \({TIMES}\): .*test_query_is_there")
        for name in ("roundtrip", "old_tests", "leftovers"):
            self.assertRegex(after[name], rf"^passed \({TIMES}\)")
        # The config names only a small part of the tests, without the two that do these: not run is not passed
        for name in ("structure", "own_tests"):
            self.assertIn("not runnable here, inside old_tests: ", after[name])
            self.assertIn("suite_names", after[name])

    def test_what_failed_before_approval_is_shown_to_the_approver_and_after_the_no(self):
        e = Edits()
        self.start({OLD_TEST: e.dropped(e.a)}, line={"scope": "all"})
        self.serve()
        failed = rf"^failed \({TIMES}\): .*{re.escape(e.id(e.a))}"
        self.assertRegex(self.lines()["tests_kept"], failed)
        a = self.decide("reject-kernel", "keep the test")
        self.assertEqual(a["status"], "failed", a["reason"])
        after = self.lines("a-0001")
        self.assertRegex(after["tests_kept"], failed)
        self.assertRegex(after["gate"], rf"^passed \({TIMES}\)")
        self.assertEqual(after["roundtrip"], "not run")


class CannotRunHere(Shown):
    """The running Kernel's own tests hold two that cannot pass in the check environment, as a page's tests could not
    there on a machine without node: one existing test, and one that SIA's own part brings to own_tests."""
    test_a_candidate_whose_checks_all_run_before_approval_and_after_it_is_installed = None
    test_a_check_that_fails_is_shown_failed_after_the_run_has_ended = None
    test_what_failed_before_approval_is_shown_to_the_approver_and_after_the_no = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        for rel in ("tests/test_needs_node.py", "sia/tests/test_needs_node.py"):
            (cls.repo / rel).write_text(
                "import os\nimport unittest\n\n\nclass Needs(unittest.TestCase):\n"
                "    def test_node(self):\n"
                "        self.assertFalse('SIA_KCHECK' in os.environ, 'this machine has no node')\n")
        subprocess.run([*GIT, "-C", str(cls.repo), "add", "-A"], check=True)
        subprocess.run([*GIT, "-C", str(cls.repo), "commit", "-q", "-m", "needs node"], check=True)
        subprocess.run([*GIT, "-C", str(cls.repo), "tag", "-f", "k1"], check=True, capture_output=True)

    def test_it_is_named_with_its_reason_and_never_counted_as_passed(self):
        self.start({"tests/added/test_added.py": ADDED}, line={"suite_names": [*SUITE, "tests.test_needs_node"]})
        self.serve()
        a = self.decide("approve-kernel")
        self.assertEqual(a["status"], "succeeded", a["reason"])  # who approves and what stops a swap stay as they were
        after = self.lines("a-0001")
        self.assertTrue(after["own_tests"].startswith("not runnable here, inside old_tests: "), after["own_tests"])
        self.assertIn("fails on the old Kernel too", after["own_tests"])
        self.assertIn("this machine has no node", after["own_tests"])  # the reason inside the command's own output
        self.assertTrue(after["structure"].startswith("passed, inside old_tests"), after["structure"])
        self.assertIn("2 could not run here and are not counted as passed", after["old_tests"])
        self.assertIn("tests.test_needs_node.Needs.test_node", after["old_tests"])
        self.assertIn("this machine has no node", after["old_tests"])
        self.assertNotIn("FAILED (failures=", after["old_tests"])


if __name__ == "__main__":
    unittest.main()
