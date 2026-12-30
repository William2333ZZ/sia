"""An approved Order for the Kernel keeps its yes and waits in line while the Kernel Line cannot begin it (kernel_gate.holds).

The Runs, the approvals and the guard's word are recorded by hand here. A whole Run on the Kernel Line is in
tests/test_kernel_flow.py. Rerun with one command: python3 -m unittest tests.test_kernel_line_full -v
"""
from __future__ import annotations

import time
import unittest
from unittest import mock

from kernel import desks, dispatch, kernel_approval, kernel_gate, order_queue, parallel, workflow_host
from tests.test_status import MadeUp, status


class InLine(MadeUp):
    def setUp(self) -> None:
        super().setUp()
        patch = mock.patch.object(kernel_gate, "not_here", return_value="")  # the Line works on a Mac only, these rules anywhere
        patch.start()
        self.addCleanup(patch.stop)
        self.config(kernel_line={"enabled": True})
        self.records = kernel_approval.state_dir(self.home.kernel)
        self.n = self.order("kernel-line")

    def order(self, *labels: str) -> int:
        n = self.home.gh.create_issue("Fix the parser", "", labels=labels)
        self.approve(n)
        return n

    def next(self, taken=()) -> int | None:
        """The Order that SIA takes when it looks."""
        return (order_queue.take_next(desks.sia(self.k), taken) or {}).get("number")

    def told(self) -> list[str]:
        return [x["text"] for x in self.home.decision_log() if x["kind"] == "report"]

    def test_it_waits_until_the_change_under_way_is_over(self):
        a = self.run_on(99, kind=kernel_gate.KIND, status="running", phase="work")
        for status, phase in (("running", "work"), ("stopped", "work"), ("succeeded", "kernel_verify"),
                              ("waiting", "kernel_waiting"), ("running", "kernel_waiting")):  # at work, checked, before and after its approval
            with self.subTest(status, phase=phase):
                self.k.runs.save({**a, "status": status, "phase": phase})
                self.assertIsNone(self.next())
        self.assertEqual(self.told(), [f"#{self.n} is approved but was not dispatched: the Kernel Line is busy with {a['id']}, "
                                       "and it makes 1 change at a time. It is dispatched by itself after that."])
        self.config(kernel_line={"enabled": True, "max_waiting": 2})
        self.assertEqual(self.next(), self.n, "the owner allows two at a time")
        self.config(kernel_line={"enabled": True})
        for status in ("succeeded", "failed"):
            with self.subTest(status):
                self.k.runs.save({**a, "status": status, "phase": "done"})
                self.assertEqual(self.next(), self.n)

    def test_a_run_that_changes_no_kernel_holds_nothing_back(self):
        self.run_on(99, status="running", phase="work")
        self.assertEqual(self.next(), self.n)

    def test_other_work_goes_on_meanwhile_and_nobody_is_told_that_nothing_is_in_line(self):
        self.run_on(99, kind=kernel_gate.KIND, status="waiting", phase="kernel_waiting")
        self.assertIsNone(self.next())
        parallel._idle_report(self.k, workflow_host.decision_maker(self.k), [], held=False)
        for said in (dispatch.nothing_to_do(self.k), self.told()[-1]):
            self.assertIn("What you approved waits for something else first", said)
        other = self.order()
        self.assertEqual(self.next(), other)
        self.assertTrue(desks.sia(self.k).items.get(self.n)["approved"])
        self.assertNotIn("sia-failed", self.home.gh.get_issue(self.n)["labels"])

    def test_status_shows_the_change_that_everything_waits_for_also_after_its_approval(self):
        why = "The candidate Kernel is approved, but the guard is not in place, so it is not swapped in yet. Install it"
        a = self.run_on(99, kind=kernel_gate.KIND, status="waiting", phase="kernel_waiting", reason=why,
                        kernel_line={"base": "k1", "fingerprint": "f" * 64})
        kernel_approval.submit(self.records, run=a["id"], fingerprint="f" * 64, summary="What changes.", evidence={})
        self.assertTrue(any(row.startswith("sia kernel-pending") for row in self.part(status.WAITS)))
        self.assertNotIn("the guard", self.shown())
        kernel_approval.give_verdict(self.records, run=a["id"], fingerprint="f" * 64, verdict="approve")
        self.assertIn("the guard is not in place, so it is not swapped in yet", " ".join(self.shown().split()))

    def test_it_waits_while_the_line_is_closed(self):
        self.k.record.event("guard_rolled_back", None, previous="kl-a-0009-deadbeef", kernel="k1")
        self.assertIsNone(self.next())
        self.assertIn("`sia reopen-kernel-line`", self.told()[-1])
        kernel_gate.reopen(self.k)
        self.assertEqual(self.next(), self.n)

    def test_it_waits_until_fewer_were_handed_in_or_failed_within_a_day(self):
        for run in ("a-0007", "a-0008"):
            kernel_approval.submit(self.records, run=run, fingerprint="f" * 64, summary="What changes.", evidence={})
        kernel_approval.note_core_review(self.records, run="a-0007", fingerprint="f" * 64, outcome="pass")
        self.assertEqual(self.next(), self.n)
        kernel_approval.note_core_review(self.records, run="a-0009", fingerprint="e" * 64, outcome="fail")
        self.assertIsNone(self.next())
        with mock.patch.object(kernel_gate.time, "time", return_value=time.time() + kernel_gate.DAY_SECONDS):
            self.assertEqual(self.next(), self.n)

    def test_with_the_line_off_it_does_not_wait_for_ever(self):
        self.run_on(99, kind=kernel_gate.KIND, status="waiting", phase="kernel_waiting")
        self.config(kernel_line={"enabled": False})
        self.assertEqual(self.next(), self.n, "its Run is refused, and says how the Line is turned on")


if __name__ == "__main__":
    unittest.main()
