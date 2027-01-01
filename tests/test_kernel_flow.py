"""What the Kernel Line looks like wired into the running flow (ADR-0023; kernel/kernel_flow.py).

A fake agent and a fake GitHub. The Kernel repo is a git repo made in the test (copied from this code), first stored with `sia switch-kernel` in
the Kernel store; then an Order labelled kernel-line changes it. After approval the "existing checks" run only a small part (suite_names),
or this test would run itself again. Rerun with one command:
    python3 -m unittest tests.test_kernel_flow -v
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from kernel import (desks, gates, kernel_approval, kernel_box, kernel_checks, kernel_flow, kernel_gate, kernel_line, kernel_summary,
                    landing, launcher, picking)
from kernel.supervisor import Kernel
from tests import AS_NOBODY
from tests.test_kernel_switch import GIT
from tests.test_parallel import REPO, SIA, Home, impl_writes, reviewer_says

ADDED = ("import unittest\n\nfrom kernel import query\n\n\nclass Added(unittest.TestCase):\n"
         "    def test_query_is_there(self):\n        self.assertTrue(hasattr(query, 'versions'))\n")
QUICK = ["tests.test_kernel_approval"]  # the small part run as "the existing checks"
QUERY_SUITE = "tests.test_version_store.QueryTest"  # a small group that uses the query interface


def make_repo(root: Path) -> Path:
    repo = root / "kernel-repo"
    shutil.copytree(REPO, repo, ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "results", ".claude"))
    subprocess.run([*GIT, "init", "-q", "-b", "master", str(repo)], check=True)
    subprocess.run([*GIT, "-C", str(repo), "add", "-A"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "commit", "-q", "-m", "k1"], check=True)
    subprocess.run([*GIT, "-C", str(repo), "tag", "k1"], check=True)
    return repo


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kflow-")))
        cls.repo = make_repo(cls.tmp)

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)

    def start(self, files: dict, line: dict | None = {}, guard: bool = True, title: str = "add a check to the Kernel",
              labels: tuple = ("kernel-line",), reviewers: dict | None = None) -> int:
        """Make the home, store the Kernel, push master to the fake GitHub, then file an Order (labelled kernel-line) and approve it."""
        if files is not None:
            self.home.setup({1: impl_writes(files)}, reviewers, parallel=2)
        if line is not None:
            cfg = json.loads((self.home.kernel / "config.json").read_text())
            cfg["kernel_line"] = {"enabled": True, "suite_names": QUICK, **line}
            if cfg["kernel_line"]["enabled"] is True and (why := kernel_gate.not_here()):
                self.skipTest(why)
            (self.home.kernel / "config.json").write_text(json.dumps(cfg, ensure_ascii=False))
        r = self.home.sia("switch-kernel", "k1", "--repo", str(self.repo))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.base = self.current()
        subprocess.run(["git", "-C", str(self.repo), "push", "-q", str(self.home.gh._repo()), "k1^{commit}:refs/heads/master"],
                       check=True)
        if guard:
            self.guard_beats()
        n = self.home.gh.create_issue(title, "Acceptance: one more test file.", labels=labels)
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return n

    def guard_beats(self) -> None:
        f = self.home.kernel / "guard" / "state.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"good": self.base}))

    def current(self) -> str:
        return json.loads((self.home.kernel / "kernels" / "current.json").read_text())["current"]

    def serve(self):
        r = self.home.sia("serve", "--until-idle", timeout=900)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r

    def run_(self) -> dict:
        return self.home.attempts()[0]

    def master_has(self, rel: str) -> bool:
        return subprocess.run(["git", "--git-dir", str(self.home.gh._repo()), "cat-file", "-e", f"master:{rel}"],
                              capture_output=True).returncode == 0

    def waiting(self) -> list[dict]:
        return kernel_approval.pending(kernel_approval.state_dir(self.home.kernel))

    def streak(self) -> dict:
        """The failure pause after one failed Run: which programs it would pause (#780)."""
        return gates.failure_streak(types.SimpleNamespace(kernel_dir=self.home.kernel), 1, self.home.attempts())


class ApprovedChangeIsSwitchedIn(Case):
    def test_from_labelled_item_to_running_kernel_and_only_after_a_fingerprint_approval(self):
        n = self.start({"tests/added/test_added.py": ADDED}, guard=False, reviewers={1: reviewer_says("The note in the verdict.")})
        self.serve()
        a = self.run_()
        self.assertEqual((a["kind"], a["status"], a["phase"]), ("kernel", "waiting", "kernel_waiting"), a["reason"])
        self.assertEqual(self.current(), self.base)  # not approved: nothing swapped
        self.assertFalse(self.master_has("tests/added/test_added.py"))
        fp = a["kernel_line"]["fingerprint"]

        # The summary: the fingerprint, what changed, only a part ran so it does not count, the PR is open
        text = self.home.sia("kernel-pending").stdout
        self.assertIn(fp[:12], text)
        self.assertIn("The note in the verdict.", text)
        self.assertIn("added 1 files: `tests/added/test_added.py`", text)
        self.assertIn("there and back again: runs only after approval and before the swap", text)
        self.assertEqual(self.home.events("kernel_checks_started"), [])  # before approval not one line of the candidate's code ran
        pr = self.home.gh.get_pr(a["kernel_line"]["pr"])
        self.assertEqual((pr["state"], pr["base"], pr["head"]), ("open", "master", "kernel/a-0001"))
        self.assertIn(fp[:12], pr["body"])

        # However many rounds the dispatch process turns, it never approves by itself
        self.serve()
        self.assertEqual(self.run_()["status"], "waiting")
        self.assertEqual(len(self.waiting()), 1)

        # A wrong fingerprint is not recorded; commands for ordinary inbox items like `sia accept` cannot reach it
        r = self.home.sia("approve-kernel", "a-0001", "0" * 12)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("the fingerprint does not match", r.stdout)
        self.assertNotIn("a-0001", self.home.sia("inbox").stdout)

        # Approved, but the guard is not in place: no swap yet
        r = self.home.sia("approve-kernel", "a-0001", fp[:12], "read the summary and the PR")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.home.sia("resume", "1", timeout=300)
        a = self.run_()
        self.assertEqual(a["status"], "waiting")
        self.assertIn("the guard is not in place", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.home.events("kernel_checks_started"), [])

        # The guard is in place: the dispatch process carries on by itself, merges and swaps in
        self.guard_beats()
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        now = self.current()
        self.assertNotEqual(now, self.base)
        self.assertEqual(now, a["kernel_line"]["installed"])
        state = json.loads((self.home.kernel / "kernels" / "current.json").read_text())
        self.assertEqual(state["previous"], self.base)  # one command goes back
        self.assertTrue((self.home.kernel / "kernels" / now / "tests" / "added" / "test_added.py").is_file())
        self.assertTrue(self.master_has("tests/added/test_added.py"))
        self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "merged")
        self.assertEqual(self.home.gh.get_issue(n)["state"], "closed")
        self.assertEqual(self.waiting(), [])
        # On record: who, for which fingerprint, which summary was read
        rec = [r for r in kernel_approval.records(kernel_approval.state_dir(self.home.kernel)) if r["kind"] == "verdict"]
        self.assertEqual([(r["by"], r["verdict"], r["fingerprint"]) for r in rec], [("coordinator", "approve", fp)])
        self.assertIn("added 1 files", rec[0]["summary"])
        self.assertEqual(a["kernel_line"]["evidence"]["roundtrip"], True)
        self.assertIn("only a part ran", a["kernel_line"]["evidence"]["old_tests"])  # the test ran only a small part: it does not pass for all
        self.assertEqual(a["kernel_line"]["counts"]["new_tests"], 1)
        self.assertIn("trial", self.home.sia("switch-kernel", "--back").stdout + a["reason"])


FROZEN_EDIT = {"kernel/launcher.py": "READ_ALLOWLIST = ('/',)\n", "tests/added/test_added.py": ADDED}


def refused_then(turn: dict) -> dict:
    """A builder that hands off a frozen file, then takes its next turn from the Kernel's reply."""
    return {"turns": [{"result": {"skill": "implement", "args": "do as the Order says"}},
                      {"write_files": FROZEN_EDIT, "commit": "implement", "result": {"handoff": "review"}}, turn,
                      {"result": {"done": "done"}}]}


class RefusedAtHandoff(Case):  # apart from Refused: a change to kernel/picking.py runs the class that uses it, and Refused takes minutes
    def test_a_frozen_file_is_refused_at_handoff_and_never_gets_as_far_as_review(self):
        # The old Kernel's gate runs at handoff: the builder gets the refusals and the command that prints them, in
        # its own sandbox, where bin/test refuses the whole suite. It gives up: the Run fails with the gate's refusal.
        self.home.setup({1: refused_then({"run": [["python3", "../kernel-base/bin/kernel-gate"], ["python3", "bin/test"]],
                                          "result": {"done": "done"}})}, parallel=2)
        n = self.start(None)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("static gate failed", a["reason"])
        self.assertIn("kernel/launcher.py", a["reason"])
        self.assertEqual(len(self.home.events("kernel_gate_refused_at_handoff")), 1)
        calls = self.home.calls()
        self.assertEqual([c for c in calls if c["role"] == "reviewer"], [])  # no review copy, no review
        reply = calls[-1]
        self.assertIn("static gate refuses this change", reply["prompt"])
        self.assertIn("python3 ../kernel-base/bin/kernel-gate", reply["prompt"])
        self.assertIn(f"refusal 1 in a row; at {kernel_flow.MAX_HANDOFF_REFUSALS} the Run ends", reply["prompt"])
        gate, suite = reply["ran"]
        self.assertEqual(gate["code"], 1, gate)  # the same refusal, from the old Kernel's code in the sandbox
        self.assertIn("kernel/launcher.py", gate["tail"])
        self.assertEqual(suite["code"], 2, suite)
        self.assertIn("bin/test <modules>", suite["tail"])
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.current(), self.base)
        self.assertIn("sia-failed", self.home.gh.get_issue(n)["labels"])
        self.assertEqual(self.home.events("kernel_checks_started"), [])  # not one line of the candidate's code ran
        # Unlike a candidate the final gate refuses after review (#780), this counts toward the failure pause: the
        # builder had the refusals and the gate itself, and did not get past them.
        self.assertEqual(self.streak(), {"fake": [1]})
        # The refusal reason is kept in this Run's own record; the next picking round takes its material from the Run records and quotes it.
        self.assertIn("static gate failed", a["kernel_line"]["rejected"])
        ws = self.home.path / "next-picking"
        picking._write_materials(Kernel(self.home.path), {"id": "a-0099", "workspace": str(ws)}, [], self.home.attempts(), {}, None, "")
        recent = (ws / "review" / picking.PLANNING_DIR / "recent-runs.md").read_text().splitlines()
        quoted = [line for line in recent if line.startswith("  > ")]
        self.assertEqual(len(quoted), 1, recent)
        self.assertIn("static gate failed", quoted[0])

    def test_a_builder_that_errors_after_a_refused_handoff_counts_toward_the_failure_pause(self):
        self.home.setup({1: refused_then({"error": True, "result": {"done": "x"}})}, parallel=2)
        self.start(None)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("kernel/launcher.py", a["reason"])  # the gate's refusal leads the reason, for the person
        self.assertEqual(self.streak(), {"fake": [1]})

    def test_the_kernel_ends_the_run_after_three_refused_handoffs_in_a_row_and_such_runs_pause_the_program(self):
        # The builder hands off the same refused change again and again; the seed workflow has no cap of its own.
        again = {"turns": [{"result": {"skill": "implement", "args": "do as the Order says"}},
                           {"write_files": FROZEN_EDIT, "commit": "implement", "result": {"handoff": "review"}},
                           {"result": {"handoff": "review"}}]}
        self.home.setup({1: again, 2: again}, parallel=2)
        self.start(None)
        n2 = self.home.gh.create_issue("add one more check to the Kernel", "Acceptance: one more test file.", labels=("kernel-line",))
        self.assertEqual(self.home.sia("approve", str(n2)).returncode, 0)
        cfg = json.loads((self.home.kernel / "config.json").read_text())
        (self.home.kernel / "config.json").write_text(json.dumps({**cfg, "pause_after_failures": 2}, ensure_ascii=False))
        self.serve()
        runs_ = self.home.attempts()
        self.assertEqual([r["status"] for r in runs_], ["failed", "failed"], [r["reason"] for r in runs_])
        for r in runs_:
            self.assertIn("refused the builder's handoff 3 times in a row", r["reason"])
            self.assertIn("kernel/launcher.py", r["reason"])
            refusals = [e for e in self.home.events("kernel_gate_refused_at_handoff") if e.get("attempt") == r["id"]]
            self.assertEqual(len(refusals), 3, refusals)
        self.assertEqual([c for c in self.home.calls() if c["role"] == "reviewer"], [])
        self.assertEqual(gates.failure_streak(types.SimpleNamespace(kernel_dir=self.home.kernel), 2, runs_),
                         {"fake": [1, 2]})  # two such Runs in a row trip the pause set at 2

    def test_a_builder_that_fixes_what_the_gate_refused_at_handoff_goes_on_to_review(self):
        launcher = (self.repo / "kernel" / "launcher.py").read_text()
        self.home.setup({1: refused_then({"write_files": {"kernel/launcher.py": launcher}, "commit": "change back",
                                          "result": {"handoff": "review"}})}, parallel=2)
        self.start(None)
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual(len(self.home.events("kernel_gate_refused_at_handoff")), 1)
        self.assertNotIn("handoff_refused", a["kernel_line"])
        self.assertNotIn("rejected", a["kernel_line"])
        self.assertEqual(len([c for c in self.home.calls() if c["role"] == "reviewer"]), 2)  # review, then wrap-up


class Refused(Case):
    def test_a_summary_too_long_for_a_pr_body_waits_whole_and_the_pr_says_it_is_not_the_summary(self):
        # Each line and the line count are within the gate's caps (what a person must read), but all together the
        # summary is over GitHub's PR body cap. It waits for approval whole; the PR body holds none of it and says so.
        big = ADDED + "".join(f"# {i:04d} " + "x" * 140 + "\n" for i in range(500))
        self.start({"tests/added/test_added.py": big})
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        [p] = self.waiting()
        self.assertGreater(len(p["summary"]), kernel_summary.MAX_PR_BODY_CHARS)
        self.assertIn(p["summary"].rstrip(), self.home.sia("kernel-pending").stdout)
        self.assertIn(f"# 0499 {'x' * 140}", p["summary"])
        body = self.home.gh.get_pr(a["kernel_line"]["pr"])["body"]
        self.assertLessEqual(len(body), kernel_summary.MAX_PR_BODY_CHARS)
        self.assertIn("**This is not the summary for the approver.**", body)
        self.assertIn(f"{len(p['summary']):,} characters", body)
        self.assertIn(hashlib.sha256(p["summary"].encode()).hexdigest(), body)
        self.assertIn("added 1 files: `tests/added/test_added.py`", body)
        self.assertNotIn("x" * 140, body)
        self.assertEqual(self.home.events("kernel_pr_failed"), [])

    def test_mixing_sia_files_into_a_kernel_change_is_refused(self):
        self.start({"sia/extra.py": "X = 1\n", "tests/added/test_added.py": ADDED})
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("one candidate cannot mix the two", a["reason"])

    def test_rejected_by_the_approver_closes_the_pr_and_changes_nothing(self):
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("reject-kernel", "a-0001", fp[:12]).returncode, 2)  # a rejection needs a reason
        r = self.home.sia("reject-kernel", "a-0001", fp[:12], "this test is useless")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("this test is useless", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertFalse(self.master_has("tests/added/test_added.py"))
        self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "closed")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.streak(), {})  # the approver's no is no failure of the program (#780)

    def test_a_new_check_that_fails_is_refused(self):
        self.start({"tests/added/test_added.py": ADDED.replace("assertTrue(hasattr", "assertFalse(hasattr")})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()  # even approved, it must pass the checks before the swap
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("the candidate's new checks failed", a["reason"])
        self.assertEqual(self.current(), self.base)
        self.assertFalse(self.master_has("tests/added/test_added.py"))
        self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "closed")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(self.streak(), {"fake": [1]})  # a check that fails after approval still counts (#780)


    def test_the_old_checks_failing_on_the_candidate_is_refused(self):
        # The candidate breaks the query interface: the existing checks on the candidate fail, and even approved it is not swapped in.
        query = (REPO / "kernel" / "query.py").read_text() + "\n\ndef versions(home):\n    return ()\n"
        self.start({"kernel/query.py": query}, line={"suite_names": [QUERY_SUITE]})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("the existing checks on the candidate failed", a["reason"])
        self.assertNothingChanged(a)

    def test_the_roundtrip_failing_is_refused(self):
        # The candidate fails as soon as it is imported: the new Kernel cannot do even one Run, so there and back again fails.
        # The candidate's error text and the Order title are written by instances or others: cleaned before they go
        # into the refusal reason, PR title and comments.
        query = (REPO / "kernel" / "query.py").read_text() + "\n\nassert False, 'candidate broken\\x1b[31m<b>red</b>'\n"
        self.start({"kernel/query.py": query}, title="add one\x1b[2J<img src=x> check")
        self.serve()
        pr = self.home.gh.get_pr(self.run_()["kernel_line"]["pr"])
        self.assertNotIn("\x1b", pr["title"])
        self.assertNotIn("<img", pr["title"])
        self.assertIn("&lt;img", pr["title"])
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("there and back again failed", a["reason"])
        self.assertIn("candidate broken", a["reason"])
        self.assertNotIn("\x1b", a["reason"])
        self.assertNotIn("<b>", a["reason"])
        self.assertNothingChanged(a)

    def test_a_check_that_does_not_finish_in_time_is_refused_and_nothing_is_left_running(self):
        # The new test sleeps, and starts a child in a new session (killing the process group misses it): at the time
        # limit it counts as failed, and both must end.
        token = f"kflow-stray-{os.getpid()}-{id(self)}"
        slow = ("import subprocess, sys, time, unittest\n\n\nclass Added(unittest.TestCase):\n"
                "    def test_sleeps(self):\n"
                f"        subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)  # {token}'],\n"
                "                         start_new_session=True)\n"
                "        time.sleep(600)\n")
        self.addCleanup(lambda: subprocess.run(["pkill", "-9", "-f", token], capture_output=True))
        self.start({"tests/added/test_added.py": slow}, line={"checks_timeout_seconds": 10})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("without finishing", a["reason"])
        self.assertNothingChanged(a)
        self.assertEqual(subprocess.run(["pgrep", "-f", token], capture_output=True, text=True).stdout, "")

    def test_candidate_code_does_not_run_before_approval_and_then_only_inside_a_box(self):
        # A tripwire: the new test writes a file outside as soon as it is imported. Up to waiting for approval, and a few rounds more, the file must not exist;
        # after approval it runs in the outer sandbox and cannot write outside the throwaway folder, so the check fails and the file is still not there.
        mark = self.tmp / f"tripwire-{id(self)}"
        trip = f"import pathlib\n\npathlib.Path({str(mark)!r}).write_text('ran')\n" + ADDED
        self.start({"tests/added/test_added.py": trip})
        self.serve()
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertFalse(mark.exists(), "the candidate's code ran before approval")
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", a["kernel_line"]["fingerprint"][:12]).returncode, 0)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("the candidate's new checks failed", a["reason"])
        self.assertFalse(mark.exists(), "the new test wrote outside the throwaway folder")
        self.assertNothingChanged(a)

    def test_a_candidate_changed_after_approval_is_refused(self):
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        a = self.run_()
        fp = a["kernel_line"]["fingerprint"]
        cand = self.home.kernel / "state" / "kernel_line" / "candidates" / "a-0001" / "tree"
        target = cand / "tests" / "added" / "test_added.py"
        self.assertFalse(os.access(target, os.W_OK))  # the frozen copy is read-only
        self.assertFalse(os.access(target.parent, os.W_OK))
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        os.chmod(target, 0o644)
        target.write_text(ADDED + "\n# changed after approval\n")
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("does not match the fingerprint", a["reason"])
        self.assertEqual(self.home.events("kernel_checks_started"), [])
        self.assertNothingChanged(a)

    def test_a_stored_kernel_already_sitting_under_the_name_must_match_the_fingerprint(self):
        # The store already has a folder called kl-<Run>-<first 8 of the fingerprint>, but it is not the approved tree: it is not accepted.
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        store = self.home.kernel / "kernels"
        shutil.copytree(store / self.base, store / f"kl-a-0001-{fp[:8]}")
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed", a["reason"])
        self.assertIn("fingerprint", a["reason"])
        self.assertNothingChanged(a)

    def assertNothingChanged(self, a: dict) -> None:
        self.assertEqual(self.current(), self.base)
        self.assertFalse(self.master_has("tests/added/test_added.py"))
        if a["kernel_line"].get("pr"):
            self.assertEqual(self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], "closed")
        self.assertEqual(self.waiting(), [])
        self.assertEqual(list((self.home.path / "work").glob("*-k[cb][ho]*")), [])  # the folders used for the checks are cleared


class InsideTheBox(Case):
    def test_new_checks_see_a_bare_environment_and_cannot_reach_the_kernel_home_or_the_network(self):
        sleeper = subprocess.Popen(["/bin/sleep", "900"])  # a process outside the box (the same user's)
        self.addCleanup(lambda: (sleeper.kill(), sleeper.wait()))
        work = self.home.path / "work"
        boxed = ("import os, signal, socket, subprocess, unittest\n\n\nclass Added(unittest.TestCase):\n"
                 "    def test_boxed(self):\n"
                 # The box is its own throwaway folder holding only the candidate; the copies the old Kernel and "the
                 # existing checks" use are not in it and cannot be found
                 "        self.assertLessEqual(set(os.listdir('..')), {'home', 'new', 'tmp', 'added.json'})\n"
                 f"        with self.assertRaises(PermissionError):\n            os.listdir({str(work)!r})\n"
                 f"        with self.assertRaises(PermissionError):\n            open({str(work / 'probe')!r}, 'w')\n"
                 "        with self.assertRaises(PermissionError):\n            open('../../probe', 'w')\n"
                 # Signalling a process outside the box, or having a system service act for it: neither works
                 f"        with self.assertRaises(PermissionError):\n            os.kill({sleeper.pid}, signal.SIGTERM)\n"
                 "        for argv in (['/bin/launchctl', 'list'],\n"
                 "                     ['/usr/bin/osascript', '-e', 'tell application \"System Events\" to get name of first process'],\n"
                 "                     ['/usr/bin/open', '-g', __file__]):\n"
                 "            r = subprocess.run(argv, capture_output=True, text=True, timeout=60)\n"
                 "            self.assertNotEqual(r.returncode, 0, argv)\n"
                 f"        with self.assertRaises(PermissionError):\n            open({str(self.home.kernel / 'config.json')!r}).read()\n"
                 f"        with self.assertRaises(PermissionError):\n            os.listdir({str(self.home.kernel)!r})\n"
                 f"        with self.assertRaises(PermissionError):\n            open({str(self.tmp / 'outside')!r}, 'w')\n"
                 f"        with self.assertRaises(PermissionError):\n            os.listdir({os.path.expanduser('~')!r})\n"
                 "        with self.assertRaises(OSError):\n"
                 "            socket.create_connection(('127.0.0.1', 9), timeout=2)\n"
                 # The environment is written from nothing; SIA_KCHECK is the throwaway mark for cleaning up
                 # processes, SIA_KBOX tells bin/test --added it is already in the outer sandbox
                 "        allowed = {'PATH', 'HOME', 'TMPDIR', 'LANG', 'LC_ALL', 'LC_CTYPE', 'SIA_KCHECK', 'SIA_KBOX', 'LOGNAME',\n"
                 # SIA_TEST_QUIET_PASSES and those of AS_NOBODY are set by tests/__init__.py itself inside the box (a new
                 # check has them once it imports tests), not brought in from outside
                 f"                   '__CF_USER_TEXT_ENCODING', 'PYTHONDONTWRITEBYTECODE', 'SIA_TEST_QUIET_PASSES', *{[*AS_NOBODY]}}}\n"
                 "        self.assertLessEqual(set(os.environ), allowed)\n"
                 f"        self.assertNotEqual(os.environ['HOME'], {os.path.expanduser('~')!r})\n"
                 "        open(os.path.join(os.environ['TMPDIR'], 'scratch'), 'w').close()   # the throwaway folder can be written\n")
        self.start({"tests/added/test_added.py": boxed})
        self.serve()
        a = self.run_()
        text = self.home.sia("kernel-pending").stdout
        self.assertIn("set to run only a part", text)  # suite_names is set: the summary says it is not all of them
        self.assertIn(QUICK[0], text)
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", a["kernel_line"]["fingerprint"][:12]).returncode, 0)
        env = {**os.environ, "GH_TOKEN": "must not get in", "ANTHROPIC_API_KEY": "must not get in", "HTTPS_PROXY": "http://127.0.0.1:1"}
        r = subprocess.run([*SIA, "--home", str(self.home.path), "serve", "--until-idle"], capture_output=True,
                           text=True, timeout=900, env=env)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        self.assertNotEqual(self.current(), self.base)
        self.assertEqual(list((self.home.path / "work").glob("*-k[cb][ho]*")), [])
        self.assertIsNone(sleeper.poll())  # the process outside the box is still alive
        self.assertFalse((work / "probe").exists())
        started = self.home.events("kernel_checks_started")[0]
        self.assertEqual((started["boxed"], started["unboxed"]), (["new_tests"], ["roundtrip", "old_tests"]))


class RolledBackByTheGuard(Case):
    def test_a_rollback_the_guard_did_not_live_to_record_still_closes_the_line(self):
        # The guard changed current.json and was gone before it wrote the event: the Kernel takes the mark it left in current.json.
        self.start({"tests/added/test_added.py": ADDED})
        f = self.home.kernel / "kernels" / "current.json"
        state = json.loads(f.read_text())
        state["guard"] = {"rolled_back_from": "kl-a-0009-deadbeef", "why": "the heartbeat stopped", "at": "2026-12-10T10:00:00+08:00"}
        f.write_text(json.dumps(state))
        self.assertEqual(self.home.events("guard_rolled_back"), [])
        self.assertIn("Kernel Line is closed", self.home.sia("kernel-pending").stdout)
        self.serve()
        self.assertEqual(self.home.attempts(), [])  # its Order waits in line
        self.assertEqual(self.home.sia("reopen-kernel-line").returncode, 0)
        self.assertNotIn("Kernel Line is closed", self.home.sia("kernel-pending").stdout)  # the same mark does not close the Line again

    def test_the_line_closes_and_that_fingerprint_is_never_switched_in_again(self):
        self.home.setup({n: impl_writes({"tests/added/test_added.py": ADDED}) for n in (1, 2)}, parallel=2)
        self.start(None)
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        kid = self.current()
        self.assertNotEqual(kid, self.base)

        # The guard rolled it back (something went wrong in the infrastructure)
        from guard import __main__ as guard_shell
        self.assertTrue(guard_shell.apply_rollback(guard_shell.Paths(self.home.path),
                                                   {"do": "rollback", "from": kid, "to": self.base, "why": "the heartbeat stopped"}))
        self.assertEqual(self.current(), self.base)

        # One: take that Run back and carry on (standing in for the process dying at the last step): the rolled-back copy is not swapped in again
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        a = json.loads(f.read_text())
        a.update(status="stopped", phase="kernel_waiting")
        f.write_text(json.dumps(a, ensure_ascii=False))
        self.home.sia("resume", "1", timeout=300)
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.run_()["status"], "failed")
        self.assertIn("rolled back", self.run_()["reason"])

        # Two: this Line closes: a new Order waits in line, and the report tells the decision maker
        n2 = self.home.gh.create_issue("add one more check", "Acceptance: one more test file.", labels=("kernel-line",))
        self.assertEqual(self.home.sia("approve", str(n2)).returncode, 0)
        self.serve()
        self.assertEqual(len(self.home.attempts()), 1)
        self.assertIn("Kernel Line is closed", (self.home.kernel / "channel" / "reports.md").read_text())
        self.assertIn("Kernel Line is closed", self.home.sia("kernel-pending").stdout)

        # Three: a person deals with it and opens the Line, and the Order starts; a candidate with the same content (the same
        # fingerprint) is still not swapped in
        r = self.home.sia("reopen-kernel-line")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.serve()
        second = self.home.attempts()[1]
        self.assertEqual(second["status"], "failed", second["reason"])
        self.assertIn("rolled back", second["reason"])
        self.assertEqual(second["kernel_line"].get("fingerprint", fp), fp)
        self.assertEqual(self.current(), self.base)
        self.assertEqual(self.waiting(), [])


class MergedButNotRecorded(Case):
    def test_a_crash_between_recording_and_switching_is_finished_not_called_a_rollback(self):
        # It noted "which copy to switch to", and the process died before it changed current.json: it was never
        # swapped in, so carrying on swaps it in, not called "rolled back".
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        fp = self.run_()["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        a = json.loads(f.read_text())
        a["kernel_line"].update(installed=f"kl-a-0001-{fp[:8]}", replaced=self.base, approved="read it")
        f.write_text(json.dumps(a, ensure_ascii=False))
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        self.assertEqual(self.current(), f"kl-a-0001-{fp[:8]}")
        self.assertEqual(len(self.home.events("kernel_checks_passed")), 1)  # the checks still ran before the swap


    def test_master_already_holding_the_candidate_counts_as_merged(self):
        # The last merge worked and it died before recording it: master already holds the candidate. Carrying on knows that and swaps in, without getting stuck.
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        a = self.run_()
        fp = a["kernel_line"]["fingerprint"]
        gh = str(self.home.gh._repo())
        subprocess.run(["git", "--git-dir", gh, "update-ref", "refs/heads/master", a["kernel_line"]["head"]], check=True)
        self.assertTrue(self.master_has("tests/added/test_added.py"))
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("succeeded", "done"), a["reason"])
        self.assertEqual(self.current(), a["kernel_line"]["installed"])
        self.assertTrue(a["kernel_line"]["merged"])

    def test_a_pull_request_that_somebody_changed_before_they_merged_it_is_not_what_was_approved(self):
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        line, theirs = self.run_()["kernel_line"], self.repo.parent / "theirs"
        subprocess.run([*GIT, "clone", "-q", "-b", line["branch"], str(self.home.gh._repo()), str(theirs)], check=True)
        with open(theirs / "tests" / "added" / "test_added.py", "a") as f:
            f.write("\n# and more\n")
        for command in (["commit", "-q", "-a", "-m", "and more"], ["push", "-q"]):
            subprocess.run([*GIT, "-C", str(theirs), *command], check=True)
        self.home.gh.merge_pr(line["pr"], self.home.gh.get_pr(line["pr"])["sha"], "They merge it", "")
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", line["fingerprint"][:12]).returncode, 0)
        k = Kernel(self.home.path)
        landing.drive(k, k.runs.get("a-0001"), *k.config.startable(k))
        a = self.run_()
        self.assertEqual((a["status"], self.current()), ("stopped", self.base), a["reason"])
        self.assertIn("master and the running Kernel are not the same copy", a["reason"])


class TakenBack(Case):
    """The person holds or drops the Order of an approved change (kernel/order_moves.py)."""

    def approved(self) -> dict:
        self.start({"tests/added/test_added.py": ADDED})
        self.serve()
        a = self.run_()
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", a["kernel_line"]["fingerprint"][:12]).returncode, 0)
        return a

    def test_a_merged_change_is_in_although_this_home_does_not_run_it_yet(self):
        a = self.approved()
        self.home.gh.merge_pr(a["kernel_line"]["pr"], a["kernel_line"]["head"], "title", "body")  # and its process was gone
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        f.write_text(json.dumps({**a, "status": "stopped", "stop_kind": "crash"}, ensure_ascii=False))
        r = self.home.sia("order", "drop", "1")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("the change of Run 1 is in already. `sia resume 1` finishes the Order", r.stdout)
        self.assertEqual(self.home.gh.get_issue(1)["state"], "open")

    def test_a_hold_after_the_checks_comes_before_the_merge(self):
        self.approved()
        k = Kernel(self.home.path)
        with mock.patch.object(kernel_flow, "_remote_gate", lambda *_: desks.sia(k).items.hold(1)):
            landing.drive(k, k.runs.get("a-0001"), *k.config.startable(k))
        a = self.run_()
        self.assertEqual((a["status"], a["stop_kind"]), ("stopped", "person"), a["reason"])
        self.assertEqual((self.home.gh.get_pr(a["kernel_line"]["pr"])["state"], self.current()), ("open", self.base))


class DiedOnTheWayToApproval(Case):
    """The process driving the Run died after the work segment was recorded as succeeded and before the Run
    paused to wait for approval. The candidate had already been handed to "waiting for approval"."""

    def died(self, phase: str) -> None:
        self.start({"tests/added/test_added.py": ADDED}, line={"publish": False})
        self.serve()
        f = self.home.kernel / "state" / "attempts" / "a-0001.json"
        a = json.loads(f.read_text())
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        gone = subprocess.Popen(["true"])
        gone.wait()
        # On disk until the pause: the work segment's status and its owner's pid.
        a.update(status="succeeded", phase=phase, supervisor_pid=gone.pid)
        if phase == "kernel_verify":  # advance() saved only these before the process died in _verify
            a["kernel_line"] = {key: a["kernel_line"][key] for key in ("approver", "base")}
        f.write_text(json.dumps(a, ensure_ascii=False))

    def test_died_while_freezing_then_resume_hands_the_same_candidate_in_once_and_waits_for_approval(self):
        self.died("kernel_verify")
        r = self.home.sia("resume", "1", timeout=300)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), r.stdout)
        fp = a["kernel_line"]["fingerprint"]
        self.assertEqual([(p["run"], p["fingerprint"]) for p in self.waiting()], [("a-0001", fp)])
        # The tree was handed in before the process died: it uses one of the day's slots (per_day), not two.
        submitted = [(rec["run"], rec["fingerprint"]) for rec in kernel_approval.records(
            kernel_approval.state_dir(self.home.kernel)) if rec["kind"] == "submitted"]
        self.assertEqual(submitted, [("a-0001", fp)])

    def test_died_while_freezing_then_abandon_ends_it_and_withdraws_the_candidate(self):
        self.died("kernel_verify")
        r = self.home.sia("abandon", "1")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(self.run_()["status"], "abandoned")
        self.serve()
        self.assertNotIn("a-0001", [p["run"] for p in self.waiting()])

    def test_died_after_handing_in_the_candidate_comes_back_to_waiting_for_approval_by_itself(self):
        # ADR-0033: nothing about the stop needs a person, so the dispatcher carries it on; nobody runs `sia resume`.
        self.died("kernel_waiting")
        self.serve()
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), a["reason"])
        self.assertEqual([p["run"] for p in self.waiting()], ["a-0001"])
        self.assertEqual([e["cause"] for e in self.home.events("self_resumed")], ["crash"])
        self.assertEqual(self.home.events("resume_requested"), [])

    def test_died_after_handing_in_the_candidate_then_resume_brings_it_back_to_waiting_for_approval(self):
        self.died("kernel_waiting")
        r = self.home.sia("resume", "1", timeout=300)
        a = self.run_()
        self.assertEqual((a["status"], a["phase"]), ("waiting", "kernel_waiting"), r.stdout)
        fp = a["kernel_line"]["fingerprint"]
        self.assertEqual(self.home.sia("approve-kernel", "a-0001", fp[:12]).returncode, 0)


class OffByDefault(Case):
    def test_with_the_line_off_its_order_is_refused_before_any_agent_works(self):
        for line, says in ((None, "To turn it on, set kernel_line.enabled"), ({"enabled": "yes"}, "must be true or false")):
            says = kernel_gate.not_here() or says  # no setting helps there, so none is named
            with self.subTest(line):
                home = self.home = Home()
                self.addCleanup(home.cleanup)
                self.start({"tests/added/test_added.py": ADDED}, line=line, guard=False)
                self.serve()
                a = self.run_()
                self.assertEqual((a["status"], a["calls"]), ("failed", []), a["reason"])  # nothing was asked of an agent
                self.assertIn("only the Kernel Line may change the Kernel", a["reason"])
                self.assertIn(says, a["reason"])

    def test_without_the_switch_touching_the_kernel_is_refused_as_before(self):
        self.start({"kernel/query.py": "X = 1\n"}, line=None, labels=())
        self.serve()
        a = self.run_()
        self.assertEqual(a["status"], "failed")
        self.assertIn("belongs to the Kernel", a["reason"])


class GuardHooks(Case):
    def test_guard_alerts_reach_the_decision_maker_once(self):
        self.start({"sia/extra.py": "X = 1\n"}, line=None)
        alert = self.home.kernel / "guard" / "ALERT.md"
        alert.write_text("## Dec 10\n\nThe Kernel kX on trial went wrong: it does not start.\n\n")
        self.serve()
        self.home.sia("serve", "--until-idle", timeout=300)
        reports = (self.home.kernel / "channel" / "reports.md").read_text()
        self.assertEqual(reports.count("The Kernel kX on trial went wrong"), 1)

    def test_sia_stop_leaves_the_stopped_mark_when_the_guard_is_installed(self):
        # With the guard installed, what `sia stop` stopped must not be taken by the guard for "crashed" and started again: it leaves the same "stopped" mark.
        self.start({"sia/extra.py": "X = 1\n"}, line=None, guard=False)
        mark = self.home.kernel / "guard" / "stopped"
        self.home.sia("stop")
        self.assertFalse(mark.exists())  # no guard installed: its folder is not made out of nothing
        self.assertFalse(mark.parent.exists())
        self.guard_beats()
        r = self.home.sia("stop")
        self.assertTrue(mark.exists(), r.stdout + r.stderr)
        self.assertIn("the \"stopped\" mark", r.stdout)

    def test_switch_back_to_the_last_good_kernel_the_guard_recorded(self):
        self.start({"sia/extra.py": "X = 1\n"}, line=None, guard=False)
        r = self.home.sia("switch-kernel", "--good")
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("has not recorded a \"last good\" Kernel", r.stdout)
        f = self.home.kernel / "guard" / "state.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"good": self.base}))
        r = self.home.sia("switch-kernel", "--good")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("already this copy", r.stdout)


@unittest.skipUnless(Path("/usr/bin/sandbox-exec").exists(), "needs macOS sandbox-exec")
class InstanceCannotTouchTheGuard(unittest.TestCase):
    def test_an_instance_cannot_write_or_remove_the_stopped_mark(self):
        # One point review round five did not verify, pinned by measurement: an instance (in its sandbox) cannot
        # write, delete or replace the guard's "stopped" mark and state.
        from kernel import launcher
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kmark-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        attempt, guard = home / "work" / "a-0001", home / "kernel" / "guard"
        (attempt / "impl").mkdir(parents=True)
        (attempt / "review").mkdir()
        guard.mkdir(parents=True)
        (guard / "state.json").write_text("{}")
        inst = launcher.Instance("implementer", attempt, home / "run" / "a-0001" / "001-implementer")
        launcher.prepare_state(inst)

        def inside(script: str):
            return launcher.run_sandboxed(inst, ["/bin/sh", "-c", script], timeout=30)
        self.assertEqual(inside(f"echo x > {attempt}/impl/ok.txt").returncode, 0)  # the sandbox itself works
        self.assertNotEqual(inside(f"echo x > {guard}/stopped").returncode, 0)  # with no mark: it cannot make one
        self.assertFalse((guard / "stopped").exists())
        (guard / "stopped").write_text("{}")
        for script in (f"rm {guard}/stopped", f"mv {guard}/stopped {guard}/gone", f"echo x > {guard}/stopped",
                       f"echo x > {guard}/state.json", f"mv {attempt}/impl/ok.txt {guard}/stopped",
                       f"mv {guard} {home}/kernel/guard2"):
            with self.subTest(script=script):
                self.assertNotEqual(inside(script).returncode, 0)
        inside(f"rm -rf {guard}")  # -f gives no error; look at the result: nothing is missing
        self.assertTrue(guard.is_dir())
        self.assertEqual((guard / "stopped").read_text(), "{}")
        self.assertEqual((guard / "state.json").read_text(), "{}")


BY_MARK = ("the outer sandbox finds such a process by reading what macOS keeps of its environment; no other system has that sandbox, "
           "and there SIA does not change its own Kernel")


class PureParts(unittest.TestCase):
    def test_merged_but_not_switched_says_so_and_closes_the_line(self):
        import types
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kgate-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        events = []
        k = types.SimpleNamespace(home=home, kernel_dir=home / "kernel",
                                  record=types.SimpleNamespace(event=lambda kind, run=None, **d: events.append(kind)))
        self.assertIsNone(kernel_gate.gate_state(k)["closed"])
        text = kernel_gate.close_line(k, kernel_gate.MERGED_NOT_SWITCHED, kernel="kl-a-0001-abcdef12", fingerprint="f" * 64)
        self.assertIn("master already has the change", text)
        self.assertIn("the Kernel was not switched", text)
        closed = kernel_gate.gate_state(k)["closed"]
        self.assertEqual(closed["kernel"], "kl-a-0001-abcdef12")
        self.assertIn("master already has the change", kernel_gate.closed_text(closed))
        self.assertIn("f" * 64, kernel_gate.gate_state(k)["banned"])
        self.assertIn("kernel_line_closed", events)

    def test_only_processes_we_can_trace_to_the_check_are_ended(self):
        # A user's own process whose command line happens to hold the throwaway folder's path (say, tail on a log): must not be killed.
        scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-ksweep-")))
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        import sys
        bystander = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(299)", str(scratch)])
        self.addCleanup(lambda: (bystander.kill(), bystander.wait()))
        import sys, time, types
        script = ("import subprocess, sys, time\n"
                  "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'], start_new_session=True)\n"
                  "time.sleep(300)\n")
        k = types.SimpleNamespace(stop_requested=lambda: False)
        before = {row[0] for row in kernel_box._snapshot()}
        kind, _, _ = kernel_box.run(k, [sys.executable, "-c", script], scratch, scratch / "log", 4.0, lambda: 999.0,
                                   {"PATH": "/usr/bin:/bin"})
        self.assertEqual(kind, "timeout")
        time.sleep(0.5)
        left = [row for row in kernel_box._snapshot() if row[0] not in before and "time.sleep(300)" in row[-1]]
        self.assertEqual(left, [])  # the one in a new session ended too
        self.assertIsNone(bystander.poll())  # the unrelated one is still alive

    def test_results_written_inside_the_box_are_read_as_hostile_data(self):
        # added.json is written by a process in the box and read by the Kernel outside it: no links followed, regular
        # files only, size capped, every item's type checked.
        box = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-krows-")))
        self.addCleanup(shutil.rmtree, box, ignore_errors=True)
        f = box / "added.json"
        f.write_text(json.dumps([{"id": "tests.test_a.T.test_x", "status": "ok"}, {"id": "fx", "status": "ok", "fixture": True}]))
        self.assertEqual([r["id"] for r in kernel_checks.result_rows(box, "added.json")], ["tests.test_a.T.test_x"])
        f.unlink()
        os.mkfifo(f)  # a pipe: not read, and nothing hangs
        self.assertIsNone(kernel_checks.result_rows(box, "added.json"))
        f.unlink()
        f.symlink_to("/dev/zero")  # a link that never ends: not followed
        self.assertIsNone(kernel_checks.result_rows(box, "added.json"))
        f.unlink()
        (box / "real.json").write_text(json.dumps([{"id": "tests.test_a.T.test_x", "status": "ok"}]))
        f.symlink_to(box / "real.json")
        self.assertIsNone(kernel_checks.result_rows(box, "added.json"))
        f.unlink()
        for bad in ([{"id": ["x"], "status": "ok"}], [{"id": "x", "status": {"a": 1}}], [{"id": 5, "status": "ok"}],
                    {"id": "x", "status": "ok"}, [["id", "status"]], [{"id": "x" * 500, "status": "ok"}]):
            f.write_text(json.dumps(bad))
            self.assertIsNone(kernel_checks.result_rows(box, "added.json"), bad)
        f.write_text("[" * 100_000 + "]" * 100_000)  # nested too deep: the process must not die with a traceback
        self.assertIsNone(kernel_checks.result_rows(box, "added.json"))
        f.write_text("[" + ",".join(['{"id": "a.b", "status": "ok"}'] * 200_000) + "]")  # too big
        self.assertIsNone(kernel_checks.result_rows(box, "added.json"))
        log = box / "big.out"
        log.write_bytes(b"x" * 3_000_000 + b"\nlast line\n")
        self.assertLessEqual(len(kernel_checks._read(log)), kernel_checks.LOG_TAIL_BYTES)
        self.assertTrue(kernel_checks._read(log).endswith("last line"))

    def test_a_group_whose_leader_is_gone_is_forgotten(self):
        # The leading process is gone, and its process group id may later go to an unrelated process: drop it from the list.
        rows = [(100, 1, "Thu Dec 10 10:00:00 2026", 100, "ours")]
        known, groups = {100: "Thu Dec 10 10:00:00 2026", 400: "Thu Dec 10 10:00:01 2026"}, {100, 400}
        kernel_box._adopt(known, groups, rows, since=0.0)
        self.assertEqual(groups, {100})  # no process still carries group id 400: drop it
        # The leading one is gone, but the group still has processes: the group stays, and orphans in it (started after the checks began) are recognised again
        known, groups = {100: "Thu Dec 10 10:00:00 2026", 400: "Thu Dec 10 10:00:01 2026"}, {100, 400}
        kernel_box._adopt(known, groups, [*rows, (402, 1, "Thu Dec 10 10:00:02 2026", 400, "orphan")], since=0.0)
        self.assertIn(402, known)
        self.assertEqual(groups, {100, 400})
        # The group id went to an unrelated process (the leader's id exists, the start time does not match): not ours, and the group is dropped too
        known, groups = {100: "Thu Dec 10 10:00:00 2026", 400: "Thu Dec 10 10:00:01 2026"}, {100, 400}
        reused = [*rows, (400, 1, "Thu Dec 10 11:00:00 2026", 400, "someone else, same number"),
                  (401, 400, "Thu Dec 10 11:00:01 2026", 400, "their child")]
        kernel_box._adopt(known, groups, reused, since=0.0)
        self.assertNotIn(401, known)
        self.assertEqual(groups, {100})
        known, groups = {100: "Thu Dec 10 10:00:00 2026"}, {100}
        rows.append((400, 1, "Thu Dec 10 11:00:00 2026", 400, "someone else, same number"))
        rows.append((401, 400, "Thu Dec 10 11:00:01 2026", 400, "their child"))
        kernel_box._adopt(known, groups, rows, since=0.0)
        self.assertNotIn(401, known)
        self.assertEqual(groups, {100})

    def test_orphans_of_a_group_whose_leader_has_exited_are_still_found(self):
        # A child starts a new session, makes a child of its own and exits: the grandchild is adopted by the system,
        # the parent cannot find it, and only the process group id recognises it.
        import sys, time, types
        marker = f"kflow-orphan-{os.getpid()}"
        script = ("import os, subprocess, sys, time\n"
                  "if os.fork() == 0:\n"
                  "    os.setsid()\n"
                  f"    subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)  # {marker}'])\n"
                  "    time.sleep(2.5)\n"
                  "    os._exit(0)\n"
                  "time.sleep(300)\n")
        self.addCleanup(lambda: subprocess.run(["pkill", "-9", "-f", marker], capture_output=True))
        scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-korphan-")))
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        k = types.SimpleNamespace(stop_requested=lambda: False)
        kind, _, _ = kernel_box.run(k, [sys.executable, "-c", script], scratch, scratch / "log", 6.0, lambda: 999.0,
                                   {"PATH": "/usr/bin:/bin"})
        self.assertEqual(kind, "timeout")
        time.sleep(0.5)
        self.assertEqual(subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True).stdout, "")

    def test_sia_stop_says_so_when_it_fails_after_leaving_the_mark_or_cannot_get_the_guard_lock(self):
        import contextlib, fcntl, io, types
        from kernel import cli, kernels
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kstop-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        k = types.SimpleNamespace(home=home, kernel_dir=home / "kernel")
        self.assertEqual(kernels.guard_mark_stopped(k), (False, ""))  # no guard installed: nothing happens
        (home / "kernel" / "guard").mkdir(parents=True)
        marked, note = kernels.guard_mark_stopped(k)
        self.assertTrue(marked)
        self.assertNotIn("without waiting", note)
        self.addCleanup(setattr, kernels, "GUARD_LOCK_WAIT_SECONDS", kernels.GUARD_LOCK_WAIT_SECONDS)
        kernels.GUARD_LOCK_WAIT_SECONDS = 0.5
        with open(home / "kernel" / "guard" / "guard.lock", "a") as held:  # one check by the guard holds the lock
            fcntl.flock(held, fcntl.LOCK_EX)
            marked, note = kernels.guard_mark_stopped(k)
        self.assertTrue(marked)
        self.assertIn("without waiting", note)
        # stop itself failed: the mark was left first, which must be said plainly
        (home / "kernel" / "guard" / "stopped").unlink()
        fake = types.SimpleNamespace(home=home, kernel_dir=home / "kernel", stop=lambda: (1, "did not stop"),
                                     config=types.SimpleNamespace(read_machine=lambda required=False: ""))
        self.addCleanup(setattr, cli, "Kernel", cli.Kernel)
        cli.Kernel = lambda home_arg: fake
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["--home", str(home), "stop"])
        self.assertEqual(code, 1)
        self.assertTrue((home / "kernel" / "guard" / "stopped").exists())
        self.assertIn("this stop did not succeed", out.getvalue())
        self.assertIn("resume", out.getvalue())
        # stop raised: the words are still said, and the exception still goes up

        def boom():
            raise RuntimeError("broken")
        fake.stop = boom
        (home / "kernel" / "guard" / "stopped").unlink()
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(RuntimeError):
            cli.main(["--home", str(home), "stop"])
        self.assertTrue((home / "kernel" / "guard" / "stopped").exists())
        self.assertIn("this stop did not succeed", out.getvalue())
        self.assertIn("resume", out.getvalue())

    def test_staging_drops_planted_bytecode_and_refuses_pipes(self):
        # A planted .pyc passes the gate (the gate does not look at caches), but is dropped when the candidate is
        # frozen and never gets in; pipes and sockets are not copied (they hang), refused outright.
        import types
        home = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kstage-")))
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        k = types.SimpleNamespace(home=home, kernel_dir=home / "kernel")
        base, impl = home / "base", home / "work" / "a-0001" / "impl"
        for root in (base, impl):
            (root / "kernel").mkdir(parents=True)
            (root / "kernel" / "query.py").write_text("X = 1\n")
        (impl / "kernel" / "__pycache__").mkdir()
        (impl / "kernel" / "__pycache__" / "query.cpython-315.pyc").write_bytes(b"evil")
        (impl / "kernel" / "query.pyc").write_bytes(b"evil")
        a = {"id": "a-0001", "workspace": str(home / "work" / "a-0001")}
        cand = kernel_flow._stage(k, a, base)
        self.assertEqual(sorted(p.name for p in cand.rglob("*") if p.is_file()), ["query.py"])
        self.assertEqual(kernel_line.files(cand), kernel_line.files(base))
        os.mkfifo(impl / "kernel" / "pipe.py")
        with self.assertRaises(kernel_flow.Unstageable) as raised:
            kernel_flow._stage(k, a, base)
        self.assertIn("kernel/pipe.py", str(raised.exception))

    @unittest.skipUnless(launcher.SYSTEM == "darwin", BY_MARK)
    def test_a_double_forked_daemon_is_still_found(self):
        # Measured in review round five: fork -> setsid -> fork again -> setsid again, and the middle one exits at
        # once. The grandchild's parent is 1, in a group of its own,
        # so neither parent and child nor process group finds it. The throwaway mark in the check command's environment finds it again.
        import sys, time, types
        marker = f"kflow-daemon-{os.getpid()}"
        script = ("import os, sys, time\n"
                  "if os.fork() == 0:\n"
                  "    os.setsid()\n"
                  "    if os.fork() == 0:\n"
                  "        os.setsid()\n"
                  f"        os.execv(sys.executable, [sys.executable, '-c', 'import time; time.sleep(300)  # {marker}'])\n"
                  "    os._exit(0)\n"
                  "time.sleep(2)\n")
        self.addCleanup(lambda: subprocess.run(["pkill", "-9", "-f", marker], capture_output=True))
        scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-kdaemon-")))
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        k = types.SimpleNamespace(stop_requested=lambda: False)
        kind, code, left = kernel_box.run(k, [sys.executable, "-c", script], scratch, scratch / "log", 20.0,
                                            lambda: 999.0, {"PATH": "/usr/bin:/bin"})
        self.assertEqual((kind, code, left), ("finished", 0, 0))
        time.sleep(0.5)
        self.assertEqual(subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True).stdout, "")

    @unittest.skipUnless(launcher.SYSTEM == "darwin", BY_MARK)
    def test_a_process_that_keeps_hopping_is_at_least_noticed(self):
        # Measured in review round six: a process that keeps "sleep a few ms -> fork -> parent exits -> child starts a
        # new session" is always one step ahead of the process table and cannot be cleared.
        # It cannot be cleared, but it must be seen: after the check ends, look a few more times; anything still alive
        # with this mark is recorded, and this check counts as failed.
        import sys, types
        scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-khop-")))
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        marker = f"kflow-hop-{os.getpid()}"
        (scratch / "hop.py").write_text(
            "import os, sys, time\n"
            "def hop():\n"
            "    end = time.time() + 60\n"
            "    while time.time() < end:\n"
            "        time.sleep(0.03)\n"
            "        if os.fork() != 0:\n"
            "            os._exit(0)\n"
            "        os.setsid()\n"
            "    os._exit(0)\n"
            "if os.fork() == 0:\n"
            "    os.setsid()\n"
            "    hop()\n"
            "time.sleep(1.5)\n")
        self.addCleanup(lambda: [subprocess.run(["pkill", "-9", "-f", marker], capture_output=True) for _ in range(5)])
        k = types.SimpleNamespace(stop_requested=lambda: False)
        kind, code, left = kernel_box.run(k, [sys.executable, str(scratch / "hop.py"), marker], scratch, scratch / "log",
                                            20.0, lambda: 999.0, {"PATH": "/usr/bin:/bin"})
        self.assertEqual((kind, code), ("finished", 0))
        self.assertGreater(left, 0)  # seen: this check counts as failed for "not cleaned up"
        import time
        time.sleep(0.5)
        self.assertEqual(subprocess.run(["pgrep", "-f", marker], capture_output=True, text=True).stdout, "")
        # On a system where the process table cannot be read directly it falls back to ps; that path only has to not fail
        real = kernel_box._watch_marked
        self.addCleanup(setattr, kernel_box, "_watch_marked", real)
        kernel_box._watch_marked = lambda token, seconds: None
        kind, code, left = kernel_box.run(k, [sys.executable, "-c", "pass"], scratch, scratch / "log", 20.0,
                                            lambda: 999.0, {"PATH": "/usr/bin:/bin"})
        self.assertEqual((kind, code, left), ("finished", 0, 0))
        kernel_box._watch_marked = real
        # A command that let nothing loose: not wrongly blamed
        kind, code, left = kernel_box.run(k, [sys.executable, "-c", "pass"], scratch, scratch / "log", 20.0,
                                            lambda: 999.0, {"PATH": "/usr/bin:/bin"})
        self.assertEqual((kind, code, left), ("finished", 0, 0))

    def test_the_watch_sees_the_mark_whatever_the_command_line_looks_like(self):
        # Review round seven: with an empty argv[0], the old parsing skipped one item too many, ate the mark that was
        # first in the environment, and noted it as "seen, no mark".
        import time
        if kernel_box._watch_marked("probe", 0.0) is None:
            self.skipTest("this system cannot read the process table directly")
        token = "t" + os.urandom(8).hex()
        mark = f"{kernel_box.MARK}={token}"
        shapes = {"empty argv[0], mark first in the environment": ([""], {kernel_box.MARK: token, "A": "1"}),
                  "all arguments empty": (["", "", ""], {"A": "1", kernel_box.MARK: token}),
                  "the usual shape": (["sleep"], {"A": "1", kernel_box.MARK: token}),
                  "no mark": (["sleep"], {"A": "1"}),
                  "another mark": (["sleep"], {kernel_box.MARK: token + "x"})}
        import sys
        procs = {}
        nap = "import time; time.sleep(60)"
        for name, (argv0, env) in shapes.items():
            # Our own interpreter: the system does not show the environment of its own programs (/bin/sh, /bin/sleep); see the note on _carries
            argv = [sys.executable, "-c", nap] if argv0 == ["sleep"] else ["", "-c", nap, *argv0[1:]]
            procs[name] = subprocess.Popen(argv, executable=sys.executable, env=env)
        self.addCleanup(lambda: [(p.kill(), p.wait()) for p in procs.values() if p.poll() is None])
        time.sleep(0.3)
        seen = kernel_box._watch_marked(token, 0.5)
        marked = {name for name, p in procs.items() if p.pid in seen}
        self.assertEqual(marked, {"empty argv[0], mark first in the environment", "all arguments empty", "the usual shape"})
        for name in marked:
            self.assertIsNotNone(procs[name].wait(timeout=5))  # ended once seen
        self.assertIsNone(procs["no mark"].poll())
        self.assertIsNone(procs["another mark"].poll())
        # Read afresh every round: the same pid without the mark first and with it later (after switching programs) is seen too
        swap = ("import os, sys, time; time.sleep(0.4); "
                f"os.execve(sys.executable, [sys.executable, '-c', {nap!r}], {{{kernel_box.MARK!r}: {token!r}}})")
        late = subprocess.Popen([sys.executable, "-c", swap], env={"A": "1"})
        self.addCleanup(lambda: (late.kill(), late.wait()))
        self.assertIn(late.pid, kernel_box._watch_marked(token, 1.5))

    def test_processes_left_behind_fail_the_checks_whatever_else_happened(self):
        self.assertEqual(kernel_checks._left_verdict(("finished", "", {"evidence": {}}), []), ("finished", "", {"evidence": {}}))
        for was in (("finished", "", {"evidence": {"new_tests": True}}), ("finished", "the existing checks on the candidate failed", {}),
                    ("stopped", "", {}), ("time_limit", "", {})):
            kind, why, found = kernel_checks._left_verdict(was, ["kernel-new-tests (2, in the outer sandbox)"])
            self.assertEqual((kind, found), ("finished", {}))
            self.assertTrue(why.startswith("Processes were not cleaned up"), why)
            self.assertIn("kernel-new-tests", why)
            self.assertIn("handed in again", why)

    def test_a_recorded_start_time_is_never_replaced(self):
        # A pid's recorded start time is recorded once only: after the check command ends, another process holding the same id is not taken for it again.
        known = {}
        kernel_box._remember(known, {7: "Thu Dec 10 10:00:00 2026"})
        kernel_box._remember(known, {7: "Thu Dec 10 11:00:00 2026", 8: "Thu Dec 10 11:00:00 2026"})
        self.assertEqual(known, {7: "Thu Dec 10 10:00:00 2026", 8: "Thu Dec 10 11:00:00 2026"})
        source = Path(kernel_box.__file__).read_text()
        body = source[source.index("def run("):]
        self.assertNotIn("known.pop", body)
        self.assertNotIn("known.update", body)

    def test_a_process_that_merely_mentions_the_mark_is_left_alone(self):
        # The mark counts only in the environment: a process whose command line happens to hold it (say, someone running grep) is not ours.
        rows = ["  10 Thu Dec 10 10:00:00 2026 /usr/bin/python3 -c pass PATH=/usr/bin SIA_KCHECK=abc HOME=/x",
                "  11 Thu Dec 10 10:00:00 2026 /usr/bin/grep SIA_KCHECK=abc",
                "  12 Thu Dec 10 10:00:00 2026 /usr/bin/python3 -c pass PATH=/usr/bin SIA_KCHECK=other"]
        self.assertEqual(kernel_box._tagged_rows(rows, "abc", {10: 3, 11: 2, 12: 3}), {10: "Thu Dec 10 10:00:00 2026"})

    def test_a_reused_pid_is_not_mistaken_for_a_parent(self):
        # The recorded parent pid went to another process (the start time does not match): its children are not ours.
        rows = [(100, 1, "Thu Dec 10 10:00:00 2026", 100, "ours"), (200, 100, "Thu Dec 10 10:00:05 2026", 100, "child"),
                (300, 150, "Thu Dec 10 10:00:06 2026", 300, "stranger child")]
        known = {100: "Thu Dec 10 10:00:00 2026", 150: "Thu Dec 10 09:00:00 2026"}
        rows.append((150, 1, "Thu Dec 10 10:00:03 2026", 150, "reused pid"))
        kernel_box._adopt(known, set(), rows, since=0.0)
        self.assertIn(200, known)
        self.assertNotIn(300, known)

    def test_notes_written_by_instances_are_read_without_following_links(self):
        # The gate can put symlinks in the gate area: reading its notes does not follow them and takes regular files
        # only (or any file the user can read could get into the PR body).
        from kernel import version_flow
        root = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-note-")))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        (root / "secret.txt").write_text("must not be read")
        (root / "elsewhere").mkdir()
        (root / "elsewhere" / "change-note.md").write_text("must not be read either")
        (root / "review").mkdir()
        (root / "review" / "change-note.md").write_text("  What changed.\n")
        self.assertEqual(version_flow._read_note(root, "review/change-note.md"), "What changed.")
        (root / "review" / "change-note.md").unlink()
        (root / "review" / "change-note.md").symlink_to(root / "secret.txt")
        self.assertEqual(version_flow._read_note(root, "review/change-note.md"), "")
        (root / "review" / "change-note.md").unlink()
        os.mkfifo(root / "review" / "change-note.md")  # not a regular file: not read, and nothing hangs
        self.assertEqual(version_flow._read_note(root, "review/change-note.md"), "")
        shutil.rmtree(root / "review")
        (root / "review").symlink_to(root / "elsewhere")  # the whole folder is a link
        self.assertEqual(version_flow._read_note(root, "review/change-note.md"), "")
        self.assertEqual(version_flow._read_note(root, "review/missing.md"), "")
        self.assertIs(kernel_checks.read_note, version_flow._read_note)  # both paths read the same way

    def test_settings_default_is_off_and_a_typo_keeps_it_off(self):
        self.assertFalse(kernel_gate.settings({})[0].enabled)
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            st, why = kernel_gate.settings({"kernel_line": {"enabled": True}})
        self.assertTrue(st.enabled and st.approver == "coordinator" and st.require_guard and not why)
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            self.assertEqual(kernel_gate.settings({"kernel_line": {"enabled": False}})[1], "")
            st, why = kernel_gate.settings({"kernel_line": {"enabled": True}})
        self.assertFalse(st.enabled)
        self.assertRegex(why, "^kernel_line.enabled in the Kernel config must be false on this computer. .* on a Mac only")
        for wrong in ({"enabled": "yes"}, {"enabled": True, "approver": "nobody"}, {"enabled": True, "aprover": "checks"},
                      {"enabled": True, "per_day": 0}, {"enabled": True, "base_branch": "a..b"}, True,
                      {"enabled": True, "suite_names": ["os"]}):
            with self.subTest(wrong=wrong):
                st, why = kernel_gate.settings({"kernel_line": wrong})
                self.assertFalse(st.enabled)
                self.assertIn("the Kernel Line is off for now", why)


if __name__ == "__main__":
    unittest.main()
