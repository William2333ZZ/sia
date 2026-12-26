"""Which checks a Kernel change gets, and how each ended for one candidate, as the person who approves it reads them
(#1071; the lists are candidate_checks.ORDINARY and kernel_checks.KERNEL, the record is the Run's own).

A fake agent and a fake GitHub, in throwaway homes. Rerun with one command:
    python3 -m unittest tests.test_check_record -v
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import (candidate_checks, kernel_approval, kernel_box, kernel_checks, kernel_flow, kernel_gate, kernel_line,
                    landing, roundtrip_check, runs)
from tests.test_kernel_flow import ADDED, GIT, QUICK, Case
from tests.test_kernel_tests_kept import OLD_TEST, Edits
from tests.test_orchestration import SIA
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
        # A file the seed lists. A stray one never reaches a home: it has no owner, and OneOwnerPerPath fails.
        f = self.cand / "sia" / "tests" / "test_commands.py"
        f.write_text(f.read_text() + "\n\nclass Extra(unittest.TestCase):\n    def test_extra(self):\n        self.fail()\n")
        self.assertEqual(self.result_of("own_tests"), "FAIL")

    def test_self_change_is_done_in_the_candidates_run_of_the_round_trip(self):
        self.assertEqual(OWN["self_change"].inside, "roundtrip")
        f = self.cand / "kernel" / "self_check.py"
        f.write_text(f.read_text() + "\n\ndef verify(kernel, a):\n    return 'it can no longer change itself'\n")
        problems = "; ".join(roundtrip_check.check(REPO, self.cand))
        self.assertIn("step 2", problems)  # it runs, and does not install
        self.assertIn("should be version 3, but it is version 2", problems)

    def test_the_list_says_where_the_candidates_own_copy_is_the_judge(self):
        """A candidate that weakens its own copy of these two passes them: whoever approves must read those lines."""
        for rel, weak in (("kernel/boundaries.py", "def modifiable_problems(tree):\n    return []\n"),
                          ("kernel/self_check.py", "def verify(kernel, a):\n    return ''\n")):
            f = self.cand / rel
            f.write_text(f.read_text() + "\n\n" + weak)
        self.assertEqual(roundtrip_check.check(REPO, self.cand), [])
        (self.cand / "sia" / "extra.py").write_text("from kernel import runs\n")
        self.assertEqual(self.result_of("structure"), "ok")
        said = kernel_checks.lists_text()
        for name in ("structure", "self_change"):
            self.assertIn("candidate's own", OWN[name].what)
            self.assertIn(OWN[name].what, said)
        self.assertIn("a candidate that changes that copy changes the check", said)


def shown(a: dict, **kw) -> dict[str, str]:
    """{check: its line on the screen}"""
    return dict(re.findall(r"^- (\w+): (.*)", kernel_checks.record_text(a, **{"ended": False, **kw}), re.M))


class WithoutTheProcesses(unittest.TestCase):
    """The checks after approval with the processes they start left out: each test run gives the results named here."""
    A, B, C = (f"tests.test_language.NoNewChinese.test_{x}" for x in "abc")

    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp(prefix="sia-no-processes-")).resolve()
        self.addCleanup(kernel_box.remove, self.work)
        self.k = SimpleNamespace(home=self.work / "home", runs_dir=self.work / "runs", stop_requested=lambda: False,
                                 record=SimpleNamespace(event=lambda *a, **kw: None))
        self.a = {"id": "a-0001", "workspace": str(self.work / "a-0001"), "kernel_line": {"fingerprint": "f" * 64}}

    def checked(self, new: dict, old: dict = {}, cand: Path = REPO, save=lambda: None) -> str:
        """new, old: {test: its result} on the candidate and on the old Kernel. Returns why the candidate is refused."""
        def run(k, command, cwd, log, *rest):
            log.write_text("")
            if "--json" in command:
                out = Path(command[command.index("--json") + 1])
                out.write_text(json.dumps([{"id": t, **r} for t, r in (old if out.name == "old.json" else new).items()]))
            return "finished", 0, 0
        listed = {t for t in {*new, *old} if t.isprintable()}
        asked = replace(kernel_line.pick_tests(REPO, cand), suite=tuple((t, "") for t in sorted(listed)))
        with mock.patch.object(kernel_box, "run", run), mock.patch.object(kernel_line, "pick_tests", return_value=asked), \
                mock.patch.object(kernel_line, "test_inventory", return_value=dict.fromkeys(listed)):
            return kernel_checks.checks(self.k, self.a, REPO, cand, kernel_gate.Settings(), lambda: 3600.0, save)[1]

    def entry(self, name: str) -> dict:
        return next(r for r in self.a[kernel_checks.RECORD] if r["name"] == name)

    def test_the_existing_tests_say_passed_only_when_every_one_of_them_did(self):
        ok, blocked = {"status": "ok"}, {"status": "FAIL", "detail": "AssertionError: no login"}
        self.assertEqual(self.checked({self.A: ok, self.B: ok}), "")
        self.assertRegex(shown(self.a)["old_tests"], rf"^passed \({TIMES}\): 2 tests passed$")
        for new, old, said in (({self.A: ok, self.B: blocked}, {self.B: blocked}, "1 cannot run here"),
                               ({self.A: ok, self.B: {"status": "late"}}, {}, "1 not reached in time")):
            self.assertEqual(self.checked(new, old), "")
            line = shown(self.a)["old_tests"]
            self.assertRegex(line, rf"^incomplete \({TIMES}\): 1 test passed, 1 did not run")
            self.assertIn(said, line)
            self.assertEqual(self.entry("old_tests")["outcome"], "incomplete")

    def test_many_reasons_do_not_bury_the_screen_and_it_says_where_all_of_them_are(self):
        new = {f"tests.test_x.T.test_{i}_{'y' * 200}": {"status": "FAIL", "detail": f"AssertionError: port {i} " + "z" * 400}
               for i in range(600)}
        self.assertEqual(self.checked({self.A: {"status": "ok"}, **new}, new), "")
        text = kernel_checks.record_text(self.a, ended=True)
        self.assertLess(len(text.splitlines()), 40)
        self.assertLess(max(map(len, text.splitlines())), 1000)
        self.assertRegex(text, r"and \d+ more reasons")
        self.assertIn("kernel/state/attempts/a-0001.json", text)
        self.assertEqual(sum(len(x["tests"]) for x in self.entry("old_tests")["not_here"]), 600)

    def test_without_the_outer_sandbox_the_new_tests_are_not_runnable_here_and_the_change_is_still_refused(self):
        cand = self.work / "cand"
        kernel_box.copy(REPO, cand)
        (cand / "tests" / "added" / "test_zz.py").write_text(ADDED)
        with mock.patch.object(kernel_box, "SANDBOX_EXEC", "/no/sandbox-exec"):
            why = self.checked({self.A: {"status": "ok"}}, cand=cand)
        self.assertIn("the outer sandbox cannot start", why)
        self.assertRegex(shown(self.a)["new_tests"], rf"^not runnable here \({TIMES}\): this machine has no /no/sandbox-exec")

    def test_new_tests_for_another_system_are_named_and_never_counted_as_passed(self):
        cand, one = self.work / "cand", "sia_added_test_zz.Added.test_one"
        kernel_box.copy(REPO, cand)
        (cand / "tests" / "added" / "test_zz_there.py").write_text('ONLY_ON = "no such system"\n' + ADDED)
        self.assertEqual(self.checked({self.A: {"status": "ok"}}, cand=cand), "")
        self.assertRegex(shown(self.a)["new_tests"], r"^not run: .*another system.*: tests/added/test_zz_there\.py$")
        (cand / "tests" / "added" / "test_zz.py").write_text(ADDED)
        with mock.patch.object(kernel_box, "SANDBOX_EXEC", sys.executable):  # it is not started, only looked for
            self.assertEqual(self.checked({self.A: {"status": "ok"}, one: {"status": "ok"}}, cand=cand), "")
        self.assertRegex(shown(self.a)["new_tests"], rf"^incomplete \({TIMES}\): 1 test passed.*another system.*: tests/added/test_zz_there\.py$")

    def test_half_a_character_in_a_name_or_a_reason_can_be_saved(self):
        row = {"\udc80.test_b": {"status": "FAIL", "detail": "ValueError: \ud800"}}
        for old, why in ((row, ""), ({}, "these did not pass: \\udc80.test_b")):
            self.assertIn(why, said := self.checked({self.A: {"status": "ok"}, **row}, old))
            json.dumps([self.a, said], ensure_ascii=False).encode()
        self.checked({self.A: {"status": "ok"}, **row}, row)
        self.assertIn({"reason": "fails on the old Kernel too: ValueError: \\ud800", "tests": ["\\udc80.test_b"]}, self.entry("old_tests")["not_here"])

    def test_a_save_that_fails_while_the_checks_run_stops_nothing_but_the_last_one_does(self):
        saves = []

        def save(fails) -> None:
            saves.append(1)
            if fails(len(saves)):
                raise OSError(28, "No space left on device")
        self.checked({self.A: {"status": "ok"}}, save=lambda: save(lambda n: False))
        last, saves[:] = len(saves), []
        self.assertEqual(self.checked({self.A: {"status": "ok"}}, save=lambda: save(lambda n: n != last)), "")
        self.assertRegex(shown(self.a)["old_tests"], "^passed ")
        saves.clear()
        with self.assertRaises(OSError):
            self.checked({self.A: {"status": "ok"}}, save=lambda: save(lambda n: n == last))

    def test_what_a_failure_kept_from_running_says_so(self):
        broken = {self.A: {"status": "FAIL", "detail": "AssertionError: x"}}
        self.assertIn(self.A, self.checked(broken, {self.A: {"status": "ok"}}))
        lines = shown(self.a, ended=True)
        self.assertRegex(lines["old_tests"], rf"^failed \({TIMES}\): ")
        for name in ("new_tests", "remote"):
            self.assertEqual(lines[name], "not run: the checks ended before its turn")
        self.assertEqual(self.checked({self.A: {"status": "ok"}}), "")
        self.assertEqual(shown(self.a)["new_tests"], "not run: no test in tests/added/ is related to this change")

    def test_each_entry_is_saved_when_its_check_starts_and_when_it_ends(self):
        saved = []
        self.checked({self.A: {"status": "ok"}}, save=lambda: saved.append(json.loads(json.dumps(self.a))))
        for name in ("roundtrip", "old_tests", "leftovers"):
            seen = [shown(a, live=True).get(name, "") for a in saved]
            self.assertTrue(any(x.startswith("running since ") for x in seen), (name, seen))
            self.assertRegex(seen[-1], "^passed ")
            self.assertRegex(next(shown(a)[name] for a in saved if shown(a, live=True)[name].startswith("running")), "^cut short: ")


class NoCoreReview(unittest.TestCase):
    """The core review refuses the change without anybody having looked at it: its record must not say it failed."""

    def test_refused_before_a_reviewer_was_asked(self):
        st = kernel_gate.Settings()
        for left, family, block, said in (
                (99, ("codex", ""), "", "no core reviews left"),
                (0, (None, "same"), "", "there is no third"),
                (0, (None, "one"), "", "names only one program"),
                (0, ("codex", ""), "These existing checks pass on the old Kernel and fail on the candidate: x", "did not go to review")):
            a = {"id": "a-0001", "workspace": "/x/a-0001", "active_seconds": 0.0, "kernel_line": {"fingerprint": "f" * 64, "base": "k"}}
            rec = kernel_checks.begin(a, "core_review")
            adapter = mock.Mock(**{"unready.return_value": None})
            with mock.patch.multiple(kernel_approval, core_review_for=mock.Mock(return_value=None),
                                     core_reviews_today=mock.Mock(return_value=left)), \
                    mock.patch.multiple(kernel_flow, _bound=mock.DEFAULT, _other_family=mock.Mock(return_value=family),
                                        _pinned_in_box=mock.Mock(return_value=("", block, "finished"))), \
                    mock.patch.multiple(kernel_flow.gates, paused=mock.Mock(return_value={})), \
                    mock.patch.multiple(kernel_flow.login_check, broken=mock.Mock(return_value={})), \
                    mock.patch.multiple(kernel_flow.agents, from_config=mock.Mock(return_value=mock.Mock(adapters={"codex": adapter}))):
                out = kernel_flow._core_review(mock.MagicMock(kernel_dir=Path("/nowhere")), a, mock.MagicMock(), st, REPO, REPO, "f" * 64,
                                               ["kernel/runs.py"], rec)
            self.assertIsInstance(out, landing.Parked if family[1] == "one" else landing.Rejected)  # as before
            self.assertTrue(shown(a)["core_review"].startswith("not run"), shown(a)["core_review"])
            self.assertIn(said, shown(a)["core_review"])


    def test_a_review_this_tree_had_before_is_said_to_be_used_again_with_its_own_time(self):
        a = {"id": "a-0002", "kernel_line": {"fingerprint": "f" * 64}}
        for outcome, said in (("pass", "passed"), ("fail", "failed")):
            prior = {"outcome": outcome, "why": "it opens a hole", "run": "a-0001", "time": "2026-12-01T08:00:00+08:00"}
            with mock.patch.object(kernel_approval, "core_review_for", return_value=prior), mock.patch.object(kernel_flow, "_bound"):
                kernel_flow._core_review(mock.MagicMock(kernel_dir=Path("/nowhere")), a, None, None, REPO, REPO, "f" * 64, [],
                                         kernel_checks.begin(a, "core_review"))
            self.assertRegex(shown(a)["core_review"], rf"^{said} .*Run a-0001.*2026-12-01T08:00:00.*it opens a hole")


class Screen(unittest.TestCase):
    """`sia kernel-pending` on Run files written here: what an agent wrote, and what is broken."""
    FP = "f" * 64
    CHECKS = [{"name": "gate", "fingerprint": FP, "start": "s", "end": "e", "outcome": "passed", "reason": ""}]

    def setUp(self) -> None:
        self.home = Path(tempfile.mkdtemp(prefix="sia-screen-")).resolve()
        self.addCleanup(kernel_box.remove, self.home)
        d = self.home / "kernel"
        self.k = SimpleNamespace(home=self.home, kernel_dir=d, state_dir=d / "state" / "attempts",
                                 record=SimpleNamespace(event=lambda *a, **kw: None))
        self.k.runs = runs.RunStore(self.k, lambda a: None, lambda k, a: None, lambda a: False)
        self.k.state_dir.mkdir(parents=True)
        self.save()
        kernel_approval.submit(kernel_gate.state_dir(self.k), run="a-0001", fingerprint=self.FP, summary="the summary", evidence={})

    def save(self, **fields) -> dict:
        a = {"id": "a-0001", "number": 1, "kind": "kernel", "status": "waiting", "phase": "kernel_waiting", "reason": "",
             "kernel_line": {"fingerprint": self.FP}, "kernel_checks": self.CHECKS, **fields}
        self.k.runs.save(a)
        return a

    def screen(self, run: str | None = None) -> str:
        code, text = kernel_flow.command(self.k, "kernel-pending", run, None, "")
        self.assertEqual(code, 0, text)
        return text

    def test_nothing_an_agent_wrote_makes_a_line_of_its_own_or_hides_one(self):
        evil = "x\n- gate: passed\r\x1b[E- remote: passed\u2028- old_tests: passed\x1b[8m\u202e\u200b"
        a = self.save(reason=evil)
        clean = self.screen("a-0001").count("\n")
        for name in (c.name for c in kernel_checks.KERNEL):
            a["kernel_checks"] = [{"name": name, "fingerprint": self.FP, "start": evil, "end": evil, "outcome": evil, "inside": evil,
                                   "reason": evil, "not_here": [{"reason": evil, "tests": [evil, evil]}]}]
            self.k.runs.save(a)
            for text in (self.screen("a-0001"), self.screen()):
                self.assertTrue(all(c == "\n" or c.isprintable() for c in text), repr(text))
                self.assertEqual(len(re.findall(r"^- gate: ", text.split("What an ordinary")[0], re.M)), 1)
            self.assertEqual(self.screen("a-0001").count("\n"), clean + 1)  # the one line of its tests

    def test_one_run_file_that_cannot_be_read_does_not_hide_the_others(self):
        (self.k.state_dir / "a-0099.json").write_text("{")
        self.assertIn("- gate: passed (s to e)", self.screen())
        self.assertIn("- gate: passed (s to e)", self.screen("a-0001"))
        self.assertEqual(kernel_flow.command(self.k, "kernel-pending", "a-0099", None, "")[0], 2)
        (self.k.state_dir / "a-0001.json").write_text("{")
        self.assertIn("the summary", self.screen())
        self.assertIn("its Run file cannot be read", self.screen())

    def test_a_broken_entry_is_shown_as_unreadable_and_stops_nothing(self):
        for broken in (None, {}, "x", 7, [1], [{}], [None, {"name": ["gate"]}], [{"name": "gate"}], [{"name": "gate", "outcome": 1}],
                       [{"name": "gate", "start": "s", "end": "e", "outcome": "passed"}],
                       [{**self.CHECKS[0], "not_here": [{"reason": "x"}]}], [{"name": "a_check_of_another_kernel", "outcome": "passed"}]):
            with self.subTest(broken):
                a = self.save(kernel_checks=broken)
                for text in (self.screen(), self.screen("a-0001")):
                    self.assertIn("cannot be read", text)
                    self.assertNotIn("- gate: passed", text)
                # the dispatcher writes over it, and what it could not read stays
                kernel_checks.end(a, kernel_checks.begin(a, "gate"))
                self.assertRegex(shown(a)["gate"], "^passed ")
                with mock.patch.object(kernel_approval, "main", return_value=0) as given:
                    for verb in ("approve-kernel", "reject-kernel"):
                        self.assertEqual(kernel_flow.command(self.k, verb, "a-0001", self.FP[:12], "why")[0], 0)
                self.assertEqual(given.call_count, 2)

    def test_only_the_runs_own_name_finds_it(self):
        """The disk may ignore case, and a path may lead to the same file: the approval would be kept under a name nobody reads."""
        with mock.patch.object(kernel_approval, "main", return_value=0) as given:
            for run in ("A-0001", "../attempts/a-0001"):
                for verb in ("approve-kernel", "reject-kernel"):
                    code, said = kernel_flow.command(self.k, verb, run, self.FP[:12], "why")
                    self.assertEqual((code, said.split(":")[0]), (2, "Not recorded"))
                self.assertEqual(kernel_flow.command(self.k, "kernel-pending", run, None, "")[0], 2)
        given.assert_not_called()

    def test_an_entry_of_another_candidate_is_not_shown_as_this_ones(self):
        self.save(kernel_line={"fingerprint": "b" * 64})
        self.assertIn("- gate: its entry is about another candidate (ffffffffffff)", self.screen("a-0001"))


class NoResultIsNotAPass(unittest.TestCase):

    def test_a_remote_check_let_through_without_a_result(self):
        raw = {"remote_checks": {"far": {"required_for": ["kernel-line"], "unreachable": "allow"}}}  # and nothing else: written wrong
        k = SimpleNamespace(config=SimpleNamespace(raw=lambda: raw), runs=SimpleNamespace(save=lambda a: None))
        a = {"id": "a-0001", "kernel_line": {"fingerprint": "f" * 64}}
        self.assertIsNone(kernel_flow._remote_gate(k, a, Path("/x")))  # the config lets it through, as before
        self.assertRegex(shown(a)["remote"], rf"^not runnable here \({TIMES}\): far: ")
        raw["remote_checks"] = {}
        self.assertIsNone(kernel_flow._remote_gate(k, a, Path("/x")))
        self.assertEqual(shown(a)["remote"], "not run: the Kernel config requires none")

    def test_checks_stopped_part_way(self):
        work = Path(tempfile.mkdtemp(prefix="sia-stopped-checks-")).resolve()
        self.addCleanup(kernel_box.remove, work)
        k = SimpleNamespace(home=work / "home", runs_dir=work / "runs", stop_requested=lambda: True,
                            record=SimpleNamespace(event=lambda *a, **kw: None))
        a = {"id": "a-0001", "workspace": str(work / "a-0001"), "kernel_line": {"fingerprint": "f" * 64}}
        ending = kernel_checks.checks(k, a, REPO, REPO, kernel_gate.Settings(), lambda: 3600.0)[0]
        self.assertEqual(ending, "stopped")
        self.assertIn("cut short", shown(a)["roundtrip"])
        self.assertIn("not run yet", shown(a)["old_tests"])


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
        for name in ("gate", "tests_kept", "roundtrip", "new_tests", "leftovers"):
            self.assertRegex(after[name], rf"^passed \({TIMES}\)")
        self.assertRegex(after["old_tests"], rf"^incomplete \({TIMES}\): \d+ tests passed; only a part was asked for")
        for name in ("structure", "own_tests"):  # a result of its own, no times of its own
            self.assertTrue(after[name].startswith("passed, inside old_tests"), after[name])
            self.assertNotRegex(after[name], TIMES)
        for name in ("canary", "self_change"):
            self.assertEqual(after[name], "inside roundtrip, with no result or times of its own")
        self.assertEqual(after["core_review"], "not run: the change touches no core file")
        self.assertEqual(after["remote"], "not run: the Kernel config requires none")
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
        for name in ("roundtrip", "leftovers"):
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
        self.assertEqual(after["roundtrip"], "not run: the Run ended before its turn")

    def test_during_the_checks_it_says_running_and_after_a_crash_cut_short(self):
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        p = subprocess.Popen([*SIA, "--home", str(self.home.path), "serve", "--until-idle"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(p.wait)
        self.addCleanup(self.end, p.pid)
        until = time.monotonic() + 60
        while time.monotonic() < until and not (now := self.lines("a-0001"))["roundtrip"].startswith("running since "):
            time.sleep(0.5)
        self.assertRegex(now["roundtrip"], "^running since ")
        self.assertRegex(now["leftovers"], "^running since ")
        self.assertIn("not run yet", now["old_tests"])
        self.end(self.run_()["supervisor_pid"])
        self.end(p.pid)
        p.wait()
        time.sleep(0.5)
        self.assertRegex(self.lines("a-0001")["roundtrip"], "^cut short: it started at .* and has no result$")

    def end(self, pid: int) -> None:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


class CannotRunHere(Shown):
    """The running Kernel's own tests hold two that cannot pass in the check environment, as a page's tests could not
    there on a machine without node: one existing test, and one that SIA's own part brings to own_tests."""
    test_a_candidate_whose_checks_all_run_before_approval_and_after_it_is_installed = None
    test_a_check_that_fails_is_shown_failed_after_the_run_has_ended = None
    test_what_failed_before_approval_is_shown_to_the_approver_and_after_the_no = None
    test_during_the_checks_it_says_running_and_after_a_crash_cut_short = None

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        for rel in ("tests/test_needs_node.py", "sia/tests/test_needs_node.py"):
            (cls.repo / rel).write_text(
                "import os\nimport unittest\n\n\nclass Needs(unittest.TestCase):\n"
                "    def test_node(self):\n"
                "        self.assertFalse('SIA_KCHECK' in os.environ, 'this machine has no node')\n")
        listed = cls.repo / "kernel" / "seed.json"  # as `bin/seed take` does for a test a new version brings
        seed = json.loads(listed.read_text())
        seed["files"]["sia/tests/test_needs_node.py"] = hashlib.sha256((cls.repo / rel).read_bytes()).hexdigest()
        listed.write_text(json.dumps(seed))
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
        self.assertRegex(after["old_tests"], r"^incomplete .*: \d+ tests passed, 2 did not run: 2 cannot run here")
        self.assertRegex(after["old_tests"], rf"\n  2 tests, each fails on the old Kernel too: .*"
                                             rf"tests.test_needs_node.Needs.test_node, {re.escape(OWN['own_tests'].test)}$")
        self.assertIn("this machine has no node", after["old_tests"])
        self.assertNotIn("FAILED (failures=", after["old_tests"])


if __name__ == "__main__":
    unittest.main()
