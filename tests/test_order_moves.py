"""What a person does with one Order besides approving it: `sia order drop / hold / back / first`, and `sia approve --note`.

Fake agents, a fake GitHub and the local queue. The tests call the commands, while SIA runs and while it does not, and
look at what the person reads, the issue, and the Order's record.

Rerun with one command: bin/test tests.test_order_moves
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from unittest import mock

from kernel import (decision, desks, dispatch, github_channel, keeper, kernel_approval, kernel_flow, landing, order_moves, order_ops,
                    order_queue, picking, project_flow, runs, service, workflow_host)
from kernel.github_channel import FakeGitHub, LocalGitHub
from kernel.records import exactly_now
from kernel.supervisor import Kernel
from tests import test_keeper, test_picking, test_queues
from tests.test_gates import FAILS
from tests.test_parallel import impl_writes

CLI = {"kind": "cli"}
ASKS = impl_writes({"sia/asks.py": "A = 1\n"}, ask="which colour?")


def writes(n: int, **more) -> dict:
    return impl_writes({f"sia/n{n}.py": f"X = {n}\n"}, **more)


class Case(test_queues.Case):
    def config(self, **values) -> None:
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), **values}))

    def said(self, *args: str, expect: int = 0) -> str:
        r = self.home.sia(*args)
        self.assertEqual(r.returncode, expect, r.stdout + r.stderr)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r.stdout

    def order(self, move: str, order, *why: str, expect: int = 0) -> str:
        return self.said("order", move, str(order), *why, expect=expect)

    def record(self, n: int) -> dict:
        return json.loads((self.home.kernel / "state" / "items.json").read_text()).get(str(n), {})

    def ended(self, n: int) -> tuple[str, str | None]:
        issue = self.home.gh.get_issue(n)
        return issue["state"], issue["state_reason"]

    def run_on(self, order) -> dict:
        """The last Run on this Order."""
        at = desks.parse(str(order))
        return [a for a in self.home.attempts() if desks.where(a) == at][-1]

    def serving(self):
        proc = self.home.background("serve")

        def end() -> None:
            if proc.poll() is None:
                self.home.sia("stop")
            proc.communicate(timeout=60)
        self.addCleanup(end)
        return proc

    def in_work(self, *orders) -> None:
        """Wait until an agent works on each of these."""
        self.home.wait_for(lambda: all(any(desks.where(a) == desks.parse(str(o)) and a["agent_pgid"] for a in self.home.attempts())
                                       for o in orders))

    def picked(self) -> list[str]:
        return [e.get("ref") or f"#{e['issue']}" for e in self.home.events("work_picked")]


# ====================================================================== the table, where no process is on the Order

class Table(Case):
    """Every cell, but for an Order a Run works on (InWork)."""
    OPEN, LINE, STOPPED, FAILED, DROPPED, DONE = "open", "line", "stopped", "failed", "dropped", "done"
    REFUSED = {
        "hold": {DROPPED: "`sia order back {n}` opens it again", DONE: "open a new Order"},
        "back": {OPEN: "is open. `sia approve {n}`", LINE: "waits in line", STOPPED: "`sia resume {run}` goes on with it",
                 FAILED: "`sia approve {n}` has SIA try it again", DONE: "open a new Order"},
        "first": {OPEN: "approve it first with `sia approve {n}`", STOPPED: "`sia resume {run}` goes on with it",
                  FAILED: "approve it again first with `sia approve {n}`", DROPPED: "`sia order back {n}` opens it again",
                  DONE: "open a new Order"},
        "drop": {DROPPED: "`sia order back {n}` opens it again", DONE: "open a new Order"},
    }

    def orders(self, gh, add) -> dict[str, int]:
        """One Order at each place, and the Runs that brought three of them there."""
        at = {self.FAILED: add("fails"), self.DONE: add("done"), self.STOPPED: add("asks")}
        self.assertEqual(list(at.values()), [1, 2, 3])
        self.said("approve", "1", "2", "3")
        self.serve(expect=3)
        at |= {self.OPEN: add("open"), self.LINE: add("in line"), self.DROPPED: add("dropped")}
        self.said("approve", str(at[self.LINE]))
        self.order("drop", at[self.DROPPED])
        self.assertEqual(gh.get_issue(at[self.DROPPED])["state_reason"], "not_planned")
        return at

    def every_cell(self, gh, add) -> None:
        at = self.orders(gh, add)
        run = self.run_on(at[self.STOPPED])["number"]
        for move, cells in self.REFUSED.items():
            for place, why in cells.items():
                with self.subTest(move=move, place=place):
                    n = at[place]
                    before = gh.get_issue(n), self.record(n)
                    self.assertIn(why.format(n=n, run=run), self.order(move, n, expect=2))
                    self.assertEqual((gh.get_issue(n), self.record(n)), before, "a refused move changes nothing")
        with self.subTest("first, in line"):
            self.assertIn("goes first", self.order("first", at[self.LINE]))
            self.assertIn("first", self.record(at[self.LINE]))
        for place in (self.OPEN, self.LINE, self.STOPPED, self.FAILED):
            with self.subTest(move="hold", place=place):
                n = at[place]
                self.assertIn(f"`sia resume {run}`" if place == self.STOPPED else f"`sia approve {n}`", self.order("hold", n))
                rec = self.record(n)
                self.assertEqual((rec["approved"], "held" in rec, "first" in rec), (False, True, False))
                self.assertNotIn("ready-for-agent", set(gh.get_issue(n)["labels"]) if place != self.STOPPED else ())
        with self.subTest("back, dropped"):
            n = at[self.DROPPED]
            self.assertIn(f"waits for your yes: `sia approve {n}`", self.order("back", n))
            self.assertEqual((gh.get_issue(n)["state"], self.record(n)["approved"]), ("open", False))
            self.assertNotIn(f"#{n} (", self.said("status", "--all"), "it waits for a yes, and is not held")
        self.said("approve", str(at[self.LINE]))
        for place in (self.OPEN, self.LINE, self.STOPPED, self.FAILED):
            with self.subTest(move="drop", place=place):
                n = at[place]
                self.assertIn("closed as not planned", self.order("drop", n, "not wanted any more"))
                issue, rec = gh.get_issue(n), self.record(n)
                self.assertEqual((issue["state"], issue["state_reason"]), ("closed", "not_planned"))
                self.assertIn("not wanted any more", issue["comments"][-1])
                self.assertEqual((rec["approved"], "held" in rec), (False, False))
        self.assertEqual(self.run_on(at[self.STOPPED])["status"], "abandoned")
        with self.subTest("back, failed before it was dropped"):
            self.order("back", at[self.FAILED])
            self.assertNotIn("sia-failed", gh.get_issue(at[self.FAILED])["labels"])
        before = len(self.home.attempts())
        self.serve()
        self.assertEqual(len(self.home.attempts()), before, "nothing is approved any more, so nothing starts")

    def test_on_github(self):
        self.home.setup({1: FAILS, 2: writes(2), 3: ASKS}, decision=CLI)
        self.every_cell(self.home.gh, lambda title: self.home.gh.create_issue(title, "Acceptance: done."))

    def test_in_the_local_queue(self):
        self.home.setup({1: FAILS, 2: writes(2), 3: ASKS}, decision=CLI)
        self.config(github={"kind": "local"})
        gh = LocalGitHub(self.home.kernel / "state" / "local-queue.json")
        body = self.home.path / "body.md"
        body.write_text("Acceptance: done.")

        def add(title: str) -> int:
            self.said("order", "add", "--title", title, "--body-file", str(body))
            return max(i["number"] for i in gh.list_issues())
        self.every_cell(gh, add)


# ====================================================================== a Run works on it

class InWork(Case):
    def test_hold_stops_that_run_only_and_resume_goes_on_with_it(self):
        self.home.setup({1: writes(1, sleep=6), 2: writes(2, sleep=6)}, parallel=2)
        self.approve(2)
        serve = self.serving()
        self.in_work(1, 2)
        self.assertIn("Run 1 works on it", self.order("back", 1, expect=2))
        self.assertIn("Run 1 works on it", self.order("first", 1, expect=2))
        out = self.order("hold", 1)
        self.assertIn("Run 1 is kept part-way", out)
        self.assertIn("`sia resume 1` goes on", out)
        held, other = self.home.attempts()
        self.assertEqual((held["status"], held["stop_kind"], other["status"]), ("stopped", "person", "running"))
        self.assertIsNone(serve.poll(), "the dispatcher goes on")
        self.assertEqual(service.held(self.home.path), [], "nothing tells the service or the guard to keep SIA down")
        rec = self.record(1)
        self.assertEqual((rec["approved"], "held" in rec), (False, True))
        self.assertIn("You hold: #1 (`sia resume 1` goes on with Run 1).", self.said("status", "--all"))
        with self.subTest("approving it starts nothing twice"):
            self.assertIn("`sia resume 1` goes on with it", self.said("approve", "1", expect=2))
        self.home.wait_for(lambda: self.home.gh.get_issue(2)["state"] == "closed")
        self.assertEqual(self.home.attempts()[0]["resumes"], 0, "nothing carried it on by itself")
        self.assertIn("You hold every Run", self.said("resume", expect=2))
        self.said("resume", "1")
        self.home.wait_for(lambda: self.home.gh.get_issue(1)["state"] == "closed")
        self.assertEqual(self.ended(1), ("closed", "completed"))
        self.assertEqual(len(self.home.attempts()), 2, "the same Run went on")
        self.assertNotIn("held", self.record(1))

    def test_hold_a_run_that_was_told_to_go_on_and_waits_for_a_seat(self):
        self.home.setup({n: writes(n, sleep=6) for n in (1, 2, 3)}, parallel=2)
        self.approve(3)
        self.serving()
        self.in_work(1, 2)
        self.order("hold", 1)
        self.in_work(2, 3)
        self.said("resume", "1")
        self.assertIn("It goes on by itself, before new work", self.order("first", 1, expect=2))
        self.assertIn("Run 1 is kept part-way", self.order("hold", 1))
        self.home.wait_for(lambda: all(self.home.gh.get_issue(n)["state"] == "closed" for n in (2, 3)))
        time.sleep(1)
        self.assertEqual((self.home.attempts()[0]["status"], self.home.attempts()[0]["resumes"]), ("stopped", 0))
        self.said("resume", "1")
        self.home.wait_for(lambda: self.ended(1) == ("closed", "completed"))

    def test_drop_stops_that_run_only_and_back_starts_it_anew(self):
        self.home.setup({1: writes(1, sleep=6), 2: writes(2, sleep=6)}, parallel=2)
        self.approve(2)
        serve = self.serving()
        self.in_work(1, 2)
        out = self.order("drop", 1, "we do it another way")
        self.assertIn("#1 is dropped", out)
        self.assertIn("Run 1 is given up", out)
        self.assertEqual([a["status"] for a in self.home.attempts()], ["abandoned", "running"])
        self.assertEqual(self.ended(1), ("closed", "not_planned"))
        self.assertIn("we do it another way", self.home.gh.get_issue(1)["comments"][-1])
        self.assertIsNone(serve.poll())
        self.home.wait_for(lambda: self.home.gh.get_issue(2)["state"] == "closed")
        self.assertEqual(self.ended(2), ("closed", "completed"))
        self.order("back", 1)
        time.sleep(1)
        self.assertEqual(len(self.home.attempts()), 2, "it waits for the yes")
        self.said("approve", "1")
        self.home.wait_for(lambda: self.ended(1) == ("closed", "completed"))
        self.assertEqual([a["status"] for a in self.home.attempts()], ["abandoned", "succeeded", "succeeded"])

    def test_with_one_place_sia_goes_on_with_the_next_order(self):
        for move in ("hold", "drop"):
            with self.subTest(move):
                self.setUp()
                self.home.setup({1: writes(1, sleep=6), 2: writes(2)}, parallel=None)
                self.approve(2)
                serve = self.serving()
                self.in_work(1)
                self.order(move, 1)
                self.home.wait_for(lambda: self.ended(2) == ("closed", "completed"))
                self.assertEqual([a["status"] for a in self.home.attempts()], ["stopped" if move == "hold" else "abandoned", "succeeded"])
                if move == "hold":
                    self.said("resume", "1")
                    self.home.wait_for(lambda: self.ended(1) == ("closed", "completed"))
                self.assertNotIn("held", self.record(1))
                self.said("stop")
                serve.wait(timeout=30)

    def test_an_order_of_the_local_queue(self):
        self.home.setup({1: writes(1, sleep=6)}, parallel=2)
        self.config(github={"kind": "local"})
        body = self.home.path / "body.md"
        body.write_text("Acceptance: done.")
        self.said("order", "add", "--title", "one", "--body-file", str(body))
        self.said("approve", "1")
        self.serving()
        self.in_work(1)
        self.assertIn("Run 1 is kept part-way", self.order("hold", 1))
        self.assertIn("Run 1 is given up", self.order("drop", 1))
        gh = LocalGitHub(self.home.kernel / "state" / "local-queue.json")
        self.assertEqual(gh.get_issue(1)["state_reason"], "not_planned")
        self.order("back", 1)
        self.said("approve", "1")
        self.home.wait_for(lambda: gh.get_issue(1)["state_reason"] == "completed")

    def test_an_order_of_a_project(self):
        """In the project's own queue, and in SIA's queue with the project's label."""
        self.own({1: impl_writes({"app.txt": "new\n"}, sleep=6)})
        self.front_item()
        self.serving()
        self.in_work("front#1")
        self.assertIn("front#1 until you say so: `sia resume 1` goes on, `sia order drop front#1`", self.order("hold", "front#1"))
        self.assertIn("held", self.front_items()["1"])
        self.assertIn("front#1 (`sia resume 1`", self.said("status", "--all"))
        self.order("drop", "front#1")
        issue = self.project_gh().get_issue(1)
        self.assertEqual((issue["state"], issue["state_reason"]), ("closed", "not_planned"))
        self.assertIn("front#1 is closed. `sia order back front#1`", self.order("hold", "front#1", expect=2))
        self.order("back", "front#1")
        self.said("approve", "front#1")
        self.home.wait_for(lambda: self.project_gh().get_issue(1)["state_reason"] == "completed")
        self.said("project", "queue", "front", "sia")
        n = self.file_for()
        self.assertEqual(n, 1)
        self.in_work(1)
        self.order("drop", 1)
        self.assertEqual(self.ended(1), ("closed", "not_planned"))
        self.assertEqual(self.run_on(1)["status"], "abandoned")


# ====================================================================== whose yes counts, and which came later

class LaterWord(Case):
    """Once the person had SIA leave an Order alone, only a yes of theirs that came later has it done."""

    def test_neither_the_kernels_yes_nor_one_from_before_counts(self):
        self.home.setup({1: writes(1)}, parallel=2)
        self.home.gh.create_issue("Order", "Acceptance: done.")
        before = exactly_now()
        self.order("hold", 1)
        desk = desks.sia(Kernel(self.home.path))
        for said in (None, before, before[:19] + before[26:]):  # the inbox keeps whole seconds: this one may be the same
            with self.subTest(said=said), self.assertRaisesRegex(desks.TakenBack, "took #1 back after that yes. `sia approve 1`"):
                order_ops.approve_and_lock(desk, 1, "a yes", None, note="and do more", said=said)
        self.assertEqual((self.record(1)["approved"], self.record(1)["lock"]), (False, None))
        self.assertNotIn("and do more", self.home.gh.get_issue(1)["body"])
        self.serve()
        self.assertEqual(self.home.attempts(), [])
        self.said("approve", "1")
        self.serve()
        self.assertEqual(self.ended(1), ("closed", "completed"))

    def test_a_no_that_comes_while_a_yes_is_carried_out(self):
        self.home.setup({}, parallel=2)
        self.home.gh.create_issue("Order", "Acceptance: done.")
        k, yes = Kernel(self.home.path), exactly_now()
        edit = FakeGitHub.edit_body

        def no_first(gh, *args):
            desks.sia(k).items.hold(1)
            return edit(gh, *args)
        with mock.patch.object(FakeGitHub, "edit_body", no_first), self.assertRaises(desks.TakenBack):
            order_ops.approve_and_lock(desks.sia(k), 1, "a yes", None, note="only the first page", said=yes)
        self.assertEqual((self.record(1)["approved"], self.record(1)["lock"]), (False, None))

    def test_back_waits_for_a_new_yes(self):
        self.home.setup({}, parallel=2)
        self.home.gh.create_issue("Order", "Acceptance: done.")
        before = exactly_now()
        self.order("drop", 1)
        self.order("back", 1)
        with self.assertRaises(desks.TakenBack):
            order_ops.approve_and_lock(desks.sia(Kernel(self.home.path)), 1, "a yes", None, said=before)
        self.said("approve", "1")
        self.assertTrue(self.record(1)["approved"])

    def test_a_yes_that_is_not_theirs_does_not_count_when_the_dispatcher_looked_during_back(self):
        """What it cleared then was the hold of an Order that it saw closed."""
        self.home.setup({1: writes(1)}, parallel=2)
        self.home.gh.create_issue("Order", "Acceptance: done.")
        self.order("drop", 1)
        k, reopen = Kernel(self.home.path), FakeGitHub.reopen

        def looked_first(gh, n):
            order_queue.take_next(desks.sia(Kernel(self.home.path)))
            return reopen(gh, n)
        with mock.patch.object(FakeGitHub, "reopen", looked_first):
            self.assertEqual(order_moves.command(k, "back", 1)[0], 0)
        with self.assertRaises(desks.TakenBack):
            order_ops.approve_and_lock(desks.sia(k), 1, "approved by the keeper", None)
        self.serve()
        self.assertEqual(self.home.attempts(), [])
        self.said("approve", "1")
        self.serve()
        self.assertEqual(self.ended(1), ("closed", "completed"))

    def test_the_word_a_kernel_from_before_no_wrote_outlives_the_hold_too(self):
        self.home.setup({}, parallel=2)
        self.home.gh.create_issue("Order", "Acceptance: done.")
        before = exactly_now()
        (self.home.kernel / "state" / "items.json").write_text(json.dumps({"1": {"approved": False, "lock": None, "held": exactly_now()}}))
        self.assertIn("You hold: #1", self.said("status", "--all"))
        self.home.gh.close(1, "by hand")
        self.serve()
        self.assertNotIn("You hold", self.said("status", "--all"))
        self.home.gh.reopen(1)
        with self.assertRaises(desks.TakenBack):
            order_ops.approve_and_lock(desks.sia(Kernel(self.home.path)), 1, "a yes", None, said=before)

    def test_a_no_while_approve_looks_at_github(self):
        """The person began `sia approve 1 2` first, and took #2 back, or #1, before GitHub answered it."""
        for of_the_two in (2, 1):
            with self.subTest(taken_back=of_the_two):
                self.setUp()
                self.home.setup({1: writes(1)}, parallel=2)
                for title in ("one", "two"):
                    self.home.gh.create_issue(title, "Acceptance: done.")
                k, get, waits = Kernel(self.home.path), FakeGitHub.get_issue, [of_the_two]

                def held_first(gh, n):
                    issue = get(gh, n)
                    if n == 2 and waits:
                        self.order("hold", waits.pop())
                    return issue
                with mock.patch.object(FakeGitHub, "get_issue", held_first):
                    code, out = k.approve(["1", "2"], starts="sia serve")
                self.assertEqual((code, waits), (2, []), out)
                self.assertIn(f"#{3 - of_the_two} approved and locked.", out)
                self.assertIn("\nSIA is not running, so nothing starts yet. `sia serve` starts it.", out)
                self.assertIn(f"Not approved: the decision maker took #{of_the_two} back after that yes. `sia approve {of_the_two}`", out)
                self.assertEqual([n for n in (1, 2) if self.record(n).get("approved")], [3 - of_the_two])
                self.serve()
                self.assertEqual([desks.where(a) for a in self.home.attempts()], [("sia", 3 - of_the_two)])

    def test_it_says_that_sia_is_stopped_when_one_of_them_could_start(self):
        """The last of them cannot: no project has its name."""
        self.home.setup({1: writes(1)}, parallel=2)
        self.home.gh.create_issue("one", "Acceptance: done.")
        self.home.gh.create_issue("two", "Acceptance: done.", labels=("project:front",))
        out = Kernel(self.home.path).approve(["1", "2"], starts="sia serve")[1]
        self.assertIn("\n#2 approved and locked. It cannot start now: ", out)
        self.assertIn("\nSIA is not running, so nothing starts yet. `sia serve` starts it.", out)

    def test_a_kernel_from_before_hold_leaves_the_word_beside_its_approval(self):
        self.home.setup({1: writes(1)}, parallel=2)
        self.approve(1)
        f = self.home.kernel / "state" / "items.json"
        data = json.loads(f.read_text())
        data["1"]["held"] = exactly_now()
        f.write_text(json.dumps(data))
        self.assertNotIn("You hold", self.said("status", "--all"))
        self.serve()
        self.assertEqual(self.ended(1), ("closed", "completed"))

    def test_an_order_an_older_kernel_turned_down_reads_as_closed_not_as_done(self):
        """It closed them as completed, as GitHub does when nothing else is said."""
        self.home.setup({}, parallel=2)
        self.home.gh.create_issue("Order", "Acceptance: done.")
        self.home.gh.close(1, "declined")
        self.assertEqual(self.ended(1), ("closed", "completed"))
        self.assertIn("#1 is closed. `sia order back 1` opens it again", self.said("approve", "1", expect=2))
        self.order("back", 1)
        self.said("approve", "1")

    def test_an_order_done_once_and_failed_since_is_not_done(self):
        self.home.setup({1: writes(1)}, parallel=2)
        self.approve(1)
        self.serve()
        self.home.gh.reopen(1)
        self.said("approve", "1")
        self.home.setup({1: FAILS}, parallel=2)
        self.serve()
        self.assertEqual([a["status"] for a in self.home.attempts()], ["succeeded", "failed"])
        self.home.gh.close(1, "by hand")
        self.assertIn("#1 is closed. `sia order back 1` opens it again", self.order("drop", 1, expect=2))
        self.assertIn("#1 is open again", self.order("back", 1))

    def test_an_answered_question_does_not_carry_a_held_run_on(self):
        self.home.setup({1: ASKS}, parallel=2, decision=CLI)
        self.approve(1)
        self.serve(expect=3)
        self.assertIn("Run 1 is kept part-way", self.order("hold", 1))
        self.said("answer", "1", "blue")
        calls = len(self.home.calls())
        self.serve(expect=3)
        a = self.run_on(1)
        self.assertEqual((a["status"], a["stop_kind"], len(self.home.calls())), ("stopped", "person", calls))
        self.said("resume", "1")
        self.assertEqual(self.ended(1), ("closed", "completed"))


class AnsweredInTheInbox(test_picking.Case):
    """The person accepts what picking proposed, then changes their mind before SIA carried the answer out."""

    def test_the_later_word_counts(self):
        no_wait = mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,))
        no_wait.start()
        self.addCleanup(no_wait.stop)
        for move, github_fails in (("hold", False), ("drop", True)):
            with self.subTest(move=move):
                self.setUp()
                self.home.setup_picking(test_picking.picker(test_picking.order("give hello a --name option")), {"max_empty_rounds": 1},
                                        decision=CLI, implementers={1: writes(1)})
                self.serve()
                self.assertEqual(self.home.sia("accept", "1").returncode, 0)
                if github_fails:
                    self.home.gh.fail_next("close", 2)
                self.assertEqual(order_moves.command(Kernel(self.home.path), move, 1)[0], 3 if github_fails else 0)
                self.serve()
                self.serve()
                self.assertEqual([a["id"] for a in self.home.attempts() if a.get("item")], [])
                [left] = self.home.events("order_answer_left")
                self.assertIn("took #1 back after that yes. `sia approve 1` has it done", left["why"])
                self.assertEqual(self.home.sia("approve", "1").returncode, 0)
                self.serve()
                self.assertEqual(self.home.gh.get_issue(1)["state_reason"], "completed")

    def test_a_hold_while_accept_looks_at_github(self):
        self.home.setup_picking(test_picking.picker(test_picking.order("give hello a --name option")), {"max_empty_rounds": 1}, decision=CLI)
        self.serve()
        get, waits = FakeGitHub.get_issue, [1]

        def held_first(gh, n):
            issue = get(gh, n)
            if waits:
                self.assertEqual(self.home.sia("order", "hold", str(waits.pop())).returncode, 0)
                time.sleep(1.1)  # the inbox keeps whole seconds
            return issue
        with mock.patch.object(FakeGitHub, "get_issue", held_first):
            code, out = Kernel(self.home.path).reply(1, "accept", "")
        self.assertEqual((code, waits), (2, []), out)
        self.assertIn("Not recorded: the decision maker took #1 back after that yes. `sia approve 1` has it done.", out)
        self.assertEqual([i["number"] for i in self.home.inbox()], [1], "it still asks")

    def test_a_dropped_order_that_is_opened_again_by_hand_waits_for_a_new_yes(self):
        self.home.setup_picking(test_picking.picker(test_picking.order("give hello a --name option")), {"max_empty_rounds": 1},
                                decision=CLI, implementers={1: writes(1)})
        self.serve()
        self.assertEqual(self.home.sia("accept", "1").returncode, 0)
        self.assertEqual(order_moves.command(Kernel(self.home.path), "drop", 1)[0], 0)
        self.home.gh.reopen(1)
        self.serve()
        self.serve()
        self.assertEqual([a["id"] for a in self.home.attempts() if a.get("item")], [])
        self.assertEqual(self.home.sia("approve", "1").returncode, 0)
        self.serve()
        self.assertEqual(self.home.gh.get_issue(1)["state_reason"], "completed")


class TheKeeper(test_keeper.OrderMixin, test_picking.Case):
    def test_it_leaves_an_order_alone_that_the_person_holds(self):
        yes = test_keeper.verdict(1, "approve", "small", evidence=("Give hello a --name option",))
        [n] = self.placed(("Give hello a --name option", "Acceptance: with a name it prints hello and the name."),
                          behavior=test_keeper.proposes(yes), orders="act", implementers={1: writes(1)})
        self.assertEqual([o.number for o in self.waiting()], [n])
        self.sia_ok("order", "hold", str(n))
        self.assertEqual(self.waiting(), [])
        self.serve()
        self.assertEqual((self.home.attempts(), self.verdicts()), ([], []))

    def test_it_leaves_an_order_alone_that_the_person_brought_back(self):
        """Picking's item still asks about it: SIA did not run while the Order was closed."""
        self.home.setup_picking(test_picking.picker(test_picking.order("give hello a --name option")), {"max_empty_rounds": 1}, decision=CLI)
        self.serve()
        self.keep("on", orders="act")
        self.assertEqual([o.number for o in self.waiting()], [1])
        self.home.gh.close(1, "by hand")
        self.sia_ok("order", "back", "1")
        self.assertEqual((len(self.home.inbox()), self.waiting()), (1, []))

    def test_a_hold_that_comes_while_it_judges(self):
        [n] = self.placed(("Give hello a --name option", "Acceptance: with a name it prints hello and the name."), orders="act")
        k = self.kernel()
        [o] = self.waiting()
        desks.sia(k).items.hold(n)
        self.assertEqual(keeper.settle_order(k, o, "approve", None, "", {"reason": "small", "evidence": []}, "k-1")[2], "skipped")
        self.assertFalse(desks.sia(k).items.get(n)["approved"])


# ====================================================================== which Order comes first

class First(Case):
    def test_the_last_one_named_goes_first_and_what_blocks_an_order_still_does(self):
        self.home.setup({n: writes(n) for n in range(1, 6)}, parallel=None)
        for n in range(4):
            self.home.file_and_approve(title=f"Order {n}", body="Acceptance: done.")
        self.home.file_and_approve(title="after 4", body="Acceptance: done.", blocked_by=(4,))
        for n in (3, 2, 5):
            self.order("first", n)
        self.assertIn("You put first: #5, then #2, then #3.", self.said("status", "--all"))
        self.serve()
        self.assertEqual(self.picked(), ["#2", "#3", "#1", "#4", "#5"])
        self.assertNotIn("first", self.record(2), "it has no place in line any more")

    def test_taking_the_approval_back_ends_its_place(self):
        self.home.setup({1: writes(1), 2: writes(2)}, parallel=None)
        self.approve(2)
        self.order("first", 2)
        self.order("hold", 2)
        self.said("approve", "2")
        self.serve()
        self.assertEqual(self.picked(), ["#1", "#2"])

    def test_over_all_queues(self):
        for parallel in (None, 2):
            with self.subTest(parallel=parallel):
                self.setUp()
                self.own({n: writes(n) for n in (1, 2)}, parallel=parallel)
                self.item("Order of SIA's")
                self.front_item("one")
                self.front_item("two")
                self.order("first", "front#2")
                self.serve()
                self.assertEqual(self.picked()[0], "front#2")
                self.assertEqual(sorted(self.picked()[1:]), ["#1", "front#1"])

    def test_in_a_project_that_answers_slowly(self):
        self.own({1: writes(1), 2: writes(2)}, parallel=2)
        self.item("Order of SIA's")
        self.front_item("one")
        self.order("first", "front#1")
        slow = ("import sys, time; sys.path.insert(0, sys.argv[1])\nfrom kernel import github_channel, parallel\n"
                "from kernel.supervisor import Kernel\nreal = github_channel.FakeGitHub.list_issues\n"
                "def slowly(self, *a):\n    if 'projects' in self.store.parts: time.sleep(4)\n    return real(self, *a)\n"
                "github_channel.FakeGitHub.list_issues = slowly\nprint(parallel.serve(Kernel(sys.argv[2]), until_idle=True))")
        r = subprocess.run([sys.executable, "-c", slow, str(test_queues.REPO), str(self.home.path)],
                           capture_output=True, text=True, cwd=test_queues.REPO, timeout=200)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertEqual(self.picked(), ["front#1", "#1"])

    def test_stop_while_sia_waits_for_the_first_order(self):
        self.own({1: writes(1)}, parallel=2)
        self.item("Order of SIA's")
        self.front_item("one")
        self.order("first", "front#1")
        slow = ("import sys, time; sys.path.insert(0, sys.argv[1])\nfrom pathlib import Path\nfrom kernel import github_channel, parallel\n"
                "from kernel.supervisor import Kernel\nreal = github_channel.FakeGitHub.list_issues\n"
                "def slowly(self, *a):\n    if 'projects' in self.store.parts: Path(sys.argv[2], 'asked').touch(); time.sleep(60)\n"
                "    return real(self, *a)\n"
                "github_channel.FakeGitHub.list_issues = slowly\nparallel.serve(Kernel(sys.argv[2]))")
        p = subprocess.Popen([sys.executable, "-c", slow, str(test_queues.REPO), str(self.home.path)], cwd=test_queues.REPO)
        self.addCleanup(lambda: (p.poll() is None and p.kill(), p.wait()))
        self.home.wait_for((self.home.path / "asked").exists)
        self.assertIn("SIA has stopped", self.said("stop"))
        self.assertEqual(self.home.attempts(), [], "nothing began after the stop")

    def test_put_first_while_sia_runs(self):
        self.home.setup({1: writes(1, sleep=4), 2: writes(2, sleep=4), 3: writes(3), 4: writes(4)}, parallel=2)
        self.approve(4)
        self.serving()
        self.in_work(1, 2)
        self.order("first", 4)
        self.home.wait_for(lambda: len(self.picked()) == 4)
        self.assertEqual(self.picked()[2:], ["#4", "#3"])


# ====================================================================== approving with a note

class Note(Case):
    def test_the_note_is_part_of_the_locked_text(self):
        self.home.setup({1: ASKS}, decision=CLI)
        n = self.home.gh.create_issue("Order", "Acceptance: done.")
        self.said("approve", str(n), "--note", "only the first page")
        for body in (self.record(n)["lock"]["body"], self.home.gh.get_issue(n)["body"]):
            self.assertTrue(body.startswith("Acceptance: done."))
            self.assertIn("only the first page", body)
        self.serve(expect=3)
        self.assertIn("a note would not reach it", self.said("approve", str(n), "--note", "and the second", expect=2))
        self.assertNotIn("and the second", self.home.gh.get_issue(n)["body"])


# ====================================================================== what can go wrong in the middle

class Hazards(Case):
    def setUp(self) -> None:
        super().setUp()
        no_wait = mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0,))
        no_wait.start()
        self.addCleanup(no_wait.stop)

    def kernel(self) -> Kernel:
        return Kernel(self.home.path)

    def begun(self, k: Kernel, n: int) -> dict:
        """A new Run on approved Order n that this process drives and that does nothing by itself."""
        a = dispatch.begin(k, k.config.startable(k)[0], order_queue.take_next(desks.sia(k), {x for x in (1, 2, 3) if x != n}))
        self.assertEqual(a["item"]["number"], n)
        return a

    def test_taken_back_after_it_was_picked_and_before_its_run_is_there(self):
        """The dispatcher holds the Order it picked: it looks again before it makes the Run, and after."""
        for move in ("hold", "drop"):
            for before_the_run in (True, False):
                with self.subTest(move=move, before_the_run=before_the_run):
                    self.setUp()
                    self.home.setup({1: writes(1)}, parallel=2)
                    self.approve(1)
                    k, start = self.kernel(), landing.start
                    item = order_queue.take_next(desks.sia(k))

                    def moved_first(*args):
                        self.assertEqual(order_moves.command(self.kernel(), move, 1)[0], 0)
                        return start(*args)
                    if before_the_run:
                        self.order(move, 1)
                        a = dispatch.begin(k, k.config.startable(k)[0], item)
                    else:
                        with mock.patch.object(landing, "start", moved_first):
                            a = dispatch.begin(k, k.config.startable(k)[0], item)
                    self.assertIsNone(a)
                    self.assertEqual([x["status"] for x in self.home.attempts()], [] if before_the_run else ["abandoned"])
                    self.serve()
                    self.assertEqual(self.home.calls(), [], "no agent worked on it")

    def test_sia_is_killed_while_it_prepares_a_run(self):
        self.home.setup({1: writes(1)}, parallel=2)
        self.approve(1)
        k = self.kernel()
        with mock.patch.object(type(k.runs), "save", side_effect=SystemExit("killed")), self.assertRaises(SystemExit):
            self.begun(k, 1)
        self.serve()
        self.assertEqual([(a["id"], a["status"]) for a in self.home.attempts()], [("a-0001", "succeeded")])
        self.assertEqual(len(list((self.home.path / "work").glob("a-0001-before-*/impl"))), 1, "nothing is deleted")

    def test_no_run_takes_the_number_of_another_when_a_record_is_lost(self):
        self.home.setup({}, parallel=2)
        k = self.kernel()
        for request in ("Add a flag", "Sort the names"):
            k.runs.save(k.runs.create(request))
        (k.state_dir / "a-0001.json").unlink()
        self.assertEqual(k.runs.create("Read the config once")["id"], "a-0003")

    def test_a_worker_is_killed_once_its_run_is_over(self):
        """What is left, to close the Order or to mark it failed, the next dispatcher does. It does not do the Order again."""
        for work, ended in ((writes(1), ("closed", "completed")), (FAILS, ("open", None))):
            with self.subTest(ended=ended):
                self.setUp()
                self.home.setup({1: work}, parallel=2)
                self.approve(1)
                k = self.kernel()
                landing.drive(k, self.begun(k, 1), *k.config.startable(k))
                self.assertTrue(self.record(1)["approved"])
                self.serve()
                self.assertEqual([a["id"] for a in self.home.attempts()], ["a-0001"])
                self.assertEqual(self.ended(1), ended)
        self.assertTrue(self.record(1)["failed"])
        self.approve(1)
        self.serve()
        self.assertEqual([a["id"] for a in self.home.attempts()], ["a-0001", "a-0002"], "a new yes is for a new Run")

    def test_the_run_ends_by_itself_while_it_is_being_stopped(self):
        for move in ("hold", "drop"):
            for ending, code, said in ((runs.Finished.succeeded("Swapped in version 2."), 2, "#1 is done. Swapped in version 2."),
                                       (runs.Finished.failed("Its tests fail."), 0, None)):
                with self.subTest(move=move, ending=ending.status):
                    self.setUp()
                    self.home.setup({}, parallel=2)
                    self.approve(1)
                    k = self.kernel()
                    a = self.begun(k, 1)

                    def end() -> None:  # as its supervisor does
                        self.home.wait_for(lambda: self.record(1).get("held"))
                        a["phase"] = "done"
                        k.runs.end_segment(a, ending)
                        order_queue.settle_item(k, a, "")
                    ends = threading.Thread(target=end)
                    ends.start()
                    out = self.order(move, 1, expect=code)
                    ends.join()
                    self.assertIn("ended before it could be stopped" if move == "hold" or code else "#1 is dropped", out)
                    self.assertIn(said or "#1", out)
                    self.assertEqual(self.ended(1), ("closed", "completed") if code else
                                     ("closed", "not_planned") if move == "drop" else ("open", None))
                    self.assertNotIn("held", self.record(1))
                    self.assertEqual(self.run_on(1)["status"], ending.status)

    def test_the_change_is_in_and_the_run_did_not_get_to_say_so(self):
        """Its process was gone right after the merge, or right after the new version."""
        self.own({1: impl_writes({"app.txt": "new\n"}), 2: writes(2)})
        self.front_item()
        self.said("approve", str(self.home.gh.create_issue("one", "Acceptance.")))
        for order, phase, dropped in (("front#1", "project_land", "merged"), ("1", "check", None)):
            with self.subTest(order=order):
                self.setUp()
                self.own({1: impl_writes({"app.txt": "new\n", "sia/one.py": "A = 1\n"})})
                if order == "1":
                    self.item("one")
                else:
                    self.front_item()
                self.serve()
                a = self.run_on(order)
                k = self.kernel()
                if dropped:
                    del a["project"][dropped]
                k.runs.save({**a, "status": "stopped", "stop_kind": "crash", "phase": phase})
                self.assertIn(f"the change of Run 1 is in already. `sia resume 1`", self.order("drop", order, expect=2))
                self.said("resume", "1")
                self.assertEqual(self.run_on(order)["status"], "succeeded")
                if dropped:
                    self.assertTrue(self.run_on(order)["project"].get(dropped), "else `sia changes` says that it waits for a merge")

    def test_a_kernel_run_that_waits_to_try_its_remote_check_again(self):
        self.home.setup({}, parallel=2)
        self.approve(1)
        k = self.kernel()
        a = self.begun(k, 1)
        a.update(kind=kernel_flow.KIND, phase="kernel_waiting", status="waiting", supervisor_pid=None,
                 kernel_line={"base": "x", "fingerprint": "f" * 64, "remote_retry_at": time.time() + 600})
        k.runs.save(a)
        self.assertIn("`sia resume 1` goes on", self.order("hold", 1))
        a = self.run_on(1)
        a["kernel_line"]["remote_retry_at"] = 0
        k.runs.save(a)
        with mock.patch.object(kernel_approval, "verdict_for", lambda *_: {"verdict": "approve"}), \
                mock.patch.object(kernel_approval, "guard_in_place", lambda *_, **__: True):
            code, _ = landing.drive(k, a, *k.config.startable(k))
        self.assertEqual((code, self.run_on(1)["status"], self.run_on(1)["stop_kind"]), (runs.EXIT_PAUSED, "stopped", "person"))

    def test_the_pull_request_of_a_dropped_order_is_closed(self):
        self.own({1: impl_writes({"app.txt": "new\n"})}, parallel=None)
        self.front_item()
        self.project_gh().fail_next("merge_pr", -1)
        self.serve(expect=3)
        pr = self.run_on("front#1")["project"]["pr"]
        self.assertEqual(self.project_gh().get_pr(pr)["state"], "open")
        self.order("drop", "front#1", "not wanted")
        self.assertEqual(self.project_gh().get_pr(pr)["state"], "closed")
        self.assertIn("The decision maker dropped front#1: not wanted.", self.project_gh().get_pr(pr)["comments"][-1])
        self.assertEqual(self.project_gh().get_issue(1)["state_reason"], "not_planned")

    def test_a_person_hears_of_a_pull_request_that_could_not_be_closed(self):
        self.own({1: impl_writes({"app.txt": "new\n"})}, parallel=None)
        self.front_item()
        self.project_gh().fail_next("merge_pr", -1)
        self.serve(expect=3)
        self.project_gh().fail_next("close_pr", -1)
        self.assertRegex(self.order("drop", "front#1"), "SIA could not close its pull request .* If branch sia/a-0001 has an open one, close it")
        self.assertEqual(self.run_on("front#1")["status"], "abandoned")

    def test_a_drop_that_is_cut_off_is_finished_by_the_next(self):
        self.own({1: impl_writes({"app.txt": "new\n"})}, parallel=None)
        self.front_item()
        self.project_gh().fail_next("merge_pr", -1)
        self.serve(expect=3)
        pr = self.run_on("front#1")["project"]["pr"]
        with mock.patch.object(project_flow, "close_pr", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            order_moves.command(self.kernel(), "drop", "front#1")
        self.assertEqual((self.run_on("front#1")["status"], self.project_gh().get_pr(pr)["state"]), ("stopped", "open"))
        self.assertIn("front#1 is dropped", self.order("drop", "front#1"))
        self.assertEqual((self.run_on("front#1")["status"], self.project_gh().get_pr(pr)["state"]), ("abandoned", "closed"))

    def test_a_supervisor_that_does_not_answer_is_ended(self):
        self.home.setup({1: writes(1, sleep=30), 2: writes(2, sleep=5)}, parallel=2)
        self.approve(2)
        serve = self.serving()
        self.in_work(1, 2)
        a = self.home.attempts()[0]
        os.kill(a["supervisor_pid"], signal.SIGSTOP)
        started = time.monotonic()
        self.assertIn("Run 1 is kept part-way", self.order("hold", 1))
        self.assertLess(time.monotonic() - started, 12)
        self.home.wait_for(lambda: not runs.driven(a))  # the dispatcher takes note of its end
        self.assertEqual(self.home.attempts()[0]["stop_kind"], "person")
        self.home.wait_for(lambda: self.ended(2) == ("closed", "completed"))
        self.assertIsNone(serve.poll())
        self.assertEqual(self.home.attempts()[0]["status"], "stopped")

    def test_a_supervisor_that_is_dead(self):
        """And a Run that SIA would carry on by itself: once the person holds it, neither the dispatcher nor the keeper does."""
        self.home.setup({1: writes(1)}, parallel=2)
        self.approve(1)
        k = self.kernel()
        a = self.begun(k, 1)
        k.runs.save({**a, "supervisor_pid": 2 ** 22 + 1, "starter_pid": None})  # no such process
        self.assertIn("goes on by itself", self.order("first", 1, expect=2))
        self.assertEqual(self.home.attempts()[0]["stop_kind"], "crash")
        self.assertIn("goes on by itself", self.order("back", 1, expect=2))
        self.assertIn("`sia resume 1` goes on", self.order("hold", 1))
        self.serve(expect=3)
        self.assertEqual((self.home.attempts()[0]["status"], self.home.calls()), ("stopped", []))
        why = keeper.check(k, k.config.checked(), {"action": "resume", "target": "a-0001", "reason": "r", "evidence": []})
        self.assertIn("the decision-maker stopped it", why)
        self.said("resume", "1")
        self.assertEqual(self.ended(1), ("closed", "completed"))

    def test_github_does_not_answer_in_the_middle(self):
        self.home.setup({n: writes(n) for n in (1, 2)}, parallel=2)
        self.approve(2)
        self.home.gh.fail_next("close", 2)  # and the one retry
        code, out = order_moves.command(self.kernel(), "drop", 1)
        self.assertEqual(code, 3, out)
        self.assertIn("SIA does not work on #1 any more, but #1 is not closed yet", out)
        self.assertIn("`sia order drop 1` again closes it", out)
        self.assertFalse(self.record(1)["approved"])
        self.assertIn("held", self.record(1))
        self.order("hold", 2)
        self.serve()
        self.assertEqual(self.home.attempts(), [])
        self.order("drop", 1)
        self.assertEqual((self.ended(1), "held" in self.record(1)), (("closed", "not_planned"), False))
        self.home.gh.fail_next("reopen", 2)
        code, out = order_moves.command(self.kernel(), "back", 1)
        self.assertEqual(code, 3, out)
        self.assertIn("`sia order back 1` again opens it", out)
        self.order("back", 1)
        self.assertEqual(self.home.gh.get_issue(1)["state"], "open")

    def test_github_does_not_answer_at_all(self):
        self.home.setup({}, parallel=2)
        self.approve(1)
        self.home.gh.create_issue("not approved", "Acceptance.")
        with mock.patch.object(FakeGitHub, "_load", side_effect=github_channel.ConfigError("GitHub is down")):
            code, out = order_moves.command(self.kernel(), "drop", 1)
            self.assertEqual((code, self.record(1)["approved"]), (3, False), "taken back on this machine first")
            self.assertIn("not closed yet", out)
            code, out = order_moves.command(self.kernel(), "drop", 2)
            self.assertEqual(code, 2)
            self.assertIn("Nothing changed", out)
        self.assertEqual(self.record(2), {})
        self.order("drop", 1)
        self.assertEqual(self.ended(1), ("closed", "not_planned"))

    def test_what_asks_about_a_dropped_order_leaves_the_inbox(self):
        self.home.setup({}, parallel=2, decision=CLI)
        for title in ("asked by picking", "asked by a Run", "handed up by the keeper"):
            self.home.gh.create_issue(title, "Acceptance.")
        k = self.kernel()
        dm = workflow_host.decision_maker(k)
        for ask in (lambda: dm.approve(picking.APPROVAL_WHAT, picking._order_ask(1, "asked by picking", "why", "Acceptance."), "a-0009:order:1"),
                    lambda: dm.approve(decision.LABEL_APPROVAL, "#2: small", "a-0008:label", issue=2)):
            self.assertRaises(decision.Waiting, ask)
        keeper.escalate(k, '#3 "handed up by the keeper" is yours to decide: unsure', "order:3", None)
        keeper.escalate(k, "something else", "other", None)
        self.assertIn("Inbox item 1 asked about it and is settled.", self.order("drop", 1))
        self.assertIn("Inbox item 2 asked about it and is settled.", self.order("drop", 2))
        self.order("drop", 3)
        self.assertEqual(dm.open_items(), [])
        self.assertEqual(dm.item("a-0008:label")["approved"], False, "the Run that waits for it gets its answer")
        self.assertEqual([x["key"] for x in keeper.open_escalations(k)], ["other"])

    def test_what_is_decided_on_a_projects_order_settles_only_what_asks_about_that_one(self):
        self.home.setup({}, parallel=2, decision=CLI)
        k = self.kernel()
        dm = workflow_host.decision_maker(k)
        for key, about in (("a-0008:label", {"issue": 2}), ("a-0009:label", {"ref": "my-app#2"}), ("a-0010:label", {"ref": "my-app#3"})):
            with self.assertRaises(decision.Waiting):
                dm.approve(decision.LABEL_APPROVAL, "small", key, **about)
        said = order_moves.settle_inbox(desks.Desk(k, name="my-app", repo="someone/my-app"), 2, "accept")
        self.assertIn("Inbox item 2 asked about it and is settled.", said)
        self.assertEqual([i["key"] for i in dm.open_items()], ["a-0008:label", "a-0010:label"])
        self.assertTrue(dm.item("a-0009:label")["approved"], "the Run that waits for it gets its answer")

    def handed_up(self, n: int) -> None:
        """The keeper leaves Order n to the person."""
        keeper.escalate(self.kernel(), f'#{n} "tiny" is yours to decide: unsure', f"order:{n}", None)

    def test_the_question_about_an_order_leaves_the_inbox_once_the_person_decides_on_the_order(self):
        for decides in ("approve", "drop", "hold"):
            with self.subTest(decides):
                self.setUp()
                self.home.setup({}, parallel=2, decision=CLI)
                for title in ("tiny", "other"):
                    self.home.gh.create_issue(title, "Acceptance.")
                self.handed_up(1)
                self.handed_up(2)
                self.assertIn("sia approve 1", self.said("inbox"))
                self.assertIn(self.said(*(("approve", "1") if decides == "approve" else ("order", decides, "1"))).split()[0], ("#1", "SIA"))
                left = self.said("inbox")
                self.assertNotIn("sia approve 1", left)
                self.assertIn("sia approve 2", left, "nobody decided on this one")

    def test_a_question_that_comes_after_the_yes_is_not_asked(self):
        """The keeper looks at an Order, then comments on GitHub, then hands it up: the person can approve it meanwhile."""
        self.home.setup({}, parallel=2, decision=CLI)
        self.approve(1)
        self.handed_up(1)
        self.assertNotIn("sia approve 1", self.said("inbox"))

    def test_the_question_about_an_order_closed_on_github_leaves_the_inbox(self):
        self.home.setup({}, parallel=2, decision=CLI)
        for title in ("tiny", "other"):
            self.home.gh.create_issue(title, "Acceptance.")
        self.handed_up(1)
        self.handed_up(2)
        self.home.gh.close(1, "", not_planned=True)
        keeper.Watch(self.kernel()).settle_closed()
        left = self.said("inbox")
        self.assertNotIn("sia approve 1", left)
        self.assertIn("sia approve 2", left, "this one is still open")

    def test_the_question_of_a_dropped_orders_run_leaves_the_inbox(self):
        self.home.setup({1: ASKS}, parallel=2, decision=CLI)
        self.approve(1)
        self.serve(expect=3)
        self.assertIn("which colour?", self.said("inbox"))
        self.order("drop", 1)
        self.assertNotIn("which colour?", self.said("inbox"))
