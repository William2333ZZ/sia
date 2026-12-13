"""When asking the new Kernel whether it can read the config gets no result (timeout, cannot start a process, ended by a
signal), it is not noted as "cannot read" (#800).

The next round asks again and swaps in once it gets an answer; only after several asks in a row get no result does the
old code read it itself as before, and it asks again after a while.
Only when the new Kernel's process clearly exits non-zero is it noted as cannot read, and the same config is not asked about again.

The same scene as test_switch_before_config: the new Kernel is a copy of this code that knows one more role, scout.
No instance, no network, no login; getting no result is made by replacing subprocess.run.
"""
import subprocess
import unittest
from unittest import mock

from kernel import kernels, parallel
from tests.added.test_switch_before_config import NEW, Case, Switched


class Ended:
    """A check process that ended with the given exit code. None: it does not end by itself (#878)."""
    stdout = None

    def __init__(self, code) -> None:
        self.returncode = code

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


class Hiccups:
    """subprocess.Popen in parallel: the first few times it fails in the given way, then it runs as usual."""

    def __init__(self, *failures) -> None:
        self.failures = list(failures)
        self.real = subprocess.Popen
        self.calls = 0

    def __call__(self, argv, **kw):
        self.calls += 1
        if not self.failures:
            return self.real(argv, **kw)
        failure = self.failures.pop(0)
        if isinstance(failure, subprocess.TimeoutExpired):
            return Ended(None)
        if isinstance(failure, BaseException):
            raise failure
        return Ended(failure)


TIMED_OUT = subprocess.TimeoutExpired("python3", 60)
NO_PROCESS = OSError("cannot fork")
KILLED = -9


class AskAgain(Case):
    def hiccup(self, *failures) -> Hiccups:
        run = Hiccups(*failures)
        mock.patch.object(parallel.subprocess, "Popen", run).start()
        mock.patch.object(kernels, "WOULD_START_SECONDS", 0).start()  # one that does not end is out of time at once
        return run

    def new_only(self) -> None:
        self.switch()
        self.write(models={"scout": "model-s"})

    def one_hiccup_then_switched(self, failure) -> None:
        self.new_only()
        run = self.hiccup(failure)
        self.assertTrue(self.pool.switch_kernel())  # no result: no switch this round, and the old code does not read it
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.events("kernel_switch_waiting"), [])
        self.assertEqual(self.dm.said, [])
        with self.assertRaises(Switched) as caught:  # round 2 asks again, and swaps in once it gets an answer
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
        self.rounds(tries - 1)  # the first few times: no switch, and the old code does not read it
        self.assertEqual(self.events("config_reload_failed"), [])
        self.rounds(4)  # still no result: the old code reads it itself as before (cannot read it, says so once), and does not ask again for a while
        self.assertEqual(run.calls, tries)
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.events("kernel_switch_waiting")), 1)
        self.assertEqual(len(self.events("kernel_switch_unsure")), 1)
        kernels.reexec.assert_not_called()
        mock.patch.object(parallel, "NEW_KERNEL_AGAIN", 0).start()
        self.pool.unsure = (*self.pool.unsure[:3], 0.0)  # a while has passed
        self.rounds(1)  # asks once more, times out again
        self.assertEqual(run.calls, tries + 1)
        with self.assertRaises(Switched):  # the next ask gets an answer: swapped in with no one touching the config file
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
        self.write(models={"scout": "model-longer"})  # the config changed again: ask again at once
        with self.assertRaises(Switched):
            self.pool.switch_kernel()
        self.assertEqual(run.calls, tries + 1)


if __name__ == "__main__":
    unittest.main()
