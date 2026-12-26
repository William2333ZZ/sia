"""`sia pause` and `sia unpause`: the person pauses new work. What is in work goes on.

Fake agents and a fake GitHub. The tests call the commands, while SIA runs and while it does not, and look at what
starts and at what the person reads.

Rerun with one command: bin/test tests.test_person_pause
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

from kernel import picking
from kernel.records import now
from tests import test_keeper, test_order_moves, test_picking, test_queues
from tests.test_order_moves import ASKS, CLI, writes

BEFORE = "f87e104"  # the Kernel before the pause, and before `held` and `first` in an Order's record


class Pause(test_order_moves.Case):
    def file(self) -> dict | None:
        f = self.home.kernel / "state" / "paused.json"
        return json.loads(f.read_text()) if f.exists() else None

    def test_what_it_says_and_what_it_leaves(self):
        self.home.setup({1: writes(1)}, parallel=2)
        self.approve(1)
        before = now()
        out = self.said("pause", "I am away until Monday.")
        self.assertRegex(out, r"^You paused new work at \d{4}-\d\d-\d\d \d\d:\d\d \(I am away until Monday\): SIA starts nothing new\. "
                              r"`sia unpause` ends it\.")
        since = self.file()["since"]
        self.assertEqual(self.file(), {"since": since, "why": "I am away until Monday."})
        self.assertTrue(before <= since <= now())
        self.assertIn(out.split("ends it.")[0], self.said("status", "--all"))
        self.said("pause")
        self.assertEqual(self.file(), {"since": since, "why": "I am away until Monday."}, "asked for again, it is the same pause")
        for parallel in (2, 1):
            with self.subTest(parallel=parallel):
                self.config(parallel_attempts=parallel)
                self.assertIn("You paused new work", self.said("serve", "--until-idle"))
        self.assertIn("`sia unpause`", self.said("run", "do this", expect=2))
        self.assertEqual(self.home.attempts(), [])
        self.assertIn("Your pause is over: SIA starts new work again once it runs", self.said("unpause"))
        self.assertIsNone(self.file())
        self.assertNotIn("You paused", self.said("status", "--all"))
        self.assertIn("nothing to reopen", self.said("unpause"))
        self.serve()
        self.assertEqual(self.ended(1), ("closed", "completed"))

    def test_what_is_in_work_goes_on(self):
        """It lands, a question can be answered, and its Run goes on. The pause outlives the dispatcher."""
        self.home.setup({1: writes(1, sleep=4), 2: ASKS, 3: writes(3)}, parallel=2, decision=CLI)
        self.approve(2)
        serve = self.serving()
        self.in_work(1, 2)
        self.said("pause")
        self.approve(1)  # the third, only now: the question of the second frees a seat, on a busy machine before the pause is there
        self.home.wait_for(lambda: "which colour?" in self.said("inbox") and self.ended(1) == ("closed", "completed"))
        self.said("stop")
        serve.wait(timeout=30)
        self.serving()
        self.said("answer", "1", "blue")
        self.home.wait_for(lambda: self.ended(2) == ("closed", "completed"))
        self.assertEqual(self.picked(), ["#1", "#2"])
        self.assertIn("SIA starts new work again.", self.said("unpause"))
        self.home.wait_for(lambda: self.ended(3) == ("closed", "completed"))

    def test_the_orders_of_a_project_wait_too(self):
        for parallel in (2, None):
            with self.subTest(parallel=parallel):
                self.setUp()
                self.own({1: writes(1)}, parallel=parallel)
                self.front_item()
                self.said("pause")
                self.serve()
                self.assertEqual(self.home.attempts(), [])
                self.said("unpause")
                self.serve()
                self.assertEqual(self.picked(), ["front#1"])

    def test_it_ends_with_a_broken_config_too(self):
        self.home.setup({}, parallel=2)
        self.said("pause")
        (self.home.kernel / "config.json").write_text("{")
        self.assertIn("Your pause is over", self.said("unpause"))
        self.assertIsNone(self.file())

    def test_a_file_that_cannot_be_read_is_a_pause(self):
        self.home.setup({1: writes(1)}, parallel=2)
        self.approve(1)
        for text in ("{", "[]"):
            with self.subTest(text):
                (self.home.kernel / "state" / "paused.json").write_text(text)
                self.assertIn("You paused new work: SIA starts nothing new.", self.said("status", "--all"))
                self.serve()
                self.assertEqual(self.home.attempts(), [])
        self.said("unpause")
        self.assertIsNone(self.file())

    def test_the_kernel_before_starts_with_what_this_one_wrote(self):
        old = test_queues.old_kernel(BEFORE)
        if old is None:
            self.skipTest(f"the previous Kernel ({BEFORE}) cannot be fetched here")
        self.addCleanup(shutil.rmtree, old, True)
        self.home.setup({n: writes(n) for n in (1, 2, 3)}, parallel=2)
        self.approve(3)
        self.order("hold", 1)
        self.order("first", 3)
        self.said("pause", "why")
        for args in (("status",), ("serve", "--until-idle"), ("status",)):
            r = subprocess.run([sys.executable, str(old / "bin" / "sia"), "--home", str(self.home.path), *args],
                               capture_output=True, text=True, timeout=300)
            self.assertNotIn("Traceback", r.stdout + r.stderr)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(self.picked()), ["#2", "#3"], "it keeps to the approval that was taken back")
        self.assertEqual(self.file()["why"], "why", "the pause is still there for the Kernel that knows it")


class Picking(test_picking.Case):
    def test_no_round_starts(self):
        self.home.setup_picking(test_picking.picker(test_picking.order("give hello a --name option")),
                                {"max_empty_rounds": 1}, decision=CLI)
        self.home.sia("pause")
        self.serve()
        self.assertEqual(self.home.attempts(), [])
        self.home.sia("unpause")
        self.serve()
        self.assertTrue(self.home.picking_runs())

    def test_a_round_in_flight_approves_nothing_by_itself(self):
        self.home.setup_picking(test_picking.picker(test_picking.order("give hello a --name option"), sleep=4),
                                {"auto_approve": True, "max_empty_rounds": 1}, decision=CLI, implementers={1: writes(1)})
        serve = self.home.background("serve", "--until-idle")
        self.home.wait_for(lambda: any(a["agent_pgid"] for a in self.home.picking_runs()))
        self.home.sia("pause")
        serve.communicate(timeout=60)
        self.assertEqual(self.home.approved(), set())
        self.assertEqual([i["what"] for i in self.home.inbox()], [picking.APPROVAL_WHAT])
        self.assertIn("you paused new work", self.home.sia("inbox").stdout)


class Keeper(test_keeper.OrderMixin, test_picking.Case):
    APPROVES = test_keeper.verdict(1, "approve", "small", evidence=("Give hello a --name option",))
    ORDER = ("Give hello a --name option", "Acceptance: with a name it prints hello and the name.")

    def test_it_approves_no_order_meanwhile(self):
        n, = self.placed(self.ORDER, behavior=test_keeper.proposes(self.APPROVES), orders="act")
        self.sia_ok("pause")
        self.serve()
        self.assertEqual(self.home.approved(), set())
        self.sia_ok("unpause")
        self.serve()
        self.assertEqual(self.verdicts(), [(n, "approve", "done")])

    def test_a_round_in_flight(self):
        self.placed(self.ORDER, behavior=test_keeper.proposes(self.APPROVES, sleep=4), orders="act")
        serve = self.home.background("serve", "--until-idle")
        self.home.wait_for(lambda: self.launched() and list(self.launched()[-1].rglob("fake-calls.jsonl")))
        self.sia_ok("pause")
        serve.communicate(timeout=60)
        self.assertEqual(self.home.approved(), set())
        self.assertEqual([r["outcome"] for r in self.rounds()], ["paused"])
