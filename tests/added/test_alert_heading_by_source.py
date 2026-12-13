"""An alert passed on to the decision maker goes under the heading of who wrote it (#847, #808 again).

The dispatcher writes "the Kernel config cannot be read" into the guard's ALERT.md. Usually it moves the passed-on mark
past its own entry, so catch_up does not say it again. When the mark did not move (the dispatcher stopped right after
writing), catch_up passes the entry on: it must not go under the heading that names the guard and the trial period.

No instance, no network, no login.
"""
import unittest
from unittest import mock

from kernel import kernel_flow, kernel_gate
from tests.added import test_alert_guard_races

GUARD_TEXT = "GUARD-ROLLED-BACK-THE-KERNEL"


class Case(test_alert_guard_races.Case):
    def own_entry_left_unmarked(self) -> str:
        """The config breaks and the dispatcher writes its alert, but the passed-on mark does not move; returns the reason."""
        with mock.patch.object(kernel_flow, "_alerts_seen"):
            return self.break_it(parallel_attempts=0)

    def forwarded(self) -> list:
        """One forwarding step; returns only what that step told the decision maker."""
        before = len(self.dm.said)
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(self.events("kernel_line_catch_up_failed"), [])
        return self.dm.said[before:]

    def assert_not_named_as_the_guards(self, message: str) -> None:
        first = message.split("\n")[0]
        self.assertEqual(first, kernel_flow.OWN_SAYS.strip())
        self.assertFalse(message.startswith(kernel_flow.GUARD_SAYS))
        self.assertNotIn("guard", first.lower())
        self.assertNotIn("trial", first.lower())


class TheDispatchersOwn(Case):
    def test_a_config_alert_is_not_passed_on_under_the_guards_heading(self):
        why = self.own_entry_left_unmarked()
        told = self.forwarded()
        self.assertEqual(len(told), 1, told)
        self.assertIn(self.k.config.UNREAD, told[0])
        self.assertIn(why, told[0])
        self.assert_not_named_as_the_guards(told[0])
        self.assertEqual(self.forwarded(), [])


class TheGuards(Case):
    def test_what_the_guard_wrote_still_says_it_is_the_guards(self):
        self.guard_writes()
        told = self.forwarded()
        self.assertEqual(len(told), 1, told)
        self.assertTrue(told[0].startswith(kernel_flow.GUARD_SAYS), told[0])
        self.assertIn(GUARD_TEXT, told[0])
        self.assertEqual(self.forwarded(), [])


class BothInOneBatch(Case):
    def both(self, guard_first: bool) -> None:
        if guard_first:  # the dispatcher's entry is written by hand, the way alert() writes it
            self.guard_writes()
            why = "made-up-reason"
            self.guard_writes(f"## 2026-12-13T10:00:01+08:00\n\n{self.k.config.UNREAD}: Reason: {why}\n\n")
        else:
            why = self.own_entry_left_unmarked()
            self.guard_writes()
        told = self.forwarded()
        self.assertEqual(len(told), 2, told)
        of_guard = [s for s in told if GUARD_TEXT in s]
        of_own = [s for s in told if self.k.config.UNREAD in s]
        self.assertEqual((len(of_guard), len(of_own)), (1, 1), told)
        self.assertEqual(told.index(of_guard[0]) == 0, guard_first)
        self.assertTrue(of_guard[0].startswith(kernel_flow.GUARD_SAYS), of_guard[0])
        self.assertNotIn(self.k.config.UNREAD, of_guard[0])
        self.assert_not_named_as_the_guards(of_own[0])
        self.assertNotIn(GUARD_TEXT, of_own[0])
        self.assertIn(why, of_own[0])
        self.assertEqual(self.forwarded(), [])

    def test_the_guards_entry_first_and_each_goes_once_under_its_own_heading(self):
        self.both(guard_first=True)

    def test_the_dispatchers_entry_first_and_each_goes_once_under_its_own_heading(self):
        self.both(guard_first=False)


class TheMarkIsAsBefore(Case):
    def test_the_mark_ends_at_the_end_of_the_file_whoever_wrote(self):
        self.guard_writes()
        self.own_entry_left_unmarked()
        self.guard_writes("## 2026-12-13T11:00:00+08:00\n\nanother-from-the-guard\n\n")
        events = len(self.events("guard_alert_reported"))
        self.assertEqual(len(self.forwarded()), 3)
        size = len((self.guard / "ALERT.md").read_text(encoding="utf-8"))
        mark = kernel_gate.state_dir(self.k) / "alerts-seen"
        self.assertEqual(int(mark.read_text()), size)
        self.assertEqual(len(self.events("guard_alert_reported")), events + 1)


if __name__ == "__main__":
    unittest.main()
