"""The second batch: rules for the swap segment and for dispatch (Orders #100, #90, and things the live runs showed).

- A follow-up Order is dispatched only after the Run that filed it is swapped in; if that one is not swapped in, the
approval is withdrawn (#100);
- a candidate that touched Kernel files is handed back to the implementer to fix, and refused only if it still touches
them after the hand-back;
- a conflicting file already deleted in the current version: say which version deleted it;
- the decision maker's answers go with every later material for the implementer and the reviewer;
- a candidate that changes only docs/research skips the self-change check (#90);
- the queue line does not list closed issues;
- "someone else's change is gone" has its own count, a merge conflict hand-back lists the gone lines early, and one
handed back for a merge is swapped in first after it passes review again (a-0064).

Fake agents and a fake GitHub only. Rerun with one command: python3 -m unittest tests.test_landing_rules -v
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
import unittest
from pathlib import Path

from kernel import landing, runs, supervisor, version_flow, versions
from tests.test_parallel import Case as ParallelCase, impl_writes, reviewer_note


def reviewer_files_issue(n: int, title: str) -> dict:
    note = reviewer_note(n)
    note["turns"] = [note["turns"][0], {"result": {"file_issue": {"title": title, "body": "Work to do later."}}},
                     {"result": {"done": True}}]
    return note


class Case(ParallelCase):
    def kernel(self) -> supervisor.Kernel:
        return supervisor.Kernel(self.home.path)

    def wait(self, cond, what: str, timeout: float = 120) -> None:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.2)
        self.fail(f"Never came: {what}")


# ====================================================================== #100 a follow-up waits for its source Run to
# be swapped in

class FollowUpsWaitForTheirSource(Case):
    def test_follow_up_is_held_until_its_source_lands_then_dispatched(self):
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=3), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: reviewer_files_issue(1, "follow-up"), 2: reviewer_note(2)}, parallel=2)
        self.approve(1)
        p = self.home.background("serve", "--until-idle")
        self.wait(lambda: any(i["number"] == 2 for i in self.home.gh.list_issues()), "Run 1 files a follow-up")
        self.home.sia("approve", "2")
        a1 = self.home.attempts()[0]
        if a1["status"] == "running" or a1.get("phase") != "done":
            self.assertIn("#2 (waits for Run 1)", self.home.sia("status", "--all").stdout)
        out, err = p.communicate(timeout=300)
        self.assertNotIn("Traceback", out + err)
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual(by_item[1]["status"], "succeeded")
        self.assertEqual(by_item[2]["status"], "succeeded")
        ev = self.home.events()
        installed = next(i for i, e in enumerate(ev) if e["event"] == "version_installed" and e["attempt"] == by_item[1]["id"])
        started = next(i for i, e in enumerate(ev) if e["event"] == "attempt_started" and e.get("item") == 2)
        self.assertLess(installed, started)

    def test_follow_up_of_a_source_that_did_not_land_loses_its_approval(self):
        failing = impl_writes({"sia/one.py": "X = 1\n"}, sleep=2)
        failing["turns"][-1] = {"result": {"give_up": "cannot do it"}}
        review = reviewer_files_issue(1, "follow-up")
        review["turns"][0] = {"result": {"verdict": "fail", "report": "no good"}}
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}, sleep=2), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: review, 2: reviewer_note(2)}, parallel=2)
        self.approve(1)
        k = self.kernel()
        # Pretend directly: Run 1 filed #2, the decision maker approved it, then Run 1 failed.
        self.home.gh.create_issue("follow-up", "Work to do later.")
        from kernel import desks
        self.home.sia("approve", "2")
        desks.Items(k.kernel_dir).set_source(2, "a-0001")
        self.home.setup({1: failing, 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: review, 2: reviewer_note(2)}, parallel=2)
        self.serve(expect=0)
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual(by_item[1]["status"], "failed")
        self.assertNotIn(2, by_item)
        self.assertFalse(desks.Items(k.kernel_dir).get(2)["approved"])
        withdrawn = self.home.events("approval_withdrawn")
        self.assertIn("the version it depends on was not swapped in", withdrawn[0]["why"])


class FollowUpsApprovedByAccept(Case):
    """The two in the live runs (a-0094, a-0095): a follow-up approved through the reviewer's triage suggestion and
    the decision maker's accept,
    and a follow-up an old Kernel filed without recording its source: both wait for the source Run to be swapped in."""

    def test_follow_up_approved_through_the_triage_suggestion_waits_too(self):
        review = reviewer_files_issue(1, "follow-up")
        review["turns"].insert(2, {"result": {"suggest_label": {"issue": 2, "label": "ready-for-agent",
                                                                 "note": "fine to do"}}})
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"}), 2: impl_writes({"sia/two.py": "Y = 1\n"})},
                        reviewers={1: review, 2: reviewer_note(2)}, parallel=2)
        self.approve(1)
        self.serve()
        by_item = {a["item"]["number"]: a for a in self.home.attempts()}
        self.assertEqual((by_item[1]["status"], by_item[2]["status"]), ("succeeded", "succeeded"))
        self.assertTrue(any(e["issue"] == 2 for e in self.home.events("item_approved")))
        ev = self.home.events()
        installed = next(i for i, e in enumerate(ev) if e["event"] == "version_installed" and e["attempt"] == by_item[1]["id"])
        started = next(i for i, e in enumerate(ev) if e["event"] == "attempt_started" and e.get("item") == 2)
        self.assertLess(installed, started)

    def test_follow_up_without_a_recorded_source_is_found_in_the_records(self):
        from kernel import desks, order_queue
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        self.approve(1)
        k = self.kernel()
        cfg, _ = k.config.startable(k)
        a = landing.start(k, "the one that files a follow-up", cfg)
        n = self.home.gh.create_issue("follow-up", "Work to do later.")
        # An old Kernel records this too.
        k.record.event("kernel_op", a["id"], op="file_issue", ok=True, data={"issue": n}, output="")
        self.home.sia("approve", str(n))
        rec = desks.Items(k.kernel_dir).get(n)
        self.assertNotIn("source", rec)
        self.assertEqual(order_queue.source_state(k, n, rec)[0], "waiting")
        self.assertIn(f"#{n} (waits for Run {a['number']})", self.home.sia("status", "--all").stdout)
        # Approved by the decision maker after that Run failed: done knowingly, so the approval is not withdrawn.
        k.runs.end_segment(a, runs.Finished.failed("test"))
        time.sleep(1.1)
        self.home.sia("approve", str(n))
        rec = desks.Items(k.kernel_dir).get(n)
        self.assertFalse(order_queue.source_holds(desks.sia(k), n, rec))
        self.assertTrue(desks.Items(k.kernel_dir).get(n)["approved"])


# ====================================================================== touching Kernel files: hand back first

class KernelFilesAreHandedBack(Case):
    def test_touching_a_kernel_file_is_handed_back_and_fixed(self):
        wrong = impl_writes({"docs/adr/0099-my-decision.md": "# My decision\n", "sia/x.py": "X = 1\n"})
        wrong["when_prompt"] = {"Kernel note: this change touches the Kernel's files": {"turns": [
            {"delete_files": ["docs/adr/0099-my-decision.md"],
             "write_files": {"docs/adr/1001-my-decision.md": "# My decision\n"}, "commit": "renumber",
             "result": {"handoff": "review"}},
            {"result": {"done": "done"}}]}}
        self.home.setup({1: wrong}, parallel=2)
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertTrue(self.home.events("kernel_files_handed_back"))
        tree = self.home.store().tree(self.home.store().current())
        self.assertTrue((tree / "docs/adr/1001-my-decision.md").is_file())
        self.assertFalse((tree / "docs/adr/0099-my-decision.md").exists())

    def test_still_touching_after_the_hand_back_is_rejected(self):
        wrong = impl_writes({"docs/adr/0099-my-decision.md": "# My decision\n"})
        self.home.setup({1: wrong}, parallel=2)
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "failed")
        self.assertIn("sent back to Implement once already, and it still touched them", a["reason"])


# ====================================================================== both sides see the decision maker's answers

class AnswersReachBothSides(Case):
    def test_reviewer_sees_the_answer_given_to_the_implementer(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"}, ask="Should X equal 1?")}, parallel=2,
                        decision={"kind": "fake", "answers": ["Yes, X must equal 1."]})
        self.approve(1)
        self.serve()
        reviewer = [c for c in self.home.calls() if c["role"] == "reviewer"]
        self.assertTrue(reviewer)
        self.assertIn("[Kernel: the decision-maker's answers on this Order", reviewer[0]["prompt"])
        self.assertIn("Yes, X must equal 1.", reviewer[0]["prompt"])
        self.assertEqual(self.home.attempts()[0]["answers"][0]["answer"], "Yes, X must equal 1.")


# ====================================================================== #90 only research notes: no self-change check

class ResearchOnlySkipsTheSelfCheck(Case):
    def test_research_only_candidate_lands_without_the_self_check(self):
        self.home.setup({1: impl_writes({"docs/research/topic.md": "# Research\n"})}, parallel=2)
        self.approve(1)
        self.serve()
        a = self.home.attempts()[0]
        self.assertEqual(a["status"], "succeeded", a["reason"])
        self.assertIn("there was no self-change check", a["reason"])
        self.assertFalse(self.home.events("self_check_started"))
        self.assertTrue(self.home.events("self_check_skipped"))
        from kernel import query
        self.assertFalse(query.versions(self.home.path)[-1].self_check)

    def test_one_more_code_file_brings_the_self_check_back(self):
        self.home.setup({1: impl_writes({"docs/research/topic.md": "# Research\n", "sia/x.py": "X = 1\n"})}, parallel=2)
        self.approve(1)
        self.serve()
        self.assertTrue(self.home.events("self_check_started"))
        from kernel import query
        self.assertTrue(query.versions(self.home.path)[-1].self_check)


# ====================================================================== the queue line does not list closed issues

class ClosedIssuesLeaveTheQueue(Case):
    def test_closed_approved_issue_is_dropped_from_the_queue(self):
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        n = self.approve(1)[0]
        extra = self.home.file_and_approve(title="closed by hand")
        self.home.gh.close(extra, "the decision maker closed it by hand")
        self.assertIn(f"#{extra}", self.home.sia("status", "--all").stdout)
        self.serve()
        status = self.home.sia("status", "--all").stdout
        self.assertNotIn(f"#{extra}", status.split("\n\n")[1] if "\n\n" in status else status)
        self.assertTrue(any(e["issue"] == extra for e in self.home.events("approval_cleared")))
        self.assertEqual([a["item"]["number"] for a in self.home.attempts()], [n])


# ====================================================================== rules of the swap segment (straight on the
# version store)

class LandingRules(Case):
    """Set up a version store and a Run stopped at the swap segment in a real home, and call the swap segment's code
    directly."""

    def setUp(self) -> None:
        super().setUp()
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        self.k = self.kernel()
        self.cfg, _ = self.k.config.startable(self.k)
        self.st = versions.VersionStore(self.k.kernel_dir)

    def version(self, files: dict, delete: tuple[str, ...] = ()) -> int:
        """Change a few files on the current version and store it as a new version."""
        tmp = self.home.path / "tmp-tree" / "tree"  # install deletes its parent directory
        shutil.rmtree(tmp.parent, ignore_errors=True)
        tmp.parent.mkdir()
        self.st.fresh_copy(tmp, self.st.current())
        for rel, text in files.items():
            (tmp / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp / rel).write_text(text)
        for rel in delete:
            (tmp / rel).unlink()
        return self.st.install(tmp, "test", "0", "t", self.st.current())

    def attempt_with_candidate(self, files: dict, delete: tuple[str, ...] = ()) -> dict:
        a = landing.start(self.k, "test", self.cfg)
        impl = Path(a["workspace"]) / "impl"
        for rel, text in files.items():
            (impl / rel).parent.mkdir(parents=True, exist_ok=True)
            (impl / rel).write_text(text)
        for rel in delete:
            (impl / rel).unlink()
        cand = self.st.stage(a["id"], impl)
        from kernel import ownership
        ownership.strip(cand)
        a.update(status="succeeded", phase="verify", change_note="test", work_calls=0)
        self.k.runs.save(a)
        return a

    def seed(self) -> None:
        self.k.lock()
        from kernel import version_flow as vf
        vf.prepare(self.k, {"workspace": str(self.home.path / "work" / "seed")}, self.cfg)

    def test_conflict_on_a_file_the_running_version_deleted_says_which_version(self):
        self.seed()
        base = self.version({"sia/old.py": "A = 1\n"})
        a = self.attempt_with_candidate({"sia/old.py": "A = 2\n"})
        a["base_version"] = base
        self.version({"sia/other.py": "B = 1\n"})
        gone = self.version({}, delete=("sia/old.py",))
        version_flow._catch_up(self.k, a)
        self.assertEqual(a["phase"], "work")
        self.assertIn(f"- sia/old.py (version {gone} deleted this file, and you changed it.", a["merge_note"])
        self.assertTrue(a["landing_priority"])

    def test_conflict_hand_back_also_lists_lines_of_others_that_look_lost(self):
        self.seed()
        base = self.version({"sia/a.py": "A = 1\n", "sia/b.py": "B = 1\n"})
        a = self.attempt_with_candidate({"sia/a.py": "A = 2\n"}, delete=("sia/b.py",))  # deleted b.py
        a["base_version"] = base
        self.version({"sia/a.py": "A = 3\n", "sia/b.py": "B = 1\nOTHER = 5\n"})  # someone else added a line to b.py
        version_flow._catch_up(self.k, a)
        self.assertIn("Kernel note: merge conflict.", a["merge_note"])
        self.assertIn("These lines of theirs are gone from the merge", a["merge_note"])
        self.assertIn("A = 3", a["merge_note"])  # someone else's line in a file that does not merge
        self.assertIn("sia/b.py", a["overwrite_pending"])  # a file someone else changed and you deleted

    def test_overwrite_is_handed_back_even_after_merge_hand_backs_ran_out(self):
        self.seed()
        base = self.version({"sia/b.py": "B = 1\n"})
        a = self.attempt_with_candidate({"sia/b.py": "B = 2\n"})
        a.update(base_version=base, merge_rounds=landing.MAX_HAND_BACKS, first_base=base)
        cand = self.st.candidates / a["id"] / "tree"
        out = version_flow._overwrite_found(self.k, a, self.st, cand, base, {"sia/b.py": ["B = 1"]})
        self.assertIsNone(out)  # handed back, not refused
        self.assertEqual((a["overwrite_rounds"], a["merge_rounds"]), (1, landing.MAX_HAND_BACKS))
        self.assertEqual(a["phase"], "work")
        a2 = self.attempt_with_candidate({"sia/b.py": "B = 2\n"})
        a2.update(base_version=base, overwrite_rounds=version_flow.MAX_OVERWRITE_HAND_BACKS)
        cand = self.st.candidates / a2["id"] / "tree"
        code, _ = landing.settle(self.k, a2, version_flow.LINE,
                                 version_flow._overwrite_found(self.k, a2, self.st, cand, base, {"sia/b.py": ["B = 1"]}))
        self.assertEqual(code, runs.EXIT_FAILED)

    def test_priority_attempt_goes_right_behind_the_one_landing_now(self):
        line_file = self.k.kernel_dir / "state" / "landing.json"
        line_file.parent.mkdir(parents=True, exist_ok=True)
        import os
        line_file.write_text(json.dumps([{"attempt": "a-0101", "pid": os.getpid()},
                                         {"attempt": "a-0102", "pid": os.getpid()}]))
        self.addCleanup(line_file.unlink, missing_ok=True)
        self.k.worker = True
        self.k.stop_switch.write_text("all")  # do not really wait: stop once it is queued
        a = landing.start(self.k, "test", self.cfg)
        a["landing_priority"] = True
        with version_flow._landing_turn(self.k, a) as turn:
            self.assertFalse(turn)
        ev = self.home.events("landing_priority")
        self.assertEqual(ev[-1]["ahead"], ["a-0101"])


if __name__ == "__main__":
    unittest.main()


# ====================================================================== limits and resume while SIA runs as a service
# (lesson of live run a-0080)

class LimitsWhileServing(Case):
    def set_limits(self, **values) -> None:
        f = self.home.kernel / "config.json"
        cfg = json.loads(f.read_text())
        cfg["limits"].update(values)
        f.write_text(json.dumps(cfg, ensure_ascii=False))

    def resident(self) -> subprocess.Popen:
        p = self.home.background("serve")
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.poll() is None and p.wait()))
        return p

    def stop_resident(self, p: subprocess.Popen) -> None:
        self.home.sia("stop")
        out, err = p.communicate(timeout=120)
        self.assertNotIn("Traceback", out + err)

    def test_resume_while_serving_hands_the_run_to_the_dispatcher(self):
        costly = impl_writes({"sia/x.py": "X = 1\n"})
        costly["turns"][0]["cost"] = 0.6
        self.home.setup({1: costly}, parallel=2,
                        limits_={"per_attempt_usd": 0.5, "per_attempt_minutes": 30, "total_usd": 50})
        self.approve(1)
        self.serve(expect=3)
        self.assertEqual(self.home.attempts()[0]["status"], "limit_reached")
        self.set_limits(per_attempt_usd=10)
        p = self.resident()
        time.sleep(1)  # let the resident SIA take the run lock first
        r = self.home.sia("resume", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("handed to it to resume", r.stdout)
        self.wait(lambda: self.home.attempts()[0]["status"] == "succeeded"
                  and self.home.attempts()[0].get("phase") == "done", "resume finished")
        self.stop_resident(p)
        self.assertTrue(self.home.events("resume_requested"))
        self.assertEqual(self.home.attempts()[0]["resumes"], 1)


# ====================================================================== checks before review (a-0092 / #210's Kernel
# change request)

class ChecksBeforeReview(Case):
    """The Workflow uses {"op": "run_checks"} to have the Kernel run the repo's own checks on the work copy in the
    sandbox, and gets pass or fail and the cut output."""

    def test_run_checks_reports_pass_and_fail_and_leaves_the_work_area_alone(self):
        from kernel import ops, review_copy
        self.home.setup({1: impl_writes({"sia/one.py": "X = 1\n"})}, parallel=2)
        k = self.kernel()
        cfg, _ = k.config.startable(k)
        a = landing.start(k, "try the checks", cfg)
        impl = Path(a["workspace"]) / "impl"
        entry = ops.perform(k, a, {"op": "run_checks", "step": "precheck"})
        self.assertTrue(entry["ok"], entry)
        self.assertTrue(entry["data"]["passed"], entry)
        self.assertIn("Ran ", entry["data"]["output"])
        (impl / "sia" / "test_broken.py").write_text(
            "import unittest\n\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.fail('broken')\n")
        entry = ops.perform(k, a, {"op": "run_checks"})
        self.assertTrue(entry["ok"])
        self.assertFalse(entry["data"]["passed"])
        self.assertIn("failed", entry["data"]["summary"])
        self.assertLessEqual(len(entry["data"]["output"]), review_copy.PRECHECK_OUTPUT_CHARS)
        # The work copy was not touched, and the copy was cleaned up.
        self.assertTrue((impl / "sia" / "test_broken.py").exists())
        self.assertFalse((Path(a["workspace"]).parent / f"{a['id']}-precheck").exists())
