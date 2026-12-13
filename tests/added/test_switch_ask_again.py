"""问新 Kernel 读不读得通配置的那一下没问出结果（超时、起不了进程、被信号结束），不记成“读不通”（#800）。

下一圈再问，问成了就换上；连着几次都问不出结果，才让旧代码照旧自己读，之后隔一阵再问一次。
只有新 Kernel 的进程明确以非零退出，才记成读不通、同一份配置不再问。

沿用 test_switch_before_config 的场景：新 Kernel 是这份代码的一份拷贝，多认一个角色 scout。
不起实例、不联网、不要登录；问不出结果是把 subprocess.run 换掉造出来的。
"""
import subprocess
import unittest
from unittest import mock

from kernel import kernels, parallel
from tests.added.test_switch_before_config import NEW, Case, Switched


class Hiccups:
    """parallel 里的 subprocess.run：前几次按给定的样子失败，之后照常跑。"""

    def __init__(self, *failures) -> None:
        self.failures = list(failures)
        self.real = subprocess.run
        self.calls = 0

    def __call__(self, argv, **kw):
        self.calls += 1
        if not self.failures:
            return self.real(argv, **kw)
        failure = self.failures.pop(0)
        if isinstance(failure, BaseException):
            raise failure
        return subprocess.CompletedProcess(argv, failure)


TIMED_OUT = subprocess.TimeoutExpired("python3", 60)
NO_PROCESS = OSError("cannot fork")
KILLED = -9


class AskAgain(Case):
    def hiccup(self, *failures) -> Hiccups:
        run = Hiccups(*failures)
        mock.patch.object(parallel.subprocess, "run", run).start()
        return run

    def new_only(self) -> None:
        self.switch()
        self.write(models={"scout": "model-s"})

    def one_hiccup_then_switched(self, failure) -> None:
        self.new_only()
        run = self.hiccup(failure)
        self.assertTrue(self.pool.switch_kernel())  # 没问出结果：这一圈不换，也不拿旧代码去读
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.events("kernel_switch_waiting"), [])
        self.assertEqual(self.dm.said, [])
        with self.assertRaises(Switched) as caught:  # 第 2 圈再问，问成了就换上
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        self.assertEqual(run.calls, 2)
        self.assertEqual(len(self.events("kernel_switch_unsure")), 1)
        self.assertEqual(self.events("config_reload_failed"), [])

    def test_a_timeout_is_asked_again_next_round(self):
        self.one_hiccup_then_switched(TIMED_OUT)

    def test_no_process_is_asked_again_next_round(self):
        self.one_hiccup_then_switched(NO_PROCESS)

    def test_ended_by_a_signal_is_asked_again_next_round(self):
        self.one_hiccup_then_switched(KILLED)

    def test_no_answer_many_times_rereads_as_before_and_asks_again_later(self):
        self.new_only()
        tries = parallel.NEW_KERNEL_TRIES
        run = self.hiccup(*[TIMED_OUT] * (tries + 1))
        self.rounds(tries - 1)  # 头几次：不换，也不拿旧代码去读
        self.assertEqual(self.events("config_reload_failed"), [])
        self.rounds(4)  # 还是问不出：旧代码照旧自己读（读不通，说一次），这一阵里不再问
        self.assertEqual(run.calls, tries)
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.events("kernel_switch_waiting")), 1)
        self.assertEqual(len(self.events("kernel_switch_unsure")), 1)
        kernels.reexec.assert_not_called()
        mock.patch.object(parallel, "NEW_KERNEL_AGAIN", 0).start()
        self.pool.unsure = (*self.pool.unsure[:3], 0.0)  # 过了一阵
        self.rounds(1)  # 再问一次，还是超时
        self.assertEqual(run.calls, tries + 1)
        with self.assertRaises(Switched):  # 再下一次问成了：不用人动配置文件就换上
            self.pool.switch_kernel()
        self.assertEqual(len(self.events("config_reload_failed")), 1)

    def test_a_non_zero_exit_is_kept_and_not_asked_again(self):
        self.switch()
        self.write(models={"nobody": "model-x"})
        run = self.hiccup()
        self.rounds(4)
        self.assertEqual(run.calls, 1)
        self.assertEqual(self.pool.asked_new[2], False)
        self.assertEqual(self.events("kernel_switch_unsure"), [])
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.events("kernel_switch_waiting")), 1)
        kernels.reexec.assert_not_called()

    def test_a_changed_config_starts_the_count_again(self):
        self.new_only()
        tries = parallel.NEW_KERNEL_TRIES
        run = self.hiccup(*[NO_PROCESS] * tries)
        self.rounds(tries + 2)
        self.assertEqual(run.calls, tries)
        self.write(models={"scout": "model-longer"})  # 配置又动了：马上重问
        with self.assertRaises(Switched):
            self.pool.switch_kernel()
        self.assertEqual(run.calls, tries + 1)


if __name__ == "__main__":
    unittest.main()
