"""ALERT.md 里的告警转给决定方时，抬头不把来源说成“看护程序”、也不提“Kernel 试用期”（#808）。

ALERT.md 两方都写：看护程序，和派活进程（配置读不进来时的 alert()）。catch_up 转的那一段可能是哪一方的，
所以抬头不能写死成“看护程序的告警（Kernel 试用期）”——决定方读到会先去查看护程序和刚换上的 Kernel，而不是去改配置。

派活进程那一条落到 catch_up 手里的情形：alert() 记完之后没能把“已转”挪过去（这里把记“已转”那一步换成出错）。
不起实例、不联网、不要登录。
"""
import unittest
from unittest import mock

from kernel import kernel_flow
from tests.added import test_config_unread_seen

SAYS = test_config_unread_seen.SAYS


class Case(test_config_unread_seen.Case):
    def setUp(self) -> None:
        super().setUp()
        self.guard = self.home / "kernel" / "guard"
        self.guard.mkdir()

    def assert_names_no_source(self, said: str) -> None:
        head = said.split("\n")[0]
        self.assertNotIn("看护程序的告警", head)
        self.assertNotIn("试用期", head)
        self.assertIn("告警", head)
        self.assertIn("派活进程", head)


class DispatchersOwnAlertForwardedByCatchUp(Case):
    def test_the_header_does_not_say_it_is_the_guards_or_the_trial_period(self):
        def cannot_mark(k, length):
            raise OSError("no-room-to-mark")
        with mock.patch.object(kernel_flow, "_alerts_seen", cannot_mark):
            why = self.break_it(parallel_attempts=0)
        self.assertEqual(len(self.dm.said), 1)
        self.assertEqual(len(self.events("alert_not_written")), 1)
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 2, self.dm.said)
        forwarded = self.dm.said[1]
        self.assertTrue(forwarded.startswith(kernel_flow.ALERT_SAYS), forwarded)
        self.assert_names_no_source(forwarded)
        self.assertIn(SAYS, forwarded)
        self.assertIn(why, forwarded)
        self.assertEqual(self.events("kernel_line_catch_up_failed"), [])


class GuardsAlertForwardedByCatchUp(Case):
    def test_the_guards_own_alert_is_still_forwarded_whole_under_the_same_header(self):
        with open(self.guard / "ALERT.md", "a", encoding="utf-8") as f:
            f.write("## 2026-12-13T10:00:00+08:00\n\nGUARD-ROLLED-BACK-THE-KERNEL\n\n")
        kernel_flow.catch_up(self.k, self.dm)
        self.assertEqual(len(self.dm.said), 1, self.dm.said)
        self.assertTrue(self.dm.said[0].startswith(kernel_flow.ALERT_SAYS))
        self.assert_names_no_source(self.dm.said[0])
        self.assertIn("GUARD-ROLLED-BACK-THE-KERNEL", self.dm.said[0])
        self.assertEqual(len(self.events("guard_alert_reported")), 1)


class TheHeaderItself(unittest.TestCase):
    def test_it_ends_with_a_blank_line_and_names_both_writers(self):
        self.assertTrue(kernel_flow.ALERT_SAYS.endswith("：\n\n"))
        self.assertIn("看护程序或派活进程", kernel_flow.ALERT_SAYS)


if __name__ == "__main__":
    unittest.main()
