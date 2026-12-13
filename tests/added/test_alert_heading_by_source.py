"""An alert passed on from ALERT.md goes under the heading of the process that wrote it (#847, #808 again).

The dispatcher tells its own alert (the Kernel config cannot be read) to the decision maker directly and marks it as
passed on. When that mark cannot be written, the entry stays in ALERT.md as not passed on, and the next catch_up
passes it on. It used to go out under the guard's heading, which also names the Kernel trial period.

Here the mark is made to fail while the dispatcher writes, and catch_up is then run with a decision maker of its own,
so what it passes on is seen apart from what the dispatcher said directly. No instance, no network, no login.
"""
import unittest
from unittest import mock

from guard import __main__ as guard_shell
from kernel import kernel_flow
from tests.added import test_config_unread_seen, test_switch_before_config

GUARD_TEXT = "GUARD-ROLLED-BACK-THE-KERNEL"


class Case(test_config_unread_seen.Case):
    def setUp(self) -> None:
        super().setUp()
        (self.home / "kernel" / "guard").mkdir()  # the guard is installed: its folder is there
        self.later = test_switch_before_config.Dm()

    def config_alert_left_unmarked(self) -> str:
        """The dispatcher writes its alert, but the mark fails; returns the reason the alert gives."""
        with mock.patch.object(kernel_flow, "_alerts_seen", side_effect=OSError("disk full")):
            why = self.break_it(parallel_attempts=0)
        self.assertEqual(len(self.alerts()), 1)
        self.assertEqual(len(self.dm.said), 1)
        return why

    def guard_writes(self) -> None:
        guard_shell.apply_alert(guard_shell.Paths(self.home), GUARD_TEXT)

    def passed_on(self) -> list:
        kernel_flow.catch_up(self.k, self.later)
        said = list(self.later.said)
        kernel_flow.catch_up(self.k, self.later)
        self.assertEqual(self.later.said, said)  # a second round says nothing again
        self.assertEqual(self.events("kernel_line_catch_up_failed"), [])
        return said


class HeadingBySource(Case):
    def test_the_config_alert_is_not_passed_on_as_the_guards(self):
        why = self.config_alert_left_unmarked()
        said = self.passed_on()
        self.assertEqual(len(said), 1, said)
        first = said[0].split("\n")[0]
        self.assertNotEqual(first, kernel_flow.GUARD_SAYS.strip())
        self.assertNotIn("guard", first.lower())
        self.assertNotIn("trial", first.lower())
        self.assertEqual(first, kernel_flow.DISPATCHER_SAYS.strip())
        self.assertIn(why, said[0])

    def test_the_guards_alert_still_says_it_is_the_guards(self):
        self.guard_writes()
        said = self.passed_on()
        self.assertEqual(len(said), 1, said)
        self.assertTrue(said[0].startswith(kernel_flow.GUARD_SAYS), said[0])
        self.assertIn("guard", kernel_flow.GUARD_SAYS.lower())
        self.assertIn(GUARD_TEXT, said[0])

    def test_one_round_with_both_puts_each_under_its_own_heading(self):
        why = self.config_alert_left_unmarked()
        self.guard_writes()
        self.assertEqual(len(self.alerts()), 2)
        said = self.passed_on()
        self.assertEqual(len(said), 2, said)
        config, guard = said
        self.assertTrue(config.startswith(kernel_flow.DISPATCHER_SAYS), config)
        self.assertIn(why, config)
        self.assertNotIn(GUARD_TEXT, config)
        self.assertTrue(guard.startswith(kernel_flow.GUARD_SAYS), guard)
        self.assertIn(GUARD_TEXT, guard)
        self.assertNotIn(why, guard)
        self.assertNotIn(kernel_flow.GUARD_SAYS.strip(), config)
        self.assertEqual(len(self.events("guard_alert_reported")), 1)  # one round, as before


if __name__ == "__main__":
    unittest.main()
