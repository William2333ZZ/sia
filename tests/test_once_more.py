"""SIA tries an Order that failed once more by itself, and never a third time (order_queue.settle_item, ADR-0052).

The Runs are made by hand here, and settled as their worker does it. Whole ones, with both stations in the sandbox, are in
tests/test_orchestration.py (ReturnForFixes) and tests/test_parallel.py. What the second Run gets of the first is in
tests/test_last_try.py. Rerun with one command: python3 -m unittest tests.test_once_more -v
"""
from __future__ import annotations

import unittest
from unittest import mock

from kernel import desks, filelock, kernel_flow, order_moves, order_queue, parallel, picking, projects, runs, status
from tests.test_status import MadeUp, parts

COPY = {"kernel": "review_copy", "ok": True}
FAIL = {"role": "reviewer", "result": {"verdict": "fail", "report": "Tabs are not read."}}
PASS = {"role": "reviewer", "result": {"verdict": "pass", "report": "Good."}}
SHOP = {"kind": projects.KIND, "project": {"name": "shop"}}


class Case(MadeUp):
    """A home with one approved Order."""

    def setUp(self) -> None:
        super().setUp()
        self.gh, self.queue = self.home.gh, desks.sia(self.k)
        self.n = self.order()

    def order(self) -> int:
        n = self.gh.create_issue("Fix the parser", "")
        self.approve(n)
        return n

    def ends(self, status: str = "failed", history=(COPY, FAIL), settled: bool = True, n: int = 0, **fields) -> dict:
        """The next Run on the Order ends like this. settled: False when its worker is killed before it can say so."""
        n = n or self.n
        a = self.run_on(n, status="running")
        self.queue.items.begun(n, a["id"])
        a.update(status=status, reason="Review did not pass it.", history=list(history), **fields)
        self.k.runs.save(a)
        self.k.record.event("attempt_ended", a["id"], status=status)
        if settled:
            order_queue.settle_item(self.k, a, f"What Run {a['number']} made.")
        return a

    def taken(self) -> bool:
        """Whether SIA takes the Order again without another word. If not, it waits for the person, and its label says that it failed."""
        again = self.next() is not None
        self.assertEqual("sia-failed" in self.gh.get_issue(self.n)["labels"], not again)
        return again

    def next(self) -> dict | None:
        """The Order, when SIA looks for work and takes it."""
        return order_queue.take_next(self.queue, taken=range(self.n))

    def reports(self) -> list[str]:
        return [x["text"].split("\n")[0] for x in self.home.decision_log() if x["kind"] == "report"]


class Once(Case):
    def test_the_first_failure_is_tried_again_and_the_second_waits_for_the_person(self):
        first = self.ends()
        self.assertTrue(self.taken())
        self.assertEqual([(e["attempt"], e["issue"]) for e in self.home.events("order_tried_again")], [(first["id"], self.n)])
        self.ends()
        self.assertFalse(self.taken())
        self.assertEqual(len(self.home.events("order_tried_again")), 1)
        self.assertNotIn("again", self.queue.items.file.read_text(), "for a program that reads it, SIA tries nothing once more now")
        self.assertEqual(self.reports(), [
            f"#{self.n} was not done. SIA tries it once more by itself.",
            f"#{self.n} was not done. Its approval is withdrawn; you decide whether to approve it again."])
        with self.subTest("also when the person had it tried again"):
            self.approve(self.n)
            self.ends()
            self.assertFalse(self.taken())

    def test_only_a_failure_that_left_something_to_begin_with_is_the_first(self):
        for history in ((), (FAIL,), ({**COPY, "ok": False}, FAIL)):  # what Review says before it got a change is of the plan
            with self.subTest(history):
                self.ends(history=history)
                self.assertFalse(self.taken())
                self.approve(self.n)
        self.ends()
        self.assertTrue(self.taken())

    def test_a_change_that_passed_review_and_failed_after_it_is_tried_again(self):
        self.ends(history=(COPY, FAIL, PASS, {"role": "implementer", "result": {"done": True}}))
        self.assertTrue(self.taken())

    def test_an_order_that_was_done_and_opened_again_begins_anew(self):
        self.ends()
        self.ends("succeeded", history=(COPY, PASS))
        self.assertEqual(self.gh.get_issue(self.n)["state"], "closed")
        self.gh.reopen(self.n)
        self.approve(self.n)
        self.ends()
        self.assertTrue(self.taken())

    def test_the_failure_of_another_order_does_not_count(self):
        other = self.order()
        self.ends(n=other)
        self.ends(n=other)
        self.ends()
        self.assertTrue(self.taken())

    def test_a_run_whose_worker_was_killed_before_it_settled(self):
        """The next look for work settles it and takes the Order, so that `serve --until-idle` does not end with work in line."""
        self.ends(settled=False)
        self.assertTrue(self.taken())
        self.assertEqual(len(self.home.events("order_settled_late")), 1)
        self.ends(settled=False)
        self.assertIsNone(self.next())
        self.assertFalse(self.taken())

    def test_one_that_somebody_closed_meanwhile_is_not_taken(self):
        """The list of the issues can be older than what GitHub says of the issue itself."""
        self.ends(settled=False)
        listed = self.gh.list_issues()
        self.gh.close(self.n, "")
        with mock.patch.object(type(self.gh), "list_issues", return_value=listed):
            self.assertIsNone(self.next())
        self.assertEqual(self.home.events("order_settled_late"), [])

    def test_a_run_that_is_settled_twice_is_told_once(self):
        """Its worker waits for GitHub while SIA starts anew and settles it."""
        a = self.ends()
        order_queue.settle_item(self.k, a, "")
        second = self.run_on(self.n, status="running")
        self.queue.items.begun(self.n, second["id"])
        order_queue.settle_item(self.k, a, "")
        self.assertEqual(len(self.reports()), 1)

    def test_a_new_title_makes_no_new_order_of_it(self):
        self.ends()
        self.ends()
        self.assertEqual(self.home.sia("approve", str(self.n)).returncode, 0)
        self.ends(item={"number": self.n, "title": "Read tabs", "body": ""})
        self.assertFalse(self.taken())


class ThePersonHasTheNextWord(Case):
    def test_a_change_to_the_kernel(self):
        self.ends(kind=kernel_flow.KIND)
        self.assertFalse(self.taken())

    def test_a_project_whose_tests_never_passed(self):
        self.config(projects={"shop": {"repo": "someone/shop", "check": ["sh", "test.sh"]}})
        shop = projects.registered(self.k)["shop"]
        for passed, again in ((False, False), (None, False), (True, True)):
            with self.subTest(passed=passed):
                projects.tests_found(self.k, shop, passed, "" if passed else "3 failed")
                self.n = self.order()
                self.ends(**SHOP)
                self.assertEqual(self.taken(), again)

    def test_an_order_that_reads_differently_now(self):
        self.gh.edit_body(self.n, "Read tabs and spaces.")
        self.ends()
        self.assertFalse(self.taken())

    def test_github_does_not_answer(self):
        """The next Run looks at the text itself before its first call."""
        self.gh.fail_next("get_issue", -1)
        self.ends()
        self.gh.fail_next("get_issue", 0)
        self.assertTrue(self.taken())

    def test_what_they_said_while_the_run_worked_stands(self):
        for said in ("hold", "drop"):
            with self.subTest(said):
                self.n = self.order()
                a = self.ends(settled=False)
                if said == "hold":
                    self.queue.items.hold(self.n)
                else:
                    self.gh.close(self.n, "not wanted", not_planned=True)
                    self.queue.items.over(self.n)
                order_queue.settle_item(self.k, a, "")
                self.assertIsNone(self.next())
        self.assertEqual(self.home.events("order_tried_again"), [])

    def test_what_they_said_while_github_was_asked_stands(self):
        """SIA reads the text of the Order there before it tries again, and that can take a while."""
        a = self.ends(settled=False)
        with mock.patch.object(desks, "lock_problem", side_effect=lambda desk, n: desk.items.hold(n) or ""):
            order_queue.settle_item(self.k, a, "")
        self.assertIsNone(self.next())
        self.assertEqual(self.home.events("order_tried_again"), [])

    def test_a_yes_that_they_gave_while_the_run_worked_is_for_another_run(self):
        for which in ("the first that failed", "the second"):
            with self.subTest(which):
                a = self.ends(settled=False)
                self.assertEqual(self.home.sia("approve", str(self.n)).returncode, 0)
                order_queue.settle_item(self.k, a, "")
                self.assertTrue(self.taken())
                self.assertIn("You approved it again since then", self.reports()[-1])
        self.assertEqual(self.home.events("order_tried_again"), [])


class WhereItIsSeen(Case):
    def row(self) -> str:
        return parts(self.shown()).get(status.IN_LINE, ["not in line"])[0]

    def test_status_says_that_it_is_the_second_try(self):
        a = self.ends()
        self.assertEqual(self.row(), f"#{self.n}  “Fix the parser”  once more, as Run {a['number']} failed")
        for asked in (a["id"], str(self.n)):
            with self.subTest(asked):
                code, text = status.one(self.k, asked)
                self.assertEqual((code, text.split("\n\n")[-1]), (
                    runs.EXIT_OK, f"#{self.n} “Fix the parser”: SIA tries it once more by itself, and it waits in line, next."))
        self.assertEqual(self.shown().splitlines()[0], "Nothing waits for you, no Run is at work, 1 Order is in line.")

    def test_status_of_a_run_says_only_what_no_run_has_taken_up(self):
        def says(a: dict) -> str:
            return status.one(self.k, a["id"])[1].split("\n\n", 1)[1:]

        first = self.ends(settled=False)
        self.assertEqual(says(first), [], "it is not settled yet")
        order_queue.settle_item(self.k, first, "")
        self.assertEqual(len(says(first)), 1)
        second = self.run_on(self.n, status="running")
        self.assertEqual((says(first), says(second)), ([], []), "a Run that began before SIA wrote down which one a yes is for")
        self.queue.items.begun(self.n, second["id"])
        self.assertEqual((says(first), says(second)), ([], []))
        self.k.runs.save({**second, "status": "abandoned"})
        self.queue.items.fail(self.n, second["id"])
        self.assertEqual((says(first), says(second)), ([], []), "it waits for the person")

    def test_status_says_nothing_of_it_once_they_said_yes_themselves(self):
        self.ends()
        for when in ("while it waits for one more try", "after that failed too"):
            with self.subTest(when):
                self.assertEqual(self.home.sia("approve", str(self.n)).returncode, 0)
                self.assertEqual(self.row(), f"#{self.n}  “Fix the parser”")
                self.assertIn("“Fix the parser”: you approved it, and it waits in line, next.", status.one(self.k, str(self.n))[1])
            self.ends()
            self.assertNotIn("in line", status.one(self.k, str(self.n))[1])

    def test_a_kernel_from_before_it_that_gave_the_order_up_leaves_nothing_of_it(self):
        self.ends()
        records = self.queue.items.file
        records.write_text(records.read_text().replace('"approved": true', '"approved": false'))
        self.assertNotIn("again", self.queue.items.get(self.n))

    def test_a_run_that_is_not_settled_yet_is_no_second_try(self):
        self.ends(settled=False)
        self.assertEqual(self.row(), f"#{self.n}  “Fix the parser”")

    def test_the_order_waits_in_line_for_every_command(self):
        self.ends()
        self.assertEqual(order_moves.stands(self.queue, self.n)[0], order_moves.At.LINE)

    def test_what_came_of_a_round_names_the_order_once(self):
        first, second = self.ends(), self.ends("succeeded", history=(COPY, PASS))
        self.assertEqual(parallel._came_of([first, second]), ([(desks.SIA, self.n)], []))


class PickingCountsOrders(Case):
    def test_an_order_counts_once_it_failed_for_good(self):
        self.config(picking={"enabled": True})
        self.assertEqual(picking.settings(self.k.config.raw())[0].max_failed_items, 2)
        other = self.order()
        with mock.patch.object(picking, "_picked", return_value={self.n: {}, other: {}}):
            self.ends()
            self.ends(n=other)
            self.assertIsNone(picking.gate(self.k), "both wait for one more try")
            self.ends()
            self.assertIsNone(picking.gate(self.k), "one failed twice, and is one")
            a = self.ends(n=other, settled=False)
            self.assertIsNone(picking.gate(self.k), "that Run is not settled yet")
            order_queue.settle_item(self.k, a, "")
            self.assertEqual(picking.gate(self.k).why, f"2 Orders proposed by picking failed in a row (#{self.n}, #{other})")

    def test_where_the_records_of_the_orders_are_damaged_each_failure_counts(self):
        """`sia status` and `sia unpause` ask this too, just when the person needs them."""
        self.config(picking={"enabled": True})
        other = self.order()
        self.ends()
        self.ends(n=other)
        with mock.patch.object(picking, "_picked", return_value={self.n: {}, other: {}}):
            for damaged in ("{", "[]"):
                with self.subTest(damaged):
                    filelock.replace_text(self.queue.items.file, damaged)  # as SIA writes it, so the gate sees each as a change
                    self.assertEqual(picking.gate(self.k).kind, "picking-failed")


if __name__ == "__main__":
    unittest.main()
