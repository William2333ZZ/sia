"""An Order has at most one unfinished Run at a time (the lesson of live Run a-0114).

a-0111 did #262: in the minutes after review while it was being published and waiting to be swapped in (status "succeeded", not
yet swapped in), the new Kernel's dispatcher
took #262 for free and dispatched it again (a-0114), which ran 23 minutes for nothing. Unfinished = anything other than failed,
abandoned, or succeeded and swapped in (or with nothing to swap in).

Fake agents only. Rerun with one command: python3 -m unittest tests.test_one_run_per_item -v
"""

from __future__ import annotations

import unittest

from tests.test_parallel import Case, impl_writes


class OneRunPerItem(Case):
    def kernel(self):
        from kernel.supervisor import Kernel
        return Kernel(str(self.home.path))

    def started_for(self, n: int, status: str, phase: str) -> dict:
        """As an old Kernel would leave it: a Run doing #n, stopped at the given status and phase."""
        from kernel import desks, landing, order_queue
        k = self.kernel()
        cfg, _ = k.config.startable(k)
        item = order_queue.take_next(desks.sia(k))
        self.assertEqual(item["number"], n)
        a = landing.start(k, f"#{n} {item['title']}", cfg, item)
        a.update(status=status, phase=phase)
        k.runs.save(a)
        return a

    def test_a_run_waiting_to_land_or_for_an_answer_keeps_its_item(self):
        for status, phase in (("succeeded", "landing"), ("waiting", "work"), ("succeeded", "check")):
            with self.subTest(status=status, phase=phase):
                self.home.cleanup()
                self.setUp()
                self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
                n = self.approve(1)[0]
                self.started_for(n, status, phase)
                self.serve()
                self.assertEqual(len(self.home.attempts()), 1, "the same Order was dispatched again")
                self.assertFalse(self.home.events("work_picked"))

    def test_a_duplicate_that_slipped_through_is_closed_before_it_calls_anyone(self):
        from kernel import desks, landing, step
        self.home.setup({1: impl_writes({"sia/x.py": "X = 1\n"})}, parallel=2)
        n = self.approve(1)[0]
        first = self.started_for(n, "succeeded", "landing")
        k = self.kernel()
        cfg, adapter = k.config.startable(k)
        item = {**first["item"]}
        dup = landing.start(k, f"#{n} duplicate", cfg, item)
        landing.close(k, dup, step.run_segment(k, dup, cfg, adapter), more=False)
        dup = k.runs.get(dup["id"])
        self.assertEqual(dup["status"], "abandoned")
        self.assertIn(f"Run {first['number']} already works on", dup["reason"])
        self.assertEqual([c for c in dup["calls"]], [])
        # Closing the duplicate does not touch the Order: the approval stays, and there is no sia-failed.
        self.assertTrue(desks.Items(k.kernel_dir).get(n)["approved"])
        self.assertNotIn("sia-failed", self.home.gh.get_issue(n)["labels"])


if __name__ == "__main__":
    unittest.main()
