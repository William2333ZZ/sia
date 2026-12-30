"""Picking's empty-round pause lifts by itself when an input changed since its last round began (#895)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from kernel import decision, gates, picking, records


class Channel:
    """What a GitHub channel hands the Kernel: trusted issues only. While `down`, its reads fail."""

    def __init__(self):
        self.issues, self.down, self.read_file = [], False, lambda path, ref: "the goal"

    def add(self, **more) -> dict:
        self.issues.append({"number": len(self.issues) + 1, "state": "open", "labels": [], "title": "t", "body": "",
                            "author": "owner", "comments": [], "comment_authors": [], **more})
        return self.issues[-1]

    def list_issues(self, state="open"):
        if self.down:
            raise OSError("EOF")
        return [dict(i) for i in self.issues]


class Looks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.runs, self.approvals, self.taken = [], {}, set()
        self.cfg = {"picking": {"enabled": True, "goal_repo": "owner/goal"}}
        self.gh, self.goal = Channel(), Channel()
        self.k = SimpleNamespace(kernel_dir=self.dir, config=SimpleNamespace(raw=lambda: self.cfg),
                                 runs=SimpleNamespace(all=lambda: self.runs, save=lambda a: None,
                                                      current=lambda also: self.runs,
                                                      kept=lambda what, rests_on, work_out: work_out()),
                                 record=records.Record(self.dir))
        self.desk = SimpleNamespace(gh=self.gh, items=SimpleNamespace(load=lambda: self.approvals))
        for target, name, stand_in in ((picking.landing, "start", self.start),
                                       (picking.desks, "goal", lambda *a, **kw: SimpleNamespace(gh=self.goal)),
                                       (picking, "_write_materials", lambda *a, **kw: None)):
            patch = mock.patch.object(target, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def start(self, k, request, cfg, item=None) -> dict:
        n = len(self.runs) + 1
        self.runs.append({"id": f"a-{n:04d}", "number": n, "request": request, "status": "running", "item": item,
                          "workspace": str(self.dir / f"ws{n}")})
        (self.dir / f"ws{n}" / "review" / picking.PLANNING_DIR).mkdir(parents=True)
        return self.runs[-1]

    def end(self, a: dict, status: str = "succeeded") -> None:
        a["status"] = status
        a.setdefault("picking", {})["settled"] = True  # a picking round: it handed in no draft
        self.k.record.event("attempt_ended", a["id"], status=status)

    def looks(self, n: int = 50, during=lambda: None) -> int:
        """How many picking rounds n dispatcher looks start. Each runs to its empty end at once, after `during`."""
        before = len(self.runs)
        for _ in range(n):
            a = picking.maybe_start(self.k, None, self.desk, None, self.taken)
            if a is not None:
                during()
                self.end(a)
        return len(self.runs) - before

    def lifts(self) -> list[dict]:
        events = map(json.loads, (self.dir / "records" / "events.jsonl").read_text().splitlines())
        return [e["changed"] for e in events if e["event"] == "dispatch_unpaused" and e.get("by") == "picking-inputs"]

    def paused(self) -> dict:
        """Two empty rounds with one Order open and one owner's comment in the goal repository: paused."""
        order = self.gh.add()
        self.said = self.goal.add(comments=["earlier"], comment_authors=["owner"])
        dm = decision.CommandLineDecisionMaker(self.dir)
        with self.assertRaises(decision.Waiting):
            dm.ask("which?", "context", "a-0001:q")
        self.assertEqual(self.looks(5), 2)
        self.assertEqual(picking.gate(self.k).kind, "picking-empty")
        return order

    def test_each_listed_change_lifts_the_pause_once_and_is_recorded(self):
        # An approved Order is taken by a Run at once here: queued, it would hold the next picking round back.
        changes = ((lambda order: (self.approvals.update({"1": {"approved": True}}), self.taken.add(1)), [1]),
                   (lambda order: order.update(state="closed"), [1]),
                   (lambda order: [self.k.record.event(e, None) for e in ("version_installed", "kernel_switched")], 2),
                   (lambda order: decision.CommandLineDecisionMaker(self.dir).reply(1, "answer", "the first"), 1),
                   (lambda order: [self.said[key].append("Owner") for key in ("comments", "comment_authors")], ["#1/1"]),
                   (lambda order: self.gh.add(), [2]))
        for (what, _, _), (change, shown) in zip(picking.LIFTS, changes, strict=True):
            with self.subTest(what):
                self.setUp()
                change(self.paused())
                self.assertLessEqual(self.looks(50), 2, "one change, 50 looks: at most two more rounds")
                self.assertEqual(self.lifts(), [{what: shown}])
                self.assertEqual(picking.gate(self.k).kind, "picking-empty", "two empty rounds pause it again")

    def test_a_change_made_while_the_second_empty_round_was_running_lifts_it(self):
        self.looks(1)
        self.looks(1, during=self.gh.add)  # after the round's materials were written, before it ended
        self.assertEqual(self.looks(50), 2)
        self.assertEqual(self.lifts(), [{"a new trusted issue": [1]}])

    def test_with_no_change_or_a_goal_read_that_fails_or_misses_comments_the_pause_stays_until_sia_unpause(self):
        self.paused()
        self.assertEqual(self.looks(50), 0)
        self.goal.down = True
        self.assertEqual(self.looks(5), 0, "the look could not read the goal repository")
        self.goal.down = False
        self.said["comments_incomplete"] = True
        self.assertEqual(self.looks(5), 0, "the look did not read every comment")
        del self.said["comments_incomplete"]
        self.assertTrue(picking.waiting_for_a_person(self.k))
        self.k.record.event("dispatch_unpaused", None, program=picking.KIND)  # what `sia unpause` does
        gates.clear(self.k, [picking.KIND])
        self.assertEqual(self.looks(1), 1)
        self.goal.down = True
        self.looks(1)  # the round the next pause compares against read nothing there
        self.goal.down = False
        self.assertEqual(picking.gate(self.k).kind, "picking-empty")
        self.assertEqual(self.looks(50), 0, "what a later look reads is not new against a round that read nothing")
        self.assertEqual(self.lifts(), [])

    def test_a_lift_forgets_no_picked_order_that_failed(self):
        self.looks(1)
        self.runs[0]["picking"].update(qualified=1, results=[{"issue": 1}, {"issue": 2}])

        def fails(n: int) -> None:
            self.end(self.start(self.k, f"Order {n}", None, item={"number": n}), "failed")
        fails(1)
        self.assertEqual(self.looks(5), 2)
        self.gh.add()
        self.assertEqual((self.looks(1), len(self.lifts())), (1, 1))
        fails(2)
        self.assertEqual(picking.gate(self.k).kind, "picking-failed", "two in a row, with the lift between them")
        self.k.record.event("dispatch_unpaused", None, program=picking.KIND)  # what `sia unpause` does
        gates.clear(self.k, [picking.KIND])
        self.assertIsNone(picking.gate(self.k), "a person's word starts both counts anew")

    def test_an_order_that_waits_for_the_kernel_line_holds_no_round_back(self):
        self.gh.add(labels=["kernel-line"])
        self.approvals["1"] = {"approved": True}
        self.assertEqual(self.looks(1), 0, "it is the next piece of work")
        with mock.patch.object(picking.kernel_gate, "holds", lambda k, issue: "another change is under way"):
            self.assertEqual(self.looks(1), 1)

    def test_a_pause_for_picked_orders_failing_is_not_lifted_alone_or_behind_an_empty_round_pause(self):
        for empty_rounds, shown in ((0, "picking-failed"), (2, "picking-empty")):
            self.setUp()
            self.looks(1)
            self.runs[0]["picking"].update(qualified=1, results=[{"issue": 1}, {"issue": 2}])
            self.assertEqual(self.looks(empty_rounds), empty_rounds)
            for n in (1, 2):
                self.end(self.start(self.k, f"Order {n}", None, item={"number": n}), "failed")
            self.assertEqual(picking.gate(self.k).kind, shown)
            self.gh.add()
            self.assertEqual((self.looks(50), self.lifts()), (0, []), shown)
