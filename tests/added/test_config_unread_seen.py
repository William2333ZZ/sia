"""A Kernel config that cannot be read is made visible, and the same reason is not recorded again and again (#802, items 2 and 3 of #710).

After the dispatcher rereads a Kernel config that fails the check: the head of `sia status` says it cannot be read and
why; the alert goes into the guard's ALERT.md (the same channel) and is said to the decision maker once; until it is
fixed, the same reason records only one config_reload_failed and alerts only once.

The dispatcher here is a Pool built directly and told to reread round after round; `sia status` is answered by
another Kernel handle (the command line is another process). No instance, no network, no login.
"""
import json
import os
import unittest

from kernel import kernel_flow, kernels, parallel
from kernel.supervisor import Kernel
from tests.added import test_switch_before_config

SAYS = "The Kernel config cannot be read; dispatch stays on the old config"


class Case(test_switch_before_config.Case):
    def break_it(self, **changed) -> str:
        """Writes the config in a form the current Kernel's check fails, rereads for 3 rounds (the file changes again each round); returns the reason the check gave."""
        self.write(**changed)
        for _ in range(3):
            st = self.file.stat()
            os.utime(self.file, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))
            self.rounds(1)
        with self.assertRaises(Exception) as caught:
            parallel.InUse._read(self.pool.conf)
        return str(caught.exception)

    def mend(self) -> None:
        self.file.write_text(json.dumps({**self.good, "parallel_attempts": 2}))
        self.rounds()

    def status(self) -> str:
        code, text = Kernel(self.home).status()
        self.assertEqual(code, 0)
        return text

    def alerts(self) -> list:
        f = self.home / "kernel" / "guard" / "ALERT.md"
        return [x for x in f.read_text(encoding="utf-8").split("## ") if x] if f.exists() else []


class StatusSaysSo(Case):
    def test_a_config_that_does_not_check_is_named_at_the_top_with_the_reason(self):
        self.assertNotIn(SAYS, self.status())
        why = self.break_it(parallel_attempts=0)
        self.assertTrue(why)
        head = self.status().split("\n\n")[0]
        self.assertTrue(head.startswith(SAYS), head)
        self.assertIn(why, head)

    def test_mended_and_reread_it_is_no_longer_said(self):
        self.break_it(parallel_attempts=0)
        self.assertIn(SAYS, self.status())
        self.mend()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.assertNotIn(SAYS, self.status())

    def test_what_a_dispatcher_that_died_left_behind_is_dropped_by_the_next_one(self):
        self.break_it(parallel_attempts=0)
        self.file.write_text(json.dumps(self.good))
        parallel.InUse(self.k, self.pool.cfg)
        self.assertNotIn(SAYS, self.status())


class OncePerReason(Case):
    def setUp(self) -> None:
        super().setUp()
        (self.home / "kernel" / "guard").mkdir()  # the guard is installed: its folder is there

    def count(self) -> tuple:
        return len(self.events("config_reload_failed")), len(self.alerts()), len(self.dm.said)

    def test_three_rounds_of_one_reason_are_one_event_and_one_alert_and_another_reason_one_more(self):
        first = self.break_it(parallel_attempts=0)
        self.assertEqual(self.count(), (1, 1, 1))
        self.assertIn(SAYS, self.alerts()[0])
        self.assertIn(first, self.alerts()[0])
        self.assertIn(first, self.dm.said[0])
        second = self.break_it(models={"nobody": "model-x"})
        self.assertNotEqual(first, second)
        self.assertEqual(self.count(), (2, 2, 2))
        self.assertEqual([e["reason"] for e in self.events("config_reload_failed")], [first[:300], second[:300]])
        self.assertIn(second, self.alerts()[1])
        self.assertIn(second, self.status().split("\n\n")[0])

    def test_after_a_recovery_the_same_reason_counts_as_the_first_again(self):
        first = self.break_it(parallel_attempts=0)
        self.mend()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.assertEqual(self.break_it(parallel_attempts=0), first)
        self.assertEqual(self.count(), (2, 2, 2))

    def test_the_decision_maker_is_not_told_twice_and_the_guards_own_alerts_still_reach_them(self):
        self.break_it(parallel_attempts=0)
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 1)
        with open(self.home / "kernel" / "guard" / "ALERT.md", "a", encoding="utf-8") as f:
            f.write("## 2026-12-13T10:00:00+08:00\n\nguard-says-this\n\n")
        second = self.break_it(models={"nobody": "model-x"})
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 3)
        self.assertIn("guard-says-this", self.dm.said[1])
        self.assertNotIn(SAYS, self.dm.said[1])
        self.assertIn(second, self.dm.said[2])
        self.assertEqual(len(self.alerts()), 3)
        self.assertEqual(self.events("kernel_line_catch_up_failed"), [])


class NoGuardInstalled(Case):
    def test_the_decision_maker_is_told_and_the_guards_directory_is_not_made(self):
        why = self.break_it(parallel_attempts=0)
        self.mend()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.dm.said), 1)
        self.assertIn(why, self.dm.said[0])
        self.assertEqual(self.events("alert_not_written"), [])
        self.assertFalse((self.home / "kernel" / "guard").exists())
        self.assertEqual(kernels.guard_mark_stopped(self.k), (False, ""))


if __name__ == "__main__":
    unittest.main()
