"""The empty-round pause of picking lifts by itself when one of picking's inputs has changed (#885).

No instance is started: what the dispatcher asks picking (catch_up, lift_empty_pause, maybe_start) is asked in this process,
against a Kernel handle that keeps its Runs in a list and its record in a temporary folder.
"""
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import gates, kernel_gate, picking, supervisor
from kernel.records import Record

OWNER = "owner/goal"


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.cfg = {"picking": {"enabled": True, "goal_repo": OWNER}}
        self.attempts, self.approvals = [], {}
        self.issues = [{"number": 1, "state": "open", "labels": []}]
        self.goal = [{"number": 1, "state": "open", "labels": ["plan"], "author": "owner", "comment_authors": []}]
        config = SimpleNamespace(raw=lambda: self.cfg, checked=lambda: SimpleNamespace(pause_after_failures=2))
        store = SimpleNamespace(all=lambda: list(self.attempts), save=lambda a: None)
        self.k = SimpleNamespace(kernel_dir=self.dir, config=config, runs=store, record=Record(self.dir))
        self.desk = SimpleNamespace(items=SimpleNamespace(load=lambda: self.approvals),
                                    gh=SimpleNamespace(list_issues=lambda state="open": list(self.issues)))
        goal_desk = SimpleNamespace(gh=SimpleNamespace(list_issues=lambda state="open": list(self.goal)))
        for target, name, value in ((picking.desks, "goal", lambda *a, **kw: goal_desk),
                                    (picking.landing, "start", self.new_run),
                                    (picking, "_write_materials", lambda *a, **kw: None),
                                    (picking, "_write_goal", lambda *a, **kw: None)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def new_run(self, k, request, cfg, **more) -> dict:
        n = len(self.attempts) + 1
        a = {"id": f"a-{n:04d}", "number": n, "status": "running", "history": [], "item": None, **more}
        self.attempts.append(a)
        return a

    def end(self, a: dict, status: str = "succeeded") -> None:
        a["status"] = status
        self.k.record.event("attempt_ended", a["id"], status=status)

    def tick(self) -> bool:
        """One round of the dispatcher as picking sees it; a picking Run that starts ends at once with no draft."""
        picking.catch_up(self.k, self.desk, None)
        picking.lift_empty_pause(self.k, self.desk)
        a =picking.maybe_start(self.k, None, self.desk, None, set())
        if a is not None:
            a["picking"] = {"settled": True, "qualified": 0}
            self.end(a)
        return a is not None

    def pause(self) -> None:
        """Two empty rounds, and one more look that notes the inputs: the pause holds."""
        self.assertEqual([self.tick(), self.tick(), self.tick()], [True, True, False])
        self.assertEqual(picking.gate(self.k).kind, picking.EMPTY)

    def lifted(self) -> list[dict]:
        lines = self.k.record.events_file.read_text().splitlines()
        return [e for e in map(json.loads, lines) if e["event"] == gates.PICKING_LIFTED]

    def new_issue(self) -> None:
        self.issues.append({"number": len(self.issues) + 1, "state": "open", "labels": []})

    def answer(self) -> None:
        inbox = self.dir / "channel" / "inbox.json"
        inbox.parent.mkdir(exist_ok=True)
        inbox.write_text(json.dumps({"items": [{"number": 4, "status": "answered"}]}))


class EachInputLifts(Case):
    CHANGES = {"an Order approved": lambda c: c.approvals.update({"9": {"approved": True}}),
               "an Order closed": lambda c: c.issues[0].update(state="closed"),
               "a version or Kernel change installed": lambda c: c.k.record.event("kernel_switched", None, kernel="k2"),
               "a decision-maker answer recorded": lambda c: c.answer(),
               "a new comment on the goal": lambda c: c.goal[0]["comment_authors"].append("Owner"),
               "a new trusted issue": lambda c: c.new_issue()}

    def test_the_table_names_these_six_inputs(self):
        self.assertEqual([row[0] for row in picking.LIFTS], list(self.CHANGES))

    def test_each_input_lifts_the_pause_and_the_event_says_what_changed(self):
        for what, change in self.CHANGES.items():
            with self.subTest(what):
                self.setUp()
                self.pause()
                last = self.attempts[-1]["id"]
                change(self)
                self.assertEqual(list(picking.lift_empty_pause(self.k, self.desk)), [what])
                self.assertIsNone(picking.gate(self.k))
                event, = self.lifted()
                self.assertEqual((event["program"], event["round"], list(event["changed"])), ("picking", last, [what]))
                self.assertTrue(event["changed"][what])
                self.doCleanups()

    def test_a_goal_comment_by_someone_else_or_an_unreadable_listing_lifts_nothing(self):
        self.pause()
        self.goal[0]["comment_authors"].append("stranger")
        self.desk.gh.list_issues = mock.Mock(side_effect=RuntimeError("GitHub is down"))
        self.assertEqual(picking.lift_empty_pause(self.k, self.desk), {})
        self.assertEqual(self.lifted(), [])


class WithoutAChangeItStays(Case):
    def test_the_pause_stays_status_says_why_and_what_lifts_it_and_unpause_still_works(self):
        self.pause()
        for _ in range(20):
            self.assertFalse(self.tick())
        self.assertEqual((len(self.attempts), self.lifted()), (2, []))
        said = gates.text(picking.gate(self.k))
        for must in ("2 picking rounds in a row produced no draft", "lifts by itself", "`sia unpause`",
                     *(row[0] for row in picking.LIFTS)):
            self.assertIn(must, said)
        code, text = supervisor.Kernel.unpause(self.k)
        self.assertEqual(code, 0, text)
        self.assertIn("SIA picks its own work again", text)
        self.assertTrue(self.tick())


class ItCannotLoop(Case):
    def test_fifty_rounds_with_one_change_start_at_most_two_picking_runs_after_it(self):
        self.pause()
        started = []
        for n in range(50):
            if n == 5:
                self.new_issue()
            started.append(self.tick())
        self.assertEqual(started[:5], [False] * 5)
        self.assertEqual(sum(started), 2, "one lift, then the two-empty-rounds rule again")
        self.assertEqual(len(self.lifted()), 1, "the same change does not lift twice")
        self.assertEqual(picking.gate(self.k).kind, picking.EMPTY)


class OtherPausesAreUntouched(Case):
    """Only the empty-round pause lifts: after a lift every other pause is as it was."""

    def lift(self) -> None:
        self.pause()
        self.new_issue()
        self.assertTrue(picking.lift_empty_pause(self.k, self.desk))

    def test_failures_in_a_row_of_a_program(self):
        for _ in range(2):
            self.end(self.new_run(None, "", None, programs={"implementer": "fake"}), "failed")
        self.lift()
        self.assertEqual(gates.failure_streak(self.k, 2), {"fake": [1, 2]})

    def test_picked_orders_failing_in_a_row(self):
        first = self.new_run(None, "", None, kind="picking", picking={"qualified": 2, "results": [{"issue": 5}, {"issue": 6}]})
        self.end(first)
        for n in (5, 6):
            self.end(self.new_run(None, "", None, item={"number": n}), "failed")
        self.assertEqual(picking.gate(self.k).kind, "picking-failed")
        self.new_issue()
        for _ in range(3):
            self.assertFalse(self.tick())
        self.assertEqual((picking.gate(self.k).kind, self.lifted()), ("picking-failed", []))
        self.assertNotIn("lifts by itself", gates.text(picking.gate(self.k)))

    def test_picked_orders_that_failed_under_the_empty_pause_still_hold_picking_after_a_lift(self):
        first = self.new_run(None, "", None, kind="picking", picking={"qualified": 2, "results": [{"issue": 5}, {"issue": 6}]})
        self.end(first)
        self.pause()  # the empty-round pause is the one shown; the two failures below come under it
        for n in (5, 6):
            self.end(self.new_run(None, "", None, item={"number": n}), "failed")
        self.assertEqual(picking.gate(self.k).kind, picking.EMPTY)
        self.new_issue()
        self.assertTrue(picking.lift_empty_pause(self.k, self.desk))
        self.assertEqual(picking.gate(self.k).kind, "picking-failed")
        self.assertEqual([self.tick() for _ in range(5)], [False] * 5)

    def test_the_plan_window(self):
        until = time.time() + 3600
        gates.mark_exhausted(self.k, "fake", {"id": "a-0001"}, "usage used up", until)
        self.lift()
        self.assertEqual(gates.exhausted_until(self.k), {"fake": until})

    def test_a_persons_stop(self):
        self.pause()
        stopped = self.new_run(None, "", None, kind="picking", picking={})
        stopped["status"] = "stopped"
        switch = self.dir / "state" / "stop"
        switch.write_text("all")
        self.new_issue()
        self.assertTrue(picking.lift_empty_pause(self.k, self.desk))
        self.assertFalse(self.tick(), "the stopped round still holds picking back")
        self.assertEqual((stopped["status"], switch.read_text()), ("stopped", "all"))

    def test_the_guard(self):
        gate_file = kernel_gate.state_dir(self.k) / kernel_gate.GATE_FILE
        gate_file.parent.mkdir(parents=True)
        closed = json.dumps({"seen": 1, "closed": {"kernel": "k2", "time": "2026-12-14"}, "banned": {}})
        gate_file.write_text(closed)
        self.lift()
        self.assertEqual(gate_file.read_text(), closed)


if __name__ == "__main__":
    unittest.main()
