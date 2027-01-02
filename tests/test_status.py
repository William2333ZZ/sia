"""`sia status`: how SIA stands now, on one screen, and one Order or Run.

Homes with fake agents, where the tests type the commands of a person and read what is shown; and homes made up from
records, for what takes months to happen.

Rerun with one command: bin/test tests.test_status
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import re
import shutil
import struct
import subprocess
import sys
import termios
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import (desks, doctor, gates, github_channel, keeper, login_check, order_moves, order_ops, order_queue, picking, runs, service,
                    status, workflow_host)
from kernel.limits import ConfigError
from kernel.supervisor import Kernel
from tests.test_gates import FAILS
from tests.test_orchestration import LIMITS, REPO, SIA
from tests.test_parallel import Case as ParallelCase
from tests.test_parallel import impl_writes

CLI = {"kind": "cli"}
LONG = "Say in the summary of a Run how long each of its agents worked, and why the Run ended as it did"
CHINESE = "\u628a\u6bcf\u4e00\u6b21\u8fd0\u884c\u7684\u8017\u65f6\u548c\u7ed3\u679c\u90fd\u5199\u8fdb\u6458\u8981\u91cc" * 3


def parts(shown: str) -> dict[str, list[str]]:
    """{a part's heading: its lines}; the sentence at the top is under ""."""
    out = {}
    for block in shown.strip().split("\n\n"):
        head, *lines = block.split("\n")
        out["" if not out else head] = [x.strip() for x in (lines if out else [head, *lines])]
    return out


# ====================================================================== a home as a person meets it

class AsItHappens(ParallelCase):
    """The commands of a person in one home, with fake agents."""

    def setup_local(self, implementers: dict, parallel: int = 2) -> None:
        self.home.setup(implementers, parallel=parallel, decision=CLI)
        f = self.home.kernel / "config.json"
        f.write_text(json.dumps({**json.loads(f.read_text()), "github": {"kind": "local"}}))

    def said(self, *args: str, expect: int = 0) -> str:
        r = self.home.sia(*args)
        self.assertEqual((r.returncode, r.stderr), (expect, ""), r.stdout)
        return r.stdout

    def add(self, title: str) -> None:
        body = self.home.path / "order.md"
        body.write_text("It works.")
        self.said("order", "add", "--title", title, "--body-file", str(body))

    def test_from_a_new_home_to_the_results(self):
        self.setup_local({1: impl_writes({"sia/one.py": "A = 1\n"}), 2: FAILS, 3: impl_writes({"sia/three.py": "A = 3\n"}, ask="Which colour?")})
        with self.subTest("nothing is going on: what to do"):
            shown = parts(self.said("status"))
            self.assertIn("Nothing is going on. Write an Order with `sia order add ", shown[""][0])
            self.assertEqual(shown[status.HELD_UP], ["sia serve  SIA is not running. This starts it"])
            self.assertEqual(len(shown), 3, "a part that has nothing is left out")
        for title in ("Add a flag", "Break it", "Paint it", "Later"):
            self.add(title)
        with self.subTest("an Order that needs a yes"):
            shown = parts(self.said("status"))
            self.assertEqual(shown[status.WAITS][0], "sia approve 1  Approve this Order? #1 “Add a flag”")
            self.assertEqual(shown[""], ["4 things wait for you, no Run is at work, no Order is in line."])
            self.assertEqual(self.said("inbox").splitlines(), ["Waiting for you:", *("  " + line for line in shown[status.WAITS])])
        self.assertIn("\nSIA is not running, so nothing starts yet. `sia serve` starts it.\n", self.said("approve", "1", "2", "3"))
        with self.subTest("in line"):
            shown = parts(self.said("status"))
            self.assertEqual(shown[status.IN_LINE], ["#1  “Add a flag”", "#2  “Break it”", "#3  “Paint it”"])
            self.assertEqual(self.said("status", "3"), "#3 “Paint it”: you approved it, and it waits in line behind 2 more.\n")
        self.serve(expect=3)
        shown = parts(self.said("status"))
        with self.subTest("a question, an Order that failed, and one without a yes"):
            self.assertEqual(shown[""], ["3 things wait for you, no Run is at work, no Order is in line."])
            self.assertEqual(shown[status.WAITS], [
                'sia answer 1 "..."  Answer this question about Order #3 “Paint it”? “Which colour?”',
                "sia approve 2       It failed. Try it again? #2 “Break it”",
                "sia approve 4       Approve this Order? #4 “Later”"])
            self.assertIn("\n\nThese wait for you too:\n  sia approve 2  It failed. Try it again? #2 “Break it”\n"
                          "  sia approve 4  Approve this Order? #4 “Later”\n", self.said("inbox"))
        with self.subTest("what ended"):
            self.assertRegex(shown[status.ENDED][0] + shown[status.ENDED][1], r"#2  “Break it” +failed, \d min ago")
            self.assertRegex(shown[status.ENDED][0] + shown[status.ENDED][1], r"#1  “Add a flag” +done, \d min ago")
        with self.subTest("one Order, one Run"):
            self.assertIn("- Result: waiting for the decision maker's answer", self.said("status", "3"))
            self.assertEqual(self.said("status", "3"), self.said("status", "a-0003"))
            self.assertEqual(self.said("status", "4"), "#4 “Later”: it does not have your yes. `sia approve 4` has it done.\n")
            self.assertIn("SIA has no record of #9", self.said("status", "9", expect=2))
            self.assertIn("is no Order and no Run", self.said("status", "nine", expect=2))
        with self.subTest("the whole record"):
            whole = self.said("status", "--all")
            for n in (1, 2, 3):
                self.assertIn(f"## Run {n} (a-000{n})", whole)
            self.assertIn("Slots: 0 busy of 2.", whole)

    def test_what_failed_is_shown_while_sia_has_paused_itself_because_of_it(self):
        for seats in (1, 2):
            with self.subTest(seats=seats):
                self.home = type(self.home)()
                self.addCleanup(self.home.cleanup)
                self.home.setup({n: FAILS for n in (1, 2)}, parallel=seats, decision=CLI)
                f = self.home.kernel / "config.json"
                f.write_text(json.dumps({**json.loads(f.read_text()), "pause_after_failures": 2}))
                self.approve(2)
                self.home.sia("serve", "--until-idle", timeout=300)
                shown = parts(self.said("status"))
                self.assertIn("SIA paused new work for fake Claude: the last 2 Runs", " ".join(shown[status.HELD_UP]))
                self.assertEqual(shown[status.WAITS], [
                    f"sia approve {n}  It failed. Try it again? #{n} \u201cOrder {n - 1}\u201d" for n in (1, 2)])

    def test_an_order_on_github_that_failed_waits_until_somebody_settles_it(self):
        self.home.setup({n: FAILS for n in (1, 2, 3, 4)}, parallel=2, decision=CLI)
        self.approve(4)
        self.serve()
        waits = lambda: parts(self.said("status")).get(status.WAITS, [])  # noqa: E731
        again = [f"sia approve {n}  It failed. Try it again? #{n} \u201cOrder {n - 1}\u201d" for n in (1, 2, 3, 4)]
        self.assertEqual(waits(), again)
        with self.subTest("the person drops one, holds one and approves one"):
            self.said("order", "drop", "1")
            self.said("order", "hold", "2")
            self.said("approve", "3")
            self.assertEqual(waits(), again[3:])
        with self.subTest("somebody closes the last one on GitHub"):
            self.home.gh.close(4, "Not needed any more")
            self.said("order", "hold", "3")
            self.serve()
            self.assertEqual(waits(), [])

    def test_at_work_then_stopped_then_told_to_go_on(self):
        self.setup_local({1: impl_writes({"sia/one.py": "A = 1\n"}, sleep=60)})
        self.add("Add a flag")
        self.said("approve", "1")
        proc = self.home.background("serve")
        self.addCleanup(proc.communicate, timeout=60)
        self.addCleanup(self.home.sia, "stop")
        self.home.wait_for(lambda: any(a["agent_pgid"] for a in self.home.attempts()))
        self.said("pause", "away until Monday")
        shown = parts(self.said("status"))
        self.assertEqual(shown[""], ["Nothing waits for you, 1 Run is at work, no Order is in line."])
        self.assertEqual(shown[status.AT_WORK], ["#1  “Add a flag”  Run 1, at Implement, 1 min"])
        self.assertEqual(shown[status.HELD_UP], ["sia unpause  You paused new work 1 min ago (away until Monday)"])
        self.said("stop")
        shown = parts(self.said("status"))
        self.assertEqual(shown[status.WAITS], ["sia resume 1  Run 1 is stopped, as you asked: #1 “Add a flag”"])
        text = self.said("status", "1")
        self.assertIn("- Note: You stopped it. Everything it ran has ended, and the workspace is kept.", text)
        self.assertTrue(text.isascii(), text)
        self.assertIn(runs.STOPPED_REASON, (self.home.kernel / "records" / "summary.md").read_text(), "the Kernel reads these words")

    def test_there_is_no_home(self):
        nowhere = self.home.path / "nowhere"
        r = subprocess.run([*SIA, "--home", str(nowhere), "status"], capture_output=True, text=True)
        self.assertIn(f"There is no SIA in {nowhere}. `sia start` sets one up", r.stdout)
        self.assertFalse(nowhere.exists())


# ====================================================================== a home made up from records

class MadeUp(ParallelCase):
    def setUp(self) -> None:
        super().setUp()
        self.config()
        self.k = Kernel(self.home.path)

    def config(self, **more) -> None:
        self.home.kernel.mkdir(exist_ok=True)
        (self.home.kernel / "config.json").write_text(json.dumps({
            "limits": LIMITS, "agent": {"adapter": "fake", "behaviors": {}}, "github": {"kind": "fake"}, "decision_maker": CLI,
            "parallel_attempts": 2, **more}))

    def run_on(self, n: int, title: str = "Fix the parser", **fields) -> dict:
        a = {**self.k.runs.create(f"#{n} {title}", {"number": n, "title": title, "body": ""}), **fields}
        if runs.is_finished(a):
            self.k.record.event("attempt_ended", a["id"], status=a["status"])
        self.k.runs.save(a)
        return a

    def approve(self, *numbers: int, title: str = "Fix the parser") -> None:
        for n in numbers:
            desks.sia(self.k).items.lock(n, title, "", "approved")
            desks.sia(self.k).items.set_approved(n, True)

    def ask(self, a: dict) -> None:
        try:
            status.workflow_host.decision_maker(self.k).ask("Which colour?", "", f"{a['id']}:q")
        except status.decision.Waiting:
            pass

    def shown(self, columns: int = 0) -> str:
        return status.screen(self.k, columns)

    def part(self, heading: str) -> list[str]:
        return parts(self.shown()).get(heading, [])

    def running(self) -> None:
        """SIA runs, as another process holds its lock."""
        f = open(self.home.kernel / "supervisor.lock", "a")
        self.addCleanup(f.close)
        fcntl.flock(f, fcntl.LOCK_EX)


class AtWork(MadeUp):
    def test_the_station_where_each_order_stands(self):
        for station, called, fields in (
                ("starting", {}, {}),
                ("at Implement", {"role": "implementer"}, {}),
                ("at Review", {"role": "reviewer"}, {"phase": "work"}),
                ("at Page-plan", {"role": "implementer", "station": "page-plan"}, {}),  # of a project's own Line
                ("at Check", {"role": "reviewer"}, {"phase": "verify"}),
                ("in line for Check", {"role": "reviewer"}, {"phase": "verify", "in_line": True}),
                ("at Check", {}, {"phase": "project_land", "project": {"name": "my-app"}}),
                ("at Deliver", {}, {"phase": "project_land", "project": {"name": "my-app", "pr": 3}})):
            with self.subTest(station, **fields):
                a = self.run_on(5, status="running", **fields)
                if called:
                    self.k.record.event("call_started", a["id"], **called)
                self.assertEqual(self.part(status.AT_WORK)[-1].split("  ")[-1], f"Run {a['number']}, {station}, 1 min")

    def test_one_run_says_it_too(self):
        for resumes, said in ((0, ""), (2, " since it went on; stopped and resumed 2 times")):
            with self.subTest(resumes=resumes):
                a = self.run_on(5, status="running", agent_pgid=2**30, resumes=resumes, active_seconds=90.0 * resumes)
                self.k.record.event("call_started", a["id"], role="implementer")
                self.assertRegex(status.one(self.k, a["id"])[1],
                                 rf"\n- Result: in progress, at Implement\n- At work for \d+ s{said}\n")

    def test_a_run_that_review_passed_is_not_done_yet(self):
        a = self.run_on(5, status="succeeded", phase="work", reason="Review passed the change.", agent_pgid=2**30)
        self.k.record.event("call_started", a["id"], role="reviewer")
        self.assertIn("\n- Result: in progress, at Review\n- Note: Review passed the change.\n", status.one(self.k, a["id"])[1])
        self.assertIn('- Run 1 (a-0001): on Order #5 "Fix the parser", in progress', workflow_host._runs_in_progress(desks.sia(self.k)))
        for state, phase, said in (("running", "work", "in progress"), ("succeeded", "verify", "in progress"), ("succeeded", "done", "done"),
                                   ("failed", "work", "failed"), ("stopped", "check", "stopped, waiting for you to resume or abandon it")):
            with self.subTest(state, phase=phase):
                self.assertEqual(runs.status_plain({"status": state, "phase": phase}), said)


class InLine(MadeUp):
    def test_the_next_three_and_how_many_there_are(self):
        self.approve(4, 5, 6, 7, 8)
        self.run_on(4, status="succeeded")   # done; its record keeps the yes
        self.run_on(5, status="running")
        desks.put_first(desks.sia(self.k), 8)
        shown = parts(self.shown())
        self.assertEqual(shown[""], ["Nothing waits for you, 1 Run is at work, 3 Orders are in line."])
        self.assertEqual([x.split()[0] for x in shown[status.IN_LINE]], ["#8", "#6", "#7"])
        self.assertTrue(shown[status.IN_LINE][0].endswith("you put it first"))
        self.approve(9)
        self.assertEqual(len(parts(self.shown())["In line (3 of 4)"]), 3)

    def test_an_order_waits_for_the_run_that_proposed_it(self):
        self.approve(6)
        desks.sia(self.k).items.set_source(6, self.run_on(5, status="running")["id"])
        self.assertTrue(self.part(status.IN_LINE)[0].endswith("after Run 1"))

    def test_an_order_done_once_is_in_line_after_a_later_yes(self):
        self.run_on(4, status="succeeded")
        self.approve(4)
        lock = json.loads((f := self.home.kernel / "state" / "items.json").read_text())
        lock["4"]["lock"]["locked_at"] = datetime.fromtimestamp(time.time() + 60).astimezone().isoformat(timespec="seconds")
        f.write_text(json.dumps(lock))
        self.assertEqual(self.part(status.IN_LINE), ["#4  “Fix the parser”"])

    def test_a_run_that_goes_on_without_a_person_does_not_wait_for_one(self):
        self.running()
        for kind in ("crash", "seat"):
            self.run_on(5, status="stopped", stop_kind=kind, reason="It was cut off.")
        told = self.run_on(6, status="stopped", stop_kind="person", reason=runs.STOPPED_REASON)
        self.assertEqual(parts(self.shown())[""][0], "1 thing waits for you, no Run is at work, 2 Orders are in line.")
        status.resuming.request(self.k, [told])
        shown = parts(self.shown())
        self.assertEqual(shown[""][0], "Nothing waits for you, no Run is at work, 3 Orders are in line.")
        self.assertIn("#6  “Fix the parser”  Run 3 goes on by itself", shown[status.IN_LINE])


class Idle(MadeUp):
    def test_what_gives_sia_work(self):
        self.running()
        self.config(github={"kind": "fake", "repo": "you/my-sia"})
        self.assertIn("SIA is running and has nothing to do. Open an issue in you/my-sia on GitHub, then say yes", self.shown())
        self.config(picking={"enabled": True})
        self.assertIn("SIA is running and has nothing to do. SIA picks its next work by itself. Open an issue in ", self.shown())
        gates.pause(self.k, "a demo today")
        self.assertIn("SIA is running, and nothing is at work. ", self.shown())
        gates.end_pause(self.k)
        self.config(github={"kind": "local"}, projects={"my-app": {"repo": "local/my-app", "branch": "main", "check": ["true"]}})
        self.assertIn("Write an Order with `sia order add --project my-app --title", " ".join(self.shown().split()))
        shop = {"repo": "ann/shop", "branch": "main", "check": ["true"]}
        for projects, says in (({"shop": shop}, "Write an Order with `sia order add --project shop --title"),
                               ({"shop": {**shop, "queue": "own"}}, "Open an issue in ann/shop on GitHub, then say yes with `sia approve shop#<number>`."),
                               ({"shop": {**shop, "queue": "own"}, "blog": {**shop, "repo": "ann/blog", "queue": "own"}},
                                "Open an issue in the repository of a project on GitHub, then say yes with `sia approve <project>#<number>`."),
                               ({"shop": {**shop, "queue": "own"}, "blog": {**shop, "repo": "ann/blog"}}, "`sia order add --project blog --title")):
            with self.subTest(says):
                self.config(github={"kind": "local"}, projects=projects)
                self.assertIn(says, " ".join(self.shown().split()))


    def test_a_yes_while_sia_changes_to_another_kernel(self):
        """Nobody holds its lock for about a second then, and the Order starts all the same."""
        self.config()
        n, heart = self.home.gh.create_issue("Add a flag", "Acceptance: it works."), self.home.kernel / "state" / "dispatcher-heartbeat"
        heart.parent.mkdir(exist_ok=True)
        heart.touch()
        self.assertEqual(self.k.approve([n], starts="sia serve"), (0, f"#{n} approved and locked."))


class Lately(MadeUp):
    def test_how_each_order_ended(self):
        """An Order that was worked on twice stands there once, and one for which nothing had to change does not look like any other."""
        self.run_on(6, status="failed", reason="The decision maker is to choose a name first.")
        unchanged = self.run_on(7, status="succeeded", phase="done")
        self.k.record.event("no_candidate", unchanged["id"], version=3)
        self.run_on(5, status="abandoned", reason="The decision maker dropped #5.")
        self.assertEqual([row.split("  ")[-1].strip() for row in self.part(status.ENDED)],
                         ["given up, 1 min ago", "done without a change, 1 min ago", "failed, 1 min ago"])
        self.assertIn("\n- Result: given up\n- Note: You dropped #5.\n", status.one(self.k, "5")[1])
        self.assertIn("\n- Note: The decision maker is to choose a name first.\n", status.one(self.k, "6")[1])
        self.run_on(5, status="succeeded", phase="done")
        self.assertEqual([(row.split()[0], row.split("  ")[-1].strip()) for row in self.part(status.ENDED)],
                         [("#5", "done, 1 min ago"), ("#7", "done without a change, 1 min ago"), ("#6", "failed, 1 min ago")])


class Waits(MadeUp):
    def test_the_command_that_settles_each_thing(self):
        self.ask(self.run_on(5, status="waiting"))
        a = self.run_on(6, "Faster checks", status="waiting", phase="kernel_waiting")
        pending = status.kernel_gate.state_dir(self.k) / "pending"
        pending.mkdir(parents=True)
        (pending / "one.json").write_text(json.dumps({"run": a["id"], "fingerprint": "f" * 64, "summary": ""}))
        keeper.escalate(self.k, '#7 "Drop the old check" is yours to decide: too risky for me', "order:7", "k-0001")
        keeper.escalate(self.k, "The disk is nearly full", "disk", "k-0001")
        self.run_on(8, "Read the config once", status="limit_reached")
        self.run_on(9, "A shorter log", status="stopped", stop_kind="crash", kernel_line={"base": "k2"})
        self.k.record.event("guard_rolled_back", None, kernel="k1", previous="k2")
        self.assertEqual(self.part(status.WAITS), [
            'sia answer 1 "..."  Answer this question about Order #5 “Fix the parser”? “Which colour?”',
            "sia approve 7       Approve this Order? #7 “Drop the old check”",
            "sia keeper read 2   Please look at this: “The disk is nearly full”",
            "sia kernel-pending  Use this change to the Kernel? #6 “Faster checks”",
            "sia resume 3        Run 3 reached its limit, so raise the limit first: #8 “Read the config once”",
            "sia abandon 4       Run 4 changes a Kernel that the guard went back from: #9 “A shorter log”"])


    def given_up(self) -> int:
        """An Order that failed under a Kernel which did not record it. Only its label on GitHub says so."""
        sia = desks.sia(self.k)
        n = sia.gh.create_issue("Drop the old check", "")
        sia.items.lock(n, "Drop the old check", "", "approved")
        sia.gh.add_label(n, order_ops.FAILED_LABEL)
        return n

    def test_an_order_that_failed_waits_unless_it_is_taken_care_of(self):
        waits, held, at_work = (self.given_up() for _ in range(3))
        self.assertEqual(self.part(status.WAITS), [])
        order_queue.take_next(desks.sia(self.k))
        order_moves.command(self.k, "hold", held)
        self.run_on(at_work, status="running")
        self.assertEqual(self.part(status.WAITS), [f"sia approve {waits}  It failed. Try it again? #{waits} \u201cDrop the old check\u201d"])

    def test_what_the_person_does_while_sia_looks_at_github_counts(self):
        listed = github_channel.FakeGitHub.list_issues
        for move in ("drop", "hold", "approve"):
            n, left = self.given_up(), [move]

            def listing(gh):
                seen = listed(gh)
                if left:
                    order_ops.approve(self.k, [n]) if left.pop() == "approve" else order_moves.command(self.k, move, n)
                return seen
            with self.subTest(move), mock.patch.object(github_channel.FakeGitHub, "list_issues", listing):
                order_queue.take_next(desks.sia(self.k))
                self.assertEqual((left, self.part(status.WAITS)), ([], []))

    def test_a_run_that_fails_after_its_order_was_dropped_brings_nothing_back(self):
        sia = desks.sia(self.k)
        n = sia.gh.create_issue("Drop the old check", "")
        self.approve(n)
        order_moves.command(self.k, "drop", n)
        order_queue.settle_item(self.k, self.run_on(n, status="failed"), "")
        self.assertEqual(self.part(status.WAITS), [])

    def test_a_yes_counts_whenever_github_gets_the_label_of_the_failure_before_it(self):
        sia, gh = desks.sia(self.k), github_channel.FakeGitHub

        def yes_then(real, *before):
            """The GitHub call `real`, with these done right before it, once."""
            left = list(before)

            def call(*args):
                while left:
                    left.pop()()
                return real(*args)
            return call

        for when in ("before the yes", "after the yes", "while SIA adds it", "while the person says yes"):
            with self.subTest(when), mock.patch.object(github_channel, "READ_RETRY_DELAYS", (0, 0, 0)):
                n = sia.gh.create_issue("Drop the old check", "")
                self.approve(n)
                a, yes = self.run_on(n, status="failed"), lambda: order_ops.approve(self.k, [n])
                if when.startswith(("after", "while the person")):  # GitHub misses it, so it is on the to-do list
                    sia.gh.fail_next("add_label", 4)
                with mock.patch.object(gh, "add_label", yes_then(gh.add_label, *([yes] if when == "while SIA adds it" else []))):
                    order_queue.settle_item(self.k, a, "")
                if when != "while SIA adds it":
                    self.assertEqual(self.part(status.WAITS), [f"sia approve {n}  It failed. Try it again? #{n} \u201cFix the parser\u201d"])
                    taken_off = gh.remove_label

                    def then_the_label_comes(*args):
                        taken_off(*args)
                        desks.catch_up(sia)
                    with mock.patch.object(gh, "remove_label", then_the_label_comes if when.startswith("while") else taken_off):
                        yes()
                self.assertEqual(desks.catch_up(sia), 0)
                self.assertEqual(sia.gh.get_issue(n)["labels"].count(order_ops.FAILED_LABEL), when != "before the yes")
                self.assertEqual(order_queue.take_next(sia)["number"], n)
                self.assertNotIn(order_ops.FAILED_LABEL, sia.gh.get_issue(n)["labels"])
                sia.gh.close(n, "")

    def test_a_label_that_cannot_be_taken_off_holds_up_no_order(self):
        sia = desks.sia(self.k)
        n = sia.gh.create_issue("Drop the old check", "", [order_ops.FAILED_LABEL])
        with mock.patch.object(github_channel.FakeGitHub, "remove_label", side_effect=ConfigError("no right to change labels")):
            self.assertTrue(order_ops.approve(self.k, [n])[0])
            self.assertEqual(order_queue.take_next(sia)["number"], n)

    def test_a_yes_that_comes_while_hold_finds_the_run_over_stands(self):
        n = desks.sia(self.k).gh.create_issue("Drop the old check", "")
        self.approve(n)
        self.run_on(n, status="running")

        def over_and_approved_again(desk, n, a):
            self.k.runs.end_segment(a, runs.Finished.failed("The checks failed."))
            order_queue.settle_item(self.k, self.k.runs.get(a["id"]), "")
            order_ops.approve(self.k, [n])
            return a
        with mock.patch.object(order_moves, "_halt", over_and_approved_again):
            order_moves.command(self.k, "hold", n)
        self.assertEqual(order_queue.take_next(desks.sia(self.k))["number"], n)

    def test_a_yes_is_for_the_run_at_work_or_for_the_next_one(self):
        """Its worker says that a Run failed a little after it is over, and the person can say yes again in between."""
        sia = desks.sia(self.k)
        for again in ("while it works", "once it is over", "once it is over and after a hold"):
            with self.subTest(again):
                n = sia.gh.create_issue("Drop the old check", "")
                order_ops.approve(self.k, [n])
                a = self.run_on(n, status="running")
                self.k.works_on(a)
                if again == "while it works":
                    order_ops.approve(self.k, [n])
                self.k.runs.end_segment(a, runs.Finished.failed("The checks failed."))
                if again.endswith("hold"):
                    order_moves.command(self.k, "hold", n)
                if again != "while it works":
                    order_ops.approve(self.k, [n])
                order_queue.settle_item(self.k, a, "")
                self.assertEqual((order_queue.take_next(sia) or {}).get("number"), None if again == "while it works" else n)
                sia.gh.close(n, "")

    def test_an_order_that_was_done_is_done_again_only_after_another_yes(self):
        sia = desks.sia(self.k)
        for looks_first in (True, False):
            with self.subTest(looks_first=looks_first):
                n = sia.gh.create_issue("Drop the old check", "")
                order_ops.approve(self.k, [n])
                a = self.run_on(n, status="running")
                self.k.works_on(a)
                self.k.runs.end_segment(a, runs.Finished.succeeded("Done."))
                order_queue.settle_item(self.k, a, "")
                sia.gh.reopen(n)
                if looks_first:
                    self.assertIsNone(order_queue.take_next(sia))
                order_ops.approve(self.k, [n])
                self.assertEqual((order_queue.take_next(sia) or {}).get("number"), n)
                sia.gh.close(n, "")

    def test_a_lost_record_ties_no_order_to_the_run_that_gets_its_name(self):
        sia = desks.sia(self.k)
        lost, other = (sia.gh.create_issue(title, "") for title in ("Drop the old check", "Sort the names"))
        order_ops.approve(self.k, [lost])
        a = self.run_on(lost, status="running")
        self.k.works_on(a)
        (self.k.state_dir / f"{a['id']}.json").unlink()
        self.assertEqual(self.run_on(other, status="succeeded")["id"], a["id"])
        self.assertEqual(order_queue.take_next(sia)["number"], lost)

    def test_an_order_waits_that_failed_by_itself_while_the_person_held_it(self):
        n = desks.sia(self.k).gh.create_issue("Drop the old check", "")
        self.approve(n)
        a = self.run_on(n, status="running")

        def fails(run):
            self.k.runs.end_segment(run, runs.Finished.failed("The checks failed."))
            return run
        with mock.patch.object(order_moves, "_halt", lambda desk, n, a: fails(a)):
            self.assertIn("ended before it could be stopped, without doing", order_moves.command(self.k, "hold", n)[1])
        order_queue.settle_item(self.k, self.k.runs.get(a["id"]), "")
        self.assertEqual(self.part(status.WAITS), [f"sia approve {n}  It failed. Try it again? #{n} \u201cFix the parser\u201d"])

    def test_an_order_that_sia_proposed_stands_there_once(self):
        self.config(github={"kind": "local"})
        gh = desks.sia(self.k).gh
        mine, proposed = gh.create_issue("Read the config once", ""), gh.create_issue("Sort the names", "")
        try:
            status.workflow_host.decision_maker(self.k).approve(
                picking.APPROVAL_WHAT, picking._order_ask(proposed, "Sort the names", "SIA proposed it", ""), "a-0001:work:1:order:0")
        except status.decision.Waiting:
            pass
        self.assertEqual(self.part(status.WAITS), [
            "sia accept 1   Approve this Order? #2 “Sort the names”",
            f"sia approve {mine}  Approve this Order? #1 “Read the config once”"])


class HeldUp(MadeUp):
    def held_up(self) -> str:
        return " ".join(self.part(status.HELD_UP))

    def test_each_trouble_comes_with_what_to_do(self):
        self.running()
        self.assertEqual(self.held_up(), "")
        a = self.run_on(1, status="running")
        gates.mark_exhausted(self.k, "fake", a, "used up", time.time() + 90 * 60)
        self.k.record.event("github_unavailable", None, error="no route")
        login_check.mark_broken(self.k, "codex", a, "Not logged in")
        self.approve(7)
        items = json.loads((f := self.home.kernel / "state" / "items.json").read_text())
        items["7"]["lock"]["project"] = "my-app"
        f.write_text(json.dumps(items))
        shown = self.held_up()
        self.assertRegex(shown, r"wait +Fake Claude's plan is used up, or it is rate limited, until (\d\d-\d\d )?\d\d:\d\d")
        self.assertRegex(shown, r"wait +GitHub does not answer since \d\d:\d\d\. SIA tries again by itself")
        self.assertNotIn("login", shown, "it waits for the person, so it is said there, and once")
        self.assertRegex(" ".join(self.part(status.WAITS)), r'sia doctor +The login of Codex does not work: "Not logged in"')
        self.assertRegex(shown, r"#7 +It cannot start: The project it points to, my-app, is not connected \(connect it with `sia project onboard`\)")
        self.k.record.event("github_back", None)
        self.assertNotIn("GitHub", self.held_up())

    def test_an_installed_service_is_what_starts_sia_again(self):
        self.assertRegex(self.held_up(), r"^sia serve +SIA is not running\. This starts it$")
        with mock.patch.object(Path, "home", return_value=self.home.path / "person"):
            job = service.unit(self.k.home).file
            job.parent.mkdir(parents=True)
            job.write_text("")
            self.assertRegex(self.held_up(), r"^sia service start +SIA is not running\. This starts it$")

    def test_a_guard_from_another_version_is_said_with_the_command_that_renews_it(self):
        self.running()
        renews = f"python3 {REPO / 'guard'} install --home {self.k.home}"
        subprocess.run([sys.executable, *renews.split()[1:]], check=True, capture_output=True)
        self.assertEqual(self.held_up(), "")
        for name, was in ((f.name, f.read_bytes()) for f in sorted((self.home.kernel / "guard").glob("*.py"))):
            (self.home.kernel / "guard" / name).write_bytes(was + b"\n")
            self.assertIn("the guard", self.held_up())
            self.assertIn(renews, re.sub(r"\s+", " ", self.held_up()), name)
            (self.home.kernel / "guard" / name).write_bytes(was)
            self.assertEqual(self.held_up(), "")
        (self.home.kernel / "guard" / "logic.py").unlink()
        self.assertIn(renews, re.sub(r"\s+", " ", self.held_up()))
        subprocess.run([sys.executable, *renews.split()[1:]], check=True, capture_output=True)
        self.assertEqual(self.held_up(), "")

    def test_a_stopped_guard_is_said_unless_the_command_that_starts_sia_starts_it_too(self):
        mark = self.home.kernel / "guard" / "stopped"
        mark.parent.mkdir()
        with mock.patch.object(Path, "home", return_value=self.home.path / "person"):
            job = service.unit(self.k.home).file
            job.parent.mkdir(parents=True)
            for by, installed, said in (("sia stop", True, False), ("sia stop", False, True), ("guard stop", True, True)):
                with self.subTest(by=by, installed=installed):
                    mark.write_text(json.dumps({"by": by}))
                    job.write_text("") if installed else job.unlink(missing_ok=True)
                    self.assertEqual("the guard" in self.held_up(), said, self.held_up())
            mark.write_text(json.dumps({"by": "sia stop"}))
            self.running()
            self.assertRegex(self.held_up(), r"^the guard +It is stopped\. To have it watch SIA again: ", "started by hand, SIA works without its guard")

    def test_a_guard_that_has_not_looked_for_five_minutes_is_said_with_the_command_that_starts_it(self):
        state = self.home.kernel / "guard" / "state.json"
        state.parent.mkdir()
        state.write_text("{broken")  # only its time counts, not what is in it
        hour_ago = time.time() - 3600
        os.utime(state, (hour_ago, hour_ago))
        self.assertNotIn("the guard", self.held_up(), "SIA does not run")
        self.running()
        shown = re.sub(r"\s+", " ", self.held_up())
        then = datetime.fromtimestamp(hour_ago)
        clock = then.strftime("%H:%M" if then.date() == datetime.now().date() else "%m-%d %H:%M")
        self.assertRegex(shown, rf"the guard +It last looked at {re.escape(clock)}\. To start it again: ")
        job = "systemd" if sys.platform == "linux" else "launchd"
        self.assertIn(f"`python3 {self.k.kernel_dir / 'guard'} {job} --home {self.k.home}` prints its job", shown)
        self.assertIn("“Keep it running” in docs/operator-guide.md says what to do with it", shown)
        for columns in (40, 72, 100):
            rendered = self.shown(columns)
            self.assertIn("It last looked", rendered, f"a narrow screen keeps the row ({columns} columns)")
            self.assertIn(f"`python3 {self.k.kernel_dir / 'guard'} {job} --home {self.k.home}`", rendered,
                          f"and the command in one line, to be copied ({columns} columns)")
        ten_minutes_ago = time.time() - 600
        os.utime(state, (ten_minutes_ago, ten_minutes_ago))
        self.assertIn("It last looked 10 min ago.", self.held_up())
        a_minute_ago = time.time() - 60
        os.utime(state, (a_minute_ago, a_minute_ago))
        self.assertNotIn("It last looked", self.held_up(), "a minute old is fresh")
        os.utime(state, (hour_ago, hour_ago))
        mark = self.home.kernel / "guard" / "stopped"
        mark.write_text(json.dumps({"by": "guard stop"}))
        self.assertNotIn("It last looked", self.held_up(), "the guard is stopped, and the row above says that")
        self.assertIn("It is stopped", self.held_up())
        self.assertIn("It is stopped", self.shown(40), "a narrow screen keeps the stopped warning")
        mark.unlink()
        state.unlink()
        self.assertNotIn("It last looked", self.held_up(), "a guard that never looked")
        self.assertEqual(self.held_up(), "")

    def test_a_disk_that_is_nearly_full(self):
        self.running()
        with mock.patch.object(shutil, "disk_usage", return_value=SimpleNamespace(free=3 * 2 ** 29)):
            self.assertEqual(re.sub(r"\s+", " ", self.held_up()),
                             "sia tidy --days 1 New work waits: only 1.5 GB are free on the disk, and SIA starts nothing new under 2 GB. This "
                             "deletes SIA's own copies of work that it finished more than a day ago")
        self.assertEqual(self.held_up(), "")

    def test_an_order_that_the_person_holds(self):
        self.approve(5, 6)
        self.run_on(5, status="stopped", stop_kind="person", reason=runs.STOPPED_REASON)
        for n in (5, 6):
            desks.sia(self.k).items.hold(n)
        shown = parts(self.shown())
        self.assertEqual(shown[""], ["Nothing is going on. Open an issue in the repository of your SIA on GitHub, then say yes with",
                                     "`sia approve <number>`."])
        self.assertIn("sia resume 1   You hold #5 “Fix the parser”", shown[status.HELD_UP])
        self.assertIn("sia approve 6  You hold #6 “Fix the parser”", shown[status.HELD_UP])
        self.assertEqual(status.one(self.k, "6"), (0, "#6 “Fix the parser”: you hold it. `sia approve 6` has it done."))

    def test_failures_in_a_row(self):
        for n in range(1, 6):
            self.run_on(n, status="failed", programs={"implementer": "fake", "reviewer": "fake"})
        self.assertRegex(self.held_up(), r"sia unpause +SIA paused new work for .*: the last 5 Runs with ")

    def test_an_outage_needs_nothing_from_the_person(self):
        for n in range(1, 6):
            self.k.runs.end_segment(self.run_on(n, programs={"implementer": "fake", "reviewer": "fake"}), runs.Paused.for_model("No answer."))
        self.assertRegex(self.held_up(), r"wait +SIA paused new work for .*: the last 5 Runs with .*\. Dispatch reopens by itself when one of ")
        held, = json.loads(status.for_a_program(self.k))["held_programs"]
        self.assertEqual((held["kind"], held["settled_by"]), ("failures", ""))

    def test_a_wrong_config_is_said_with_its_reason(self):
        self.config(limits={})
        self.assertRegex(self.held_up(), r"edit config\.json +The resource limits are not all filled in")
        self.config(keeper={"mode": "loud"})
        self.assertRegex(self.held_up(), r"edit config\.json +The Kernel config's keeper")
        self.config(kernel_line={"enabled": True, "scope": "all", "approver": "checks"})
        self.assertRegex(self.held_up(), r'edit config\.json +kernel_line\.approver "checks" cannot go with ')

    def test_what_cannot_be_read_is_not_shown_as_nothing(self):
        self.config(picking={"enabled": True})  # it reads the same records
        self.approve(7)
        self.run_on(5, status="running")
        (self.home.kernel / "state" / "items.json").write_text("{")
        shown = parts(self.shown())
        self.assertIn("1 Run is at work, it is not known what is in line", shown[""][0])
        self.assertTrue(shown[status.IN_LINE][0].startswith("Not known: "))
        self.assertIn("  sia doctor  SIA cannot read its own records: ", self.k.inbox(beside=status.beside_the_inbox)[1])
        self.config(decision_maker={})
        self.assertEqual(self.k.inbox(beside=status.beside_the_inbox)[0], runs.EXIT_REFUSED)

    def test_a_damaged_inbox_still_shows_what_waits(self):
        self.ask(self.run_on(5, status="waiting"))
        self.run_on(6, status="stopped", stop_kind="person", reason=runs.STOPPED_REASON)
        f = self.home.kernel / "channel" / "inbox.json"
        items = json.loads(f.read_text())
        items["items"][0].pop("key")
        f.write_text(json.dumps(items))
        shown = parts(self.shown())
        self.assertTrue(shown[""][0].startswith("At least 1 thing waits for you"), shown[""])
        self.assertIn("sia inbox  Item 1 could not be read", shown[status.WAITS])
        self.assertRegex(" ".join(shown[status.HELD_UP]), r"sia inbox +Item 1 in .* is damaged")


class OneOfThem(MadeUp):
    def test_a_number_is_an_order_first_and_a_run_where_there_is_no_such_order(self):
        for n in (5, 1, 1):
            self.run_on(n, status="failed")
        code, text = status.one(self.k, "#1")
        self.assertEqual((code, text.split("\n")[0]), (0, "## Run 3 (a-0003)"))
        self.assertTrue(text.endswith("Before it, on #1: `sia status a-0002`\n\nRun 1 is about something else: `sia status a-0001`"), text)
        self.assertEqual(status.one(self.k, "3"), status.one(self.k, "a-0003"))
        code, text = status.one(self.k, "other#3")
        self.assertEqual((code, text.split(".")[0]), (2, "No queue is named other"))


class OneScreen(MadeUp):
    """The limit holds in any home: 30 lines of 100 characters, and the width of the terminal."""

    def crowd(self) -> None:
        a = {**self.k.runs.create("R"), "status": "failed"}
        for n in range(1, 743):
            self.k.runs.save({**a, "id": f"a-{n:04}", "number": n, "item": {"number": n, "title": CHINESE if n % 2 else LONG, "body": ""}})
            self.k.record.event("attempt_ended", f"a-{n:04}", status="failed")
        for n in range(800, 820):
            self.run_on(n, LONG, status="running", supervisor_pid=os.getpid())
        for n in range(820, 840):
            self.ask(self.run_on(n, CHINESE, status="waiting"))
        for n in range(840, 860):
            self.run_on(n, LONG, status="limit_reached")
        self.approve(*range(900, 930), title=CHINESE)
        for n in range(930, 940):
            self.approve(n, title=LONG)
            desks.sia(self.k).items.hold(n)
        gates.pause(self.k, "a long reason " * 30)
        gates.mark_exhausted(self.k, "fake", self.k.runs.get("a-0001"), "used up", time.time() + 3600)
        keeper.escalate(self.k, "Look at this. " * 30, "x", None)
        self.config(keeper={"mode": "loud " * 60}, self_resume={"no such setting": 1})

    def test_a_home_with_hundreds_of_runs_and_everything_at_once(self):
        self.crowd()
        shown = self.shown()
        self.assertLessEqual(len(shown.split("\n")), 30)
        self.assertLessEqual(max(map(len, shown.split("\n"))), 100)
        self.assertRegex(shown, r"^41 things wait for you, 20 Runs are at work, 30 Orders are in line\.\n")
        self.assertRegex(shown, r"\nWaits for you \(\d of 41\)\n")
        self.assertRegex(shown, r"\nAt work \(\d of 20\)\n")
        self.assertIn("\nIn line (3 of 30)\n", shown)
        self.assertRegex(shown, r"\nHeld up, and what to do \(\d+ of \d+\)\n  sia unpause")
        self.assertIn("\nLately", shown)
        for columns in (40, 72, 100, 250):
            with self.subTest(columns=columns):
                lines = self.shown(columns).split("\n")
                self.assertLessEqual(len(lines), 30)
                self.assertLessEqual(max(map(status._takes, lines)), min(columns, 100))

    def test_finished_work_stands_there_with_its_way_out_or_not_at_all(self):
        none, way_out = status.Part(), "`sia project leave-out front 1`"
        many = status.Part(tuple(status.Row(f"#{n}", f"{LONG}. It does not fit. Leave it out with {way_out}") for n in range(20)))
        for columns in (60, 80, 100):
            with self.subTest(columns=columns):
                shown = status.text(status.Facts(none, none, none, none, none, many, ""), columns)
                some = int(re.search(r"\((\d+) of 20\)", shown)[1])
                self.assertGreater(some, 0)
                self.assertEqual((shown.count("\n  #"), shown.count(way_out)), (some, some))

    def test_a_command_stands_in_one_line_also_when_it_is_wider_than_the_screen(self):
        self.assertEqual(status._wrapped("To do so: `sia do it`. Or `sia do nothing at all`", 12, whole=True),
                         ["To do so:", "`sia do it`.", "Or", "`sia do nothing at all`"])

    def test_in_a_terminal_a_title_is_cut_where_the_terminal_ends(self):
        self.running()
        self.run_on(5, LONG, status="running")
        ours, its = pty.openpty()
        self.addCleanup(os.close, ours)
        fcntl.ioctl(its, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 72, 0, 0))
        sia = subprocess.Popen([*SIA, "--home", str(self.home.path), "status"], stdout=its)
        os.close(its)
        got = b""
        try:
            while data := os.read(ours, 65536):
                got += data
        except OSError:  # how Linux ends a pseudo-terminal
            pass
        self.assertEqual(sia.wait(60), 0)
        [row] = [x for x in got.decode().replace("\r\n", "\n").split("\n") if "#5" in x]
        self.assertRegex(row, r"^  #5  “Say in the .*…”  Run 1, starting, 1 min$")
        self.assertLessEqual(len(row), 72)


if __name__ == "__main__":
    unittest.main()
