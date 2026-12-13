"""看护程序和派活进程同时写告警时，看护那条照样完整转给决定方一次（#810）。

派活进程的 alert() 先读 ALERT.md、再追加自己那条、再记“已转”。看护程序是另一个进程、追加时不加锁，
它可能正好写在这几步之间。这里把那几步之间的空当换成替看护程序追加一条，看转给决定方的是什么。

不起实例、不联网、不要登录。
"""
import unittest
from unittest import mock

from kernel import kernel_flow
from tests.added import test_config_unread_seen

GUARD = "## 2026-12-13T10:00:00+08:00\n\nGUARD-ROLLED-BACK-THE-KERNEL\n\n"


class Case(test_config_unread_seen.Case):
    def setUp(self) -> None:
        super().setUp()
        self.guard = self.home / "kernel" / "guard"
        self.guard.mkdir()

    def guard_writes(self, text: str = GUARD) -> None:
        with open(self.guard / "ALERT.md", "a", encoding="utf-8") as f:
            f.write(text)

    def told_of_guard(self) -> list:
        return [s for s in self.dm.said if "GUARD-ROLLED-BACK-THE-KERNEL" in s]

    def settle(self) -> None:
        kernel_flow.catch_up(self.k, self.dm)
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(self.events("kernel_line_catch_up_failed"), [])
        self.assertEqual(self.events("alert_not_written"), [])


class GuardWritesBetweenReadAndAppend(Case):
    def race(self):
        """读完 ALERT.md 之后、派活进程追加之前，看护程序写了一条。"""
        real = kernel_flow._guard_alerts

        def read_then_guard_writes(k, dm):
            told = real(k, dm)
            self.guard_writes()
            return told
        return mock.patch.object(kernel_flow, "_guard_alerts", read_then_guard_writes)

    def test_the_guards_alert_reaches_the_decision_maker_whole_and_once(self):
        with self.race():
            why = self.break_it(parallel_attempts=0)
        self.settle()
        self.assertEqual(len(self.told_of_guard()), 1, self.dm.said)
        self.assertTrue(self.told_of_guard()[0].startswith(kernel_flow.GUARD_SAYS))
        self.assertNotIn(why, self.told_of_guard()[0])
        self.assertEqual(len([s for s in self.dm.said if why in s]), 1, self.dm.said)
        self.assertEqual(len(self.dm.said), 2)
        self.assertEqual(len(self.alerts()), 2)

    def test_with_alerts_already_in_the_file_it_is_the_same(self):
        self.guard_writes("## 2026-12-12T09:00:00+08:00\n\nan-older-one\n\n")
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 1)
        with self.race():
            why = self.break_it(parallel_attempts=0)
        self.settle()
        self.assertEqual(len(self.told_of_guard()), 1, self.dm.said)
        self.assertNotIn("an-older-one", self.told_of_guard()[0])
        self.assertEqual(len([s for s in self.dm.said if why in s]), 1, self.dm.said)
        self.assertEqual(len(self.dm.said), 3)


class GuardWritesRightAfterTheAppend(Case):
    def test_what_the_guard_wrote_after_ours_is_left_for_catch_up_and_told_once(self):
        real = kernel_flow._alerts_seen

        def guard_writes_then_mark(k, length):
            self.guard_writes()
            real(k, length)
        why = self.break_it(parallel_attempts=0)
        self.assertEqual(len(self.dm.said), 1)
        with mock.patch.object(kernel_flow, "_alerts_seen", guard_writes_then_mark):
            second = self.break_it(models={"nobody": "model-x"})
        self.assertNotEqual(why, second)
        self.settle()
        self.assertEqual(len(self.told_of_guard()), 1, self.dm.said)
        self.assertNotIn(second, self.told_of_guard()[0])
        self.assertEqual(len([s for s in self.dm.said if second in s]), 1, self.dm.said)
        self.assertEqual(len(self.dm.said), 3)


class NoRace(Case):
    def test_alone_the_dispatchers_own_alert_is_told_once_and_not_again_by_catch_up(self):
        why = self.break_it(parallel_attempts=0)
        self.settle()
        self.assertEqual(len(self.dm.said), 1)
        self.assertIn(why, self.dm.said[0])
        self.assertEqual(self.events("guard_alert_reported"), [])


if __name__ == "__main__":
    unittest.main()
