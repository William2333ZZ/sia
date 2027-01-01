"""New Orders approved while SIA runs, free slots filled at once; GitHub briefly unreachable when taking Orders (locked Order #39).

Fake agents and fake GitHub only. The fake GitHub's "fail" makes the next few reads fail like a network blip.

Rerun with one command: python3 -m unittest tests.test_approve_while_serving -v
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest

from tests.test_parallel import Case, Home, impl_writes, t


def plain(r) -> str:
    return r.stdout + r.stderr


class ApproveWhileServing(Case):
    def _approve_second_while_first_runs(self, parallel):
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"}, sleep=3),
                         2: impl_writes({"sia/two.py": "B = 2\n"})}, parallel=parallel)
        self.approve(1)
        proc = self.home.background("serve", "--until-idle")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: any(a["status"] == "running" for a in self.home.attempts()))
        n = self.home.gh.create_issue("Order 2", "Acceptance: item 2.")
        r = self.home.sia("approve", str(n))
        self.assertEqual(r.returncode, 0, plain(r))
        self.assertIn(f"#{n} approved and locked", r.stdout)
        self.assertNotIn("SIA is not running", r.stdout)
        out, err = proc.communicate(timeout=300)
        self.assertEqual(proc.returncode, 0, out + err)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("#1", out)
        self.assertIn(f"#{n}", out)
        files = self.home.running_files()
        self.assertEqual(files["sia/one.py"], "A = 1\n")
        self.assertEqual(files["sia/two.py"], "B = 2\n")
        return {a["item"]["number"]: a["id"] for a in self.home.attempts()}

    def test_parallel_free_slot_is_filled_by_an_item_approved_while_serving(self):
        ids = self._approve_second_while_first_runs(parallel=2)
        started = {e["attempt"]: t(e) for e in self.home.events("attempt_started")}
        ended = {e["attempt"]: t(e) for e in self.home.events("attempt_ended")}
        # Order 2 started while Order 1 was not done yet: the free slot was filled at once, without waiting for the whole round.
        self.assertLess(started[ids[2]], ended[ids[1]])

    def test_sequential_serve_also_picks_up_an_item_approved_while_serving(self):
        ids = self._approve_second_while_first_runs(parallel=None)
        started = {e["attempt"]: t(e) for e in self.home.events("attempt_started")}
        ended = {e["attempt"]: t(e) for e in self.home.events("attempt_ended")}
        self.assertLessEqual(ended[ids[1]], started[ids[2]])  # parallel count 1: one at a time, on in the same round
        self.assertEqual(len(self.home.events("serve_started")), 1)


class ResidentQueue(Case):
    """serve stays like a task queue: it does not exit when the queue is empty, waits for new approvals, and `sia stop` stops it."""

    def test_idle_serve_waits_for_new_approvals_and_stops_on_request(self):
        self.stays_until_stopped(2)

    def test_so_it_does_in_a_home_with_one_place(self):
        self.stays_until_stopped(None)

    def stays_until_stopped(self, parallel: int | None) -> None:
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"}), 2: impl_writes({"sia/two.py": "B = 2\n"})},
                        parallel=parallel)
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: self.home.events("idle_waiting"))
        time.sleep(2)
        self.assertIsNone(proc.poll(), "the queue is empty; serve must not exit")
        self.assertEqual(len(self.home.events("idle_waiting")), 1)  # idle is reported once, not again and again
        status = self.home.sia("status", "--all").stdout
        self.assertIn(f"Slots: 0 busy of {parallel or 1}. No Orders are queued.", status)
        self.assertIn("Nothing is running: picking is off, so only an Order you approve starts work.", status)
        again = self.home.sia("serve")
        self.assertEqual((again.returncode, "already runs in this home" in again.stdout), (2, True), again.stdout)

        file = self.home.kernel / "config.json"  # something agents need is gone: the dispatcher now starts nothing
        good = file.read_text()
        file.write_text(json.dumps({**json.loads(good), "tools": {"git": "/no/such/git"}}))
        why = [x for x in self.home.sia("status", "--all").stdout.splitlines() if x.startswith("Nothing is running")]
        self.assertEqual(len(why), 1)
        self.assertIn("tools cannot name git", why[0])
        file.write_text(good)

        self.approve(1)  # approved while idle: taken at once
        self.home.wait_for(lambda: len(self.home.events("idle_waiting")) == 2)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 2)
        self.assertEqual(self.home.running_files()["sia/two.py"], "B = 2\n")

        r = self.home.sia("stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, out + err)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("Stopped:", out)
        self.assertFalse((self.home.kernel / "state" / "stop").exists())

    def test_status_shows_busy_slots_and_the_queue(self):
        self.home.setup({n: impl_writes({f"sia/s{n}.py": "X = 1\n"}, sleep=60) for n in (1, 2, 3)}, parallel=2)
        numbers = self.approve(3)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: len([a for a in self.home.attempts() if a["status"] == "running"]) == 2)
        status = self.home.sia("status", "--all").stdout
        self.assertIn(f"Slots: 2 busy of 2. Approved Orders waiting for a slot: 1 (#{numbers[2]}).", status)
        self.assertNotIn("Nothing is running", status)
        self.assertEqual(self.home.sia("stop").returncode, 0)
        proc.communicate(timeout=60)


class DispatcherRestart(Case):
    def test_restarted_serve_takes_over_running_slots_and_fills_free_ones(self):
        # Seen in the live system: the dispatcher exited on a GitHub EOF and left slots still running; a restarted serve must not be blocked by them (#39).
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"}, sleep=6),
                         2: impl_writes({"sia/two.py": "B = 2\n"})}, parallel=2)
        self.approve(1)
        first = self.home.background("serve")
        self.addCleanup(first.kill)
        self.home.wait_for(lambda: self.home.events("call_started"))
        first.kill()  # only the dispatcher is killed; the supervisors it started go on
        first.wait()
        self.approve(1)
        r = self.serve()
        self.assertEqual(self.home.events("workers_adopted")[0]["attempts"], [self.home.attempts()[0]["id"]])
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 2)
        ids = {a["item"]["number"]: a["id"] for a in self.home.attempts()}
        started = {e["attempt"]: t(e) for e in self.home.events("attempt_started")}
        ended = {e["attempt"]: t(e) for e in self.home.events("attempt_ended")}
        self.assertLess(started[ids[2]], ended[ids[1]])  # the free slot was filled without waiting for the taken-over Order to finish
        files = self.home.running_files()
        self.assertEqual((files["sia/one.py"], files["sia/two.py"]), ("A = 1\n", "B = 2\n"))


class LandingInLine(Case):
    """Runs done with review queue for "merge -> candidate check -> self-change check -> swap in", one at a time (#39 follow-up)."""

    def slow_self_check(self, seconds: float) -> None:
        cfg_file = self.home.kernel / "config.json"
        cfg = json.loads(cfg_file.read_text())
        cfg["agent"]["behaviors"]["implementer"]["turns"][0]["sleep"] = seconds
        cfg_file.write_text(json.dumps(cfg, ensure_ascii=False))

    def test_stop_reaches_attempts_waiting_in_line_and_resume_lands_them(self):
        self.home.setup({n: impl_writes({f"sia/s{n}.py": f"X = {n}\n"}) for n in (1, 2)}, parallel=2)
        self.slow_self_check(5)
        self.approve(2)
        proc = self.home.background("serve", "--until-idle")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: self.home.events("landing_queued"))
        self.assertIn("queued to swap versions", self.home.sia("status", "--all").stdout)
        queued = self.home.events("landing_queued")[0]["attempt"]
        self.assertEqual(self.home.sia("stop").returncode, 0)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 3, out + err)
        statuses = {a["id"]: a["status"] for a in self.home.attempts()}
        self.assertEqual(statuses[queued], "stopped")
        self.assertFalse(self.home.events("self_check_started") and any(
            e["attempt"] == queued for e in self.home.events("self_check_started")))  # no check started while queued
        self.assertFalse((self.home.kernel / "state" / "stop").exists())

        self.slow_self_check(0)
        r = self.home.sia("resume", timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded"] * 2)
        files = self.home.running_files()
        self.assertEqual((files["sia/s1.py"], files["sia/s2.py"]), ("X = 1\n", "X = 2\n"))
        self.assertEqual(len([e for e in self.home.events("self_check_started") if e["attempt"] == queued]), 1)

    def test_a_holder_that_died_does_not_block_the_line(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"})}, parallel=2)
        line = self.home.kernel / "state" / "landing.json"
        line.parent.mkdir(parents=True, exist_ok=True)
        namesake = {"attempt": "a-9998", "pid": os.getpid(), "began": {str(os.getpid()): "0.000000"}}  # its number is another process's by now
        line.write_text(json.dumps([{"attempt": "a-9999", "pid": dead.pid}, namesake]))
        self.approve(1)
        r = self.serve()
        self.assertIn("Done this round: #1", r.stdout)
        self.assertEqual(json.loads(line.read_text()), [])


class GitHubBlips(Case):
    def test_two_failures_then_success_serve_finishes_normally(self):
        for parallel in (None, 2):
            with self.subTest(parallel=parallel):
                self.home = Home()
                self.addCleanup(self.home.cleanup)
                self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"})}, parallel=parallel)
                self.approve(1)
                self.home.gh.fail_next("list_issues", 2)
                r = self.serve(expect=0)
                self.assertIn("Done this round: #1", r.stdout)
                self.assertFalse(self.home.events("github_unavailable"))

    def test_github_down_stops_in_plain_words_without_traceback(self):
        for parallel in (None, 2):
            with self.subTest(parallel=parallel):
                self.home = Home()
                self.addCleanup(self.home.cleanup)
                self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"})}, parallel=parallel)
                self.approve(1)
                self.home.gh.fail_next("list_issues", -1)
                r = self.serve(expect=3)
                self.assertIn("GitHub could not be reached while taking an Order, even after several retries", r.stdout)
                self.assertTrue(self.home.events("github_unavailable"))
                self.assertFalse(self.home.attempts())

    def test_parallel_dispatcher_keeps_running_slots_through_a_github_outage(self):
        self.home.setup({1: impl_writes({"sia/one.py": "A = 1\n"}, sleep=4),
                         2: impl_writes({"sia/two.py": "B = 2\n"})}, parallel=2)
        self.approve(1)
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(lambda: any(a["status"] == "running" for a in self.home.attempts()))
        self.home.gh.fail_next("list_issues", -1)
        n = self.home.gh.create_issue("Order 2", "Acceptance: item 2.")
        self.assertEqual(self.home.sia("approve", str(n)).returncode, 0)  # approval makes the dispatcher look at once, and it hits the outage
        def said(what: str) -> int:
            return json.dumps(self.home.decision_log(), ensure_ascii=False).count(what)
        self.home.wait_for(lambda: said("SIA cannot see whether there is new work"), 150)
        self.home.wait_for(lambda: self.home.events("github_unavailable"), 150)
        self.home.wait_for(lambda: self.home.running_files().get("sia/one.py") == "A = 1\n", 150)  # the Order in progress is swapped in as usual
        self.home.wait_for(lambda: [a["status"] for a in self.home.attempts()] == ["succeeded"], 60)
        # The resident dispatcher does not stop because GitHub is unreachable: with no work in progress it keeps trying,
        # says so once, and dispatches again by itself when GitHub is back.
        time.sleep(45)  # at least one more try
        self.assertIsNone(proc.poll(), "must not exit by itself")
        self.assertEqual((said("SIA cannot see whether there is new work"), said("The queue is empty")), (1, 0))
        self.home.gh.fail_next("list_issues", 0)
        self.home.wait_for(lambda: [a["status"] for a in self.home.attempts()] == ["succeeded"] * 2, 120)
        self.assertEqual((said("GitHub can be reached again"), len(self.home.events("github_unavailable"))), (1, 1))
        self.home.sia("stop")
        out, err = proc.communicate(timeout=60)
        self.assertNotIn("Traceback", out + err)


if __name__ == "__main__":
    unittest.main()
