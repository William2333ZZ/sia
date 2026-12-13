"""内核配置读不进来时让人看得见，同一个原因不反复记（#802，#710 的第 2、3 件）。

派活进程重读一份核对不过的内核配置之后：`sia status` 开头写明读不进来和原因；告警记进看护程序的 ALERT.md
（同一条通道），并说给决定方一次；同一个原因在恢复之前只记一条 config_reload_failed、只告警一次。

派活进程是这里直接造的一个 Pool，一圈一圈地叫它重读；`sia status` 由另一个 Kernel 句柄来答（命令行是另一个进程）。
不起实例、不联网、不要登录。
"""
import json
import os
import unittest

from kernel import kernel_flow, kernels, parallel
from kernel.supervisor import Kernel
from tests.added import test_switch_before_config

SAYS = "内核配置读不进来，派活停在旧配置上"


class Case(test_switch_before_config.Case):
    def break_it(self, **changed) -> str:
        """把配置写成当前 Kernel 核对不过的样子，重读 3 圈（每圈文件都又动过一次）；返回核对时说的原因。"""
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
        (self.home / "kernel" / "guard").mkdir()  # 看护程序装着：它的目录在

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
