"""Asking the new Kernel whether it reads the config does not hold the dispatch loop, and no check process is left
behind when the loop ends (#878).

The scene of test_switch_before_config, but the check process is not waited for here: it is the real check, held back
until the test opens a gate (a file), so a round can look at it while it is still running.
No instance, no network, no login, and no sleep for the real waiting time.
"""
import os
import time
import unittest
from unittest import mock

from kernel import kernels, parallel
from tests.added.test_switch_before_config import NEW, Case, Switched

REAL_ASK = parallel._new_kernel_reads


class NotHeld(Case):
    def setUp(self) -> None:
        super().setUp()
        self.asked = mock.patch.object(parallel, "_new_kernel_reads", wraps=REAL_ASK).start()
        self.addCleanup(self.pool.end_ask)
        self.gate = self.tmp / "gate"
        held = f"import os, time\nwhile not os.path.exists({str(self.gate)!r}):\n    time.sleep(0.01)\n"
        mock.patch.object(kernels, "WOULD_START", held + kernels.WOULD_START).start()
        self.before = self.file.stat()
        self.switch()

    def ask(self, **changed):
        """One round that starts the ask and goes on. Returns the check process, still running."""
        self.write(**(changed or {"models": {"scout": "model-s"}}))
        started = time.monotonic()
        self.assertTrue(self.pool.switch_kernel())
        self.assertLess(time.monotonic() - started, 1.0)
        proc = self.pool.asking[1]
        self.assertIsNone(proc.poll())
        self.assertEqual(self.pool.asked_new, ())  # the answer is still open
        return proc

    def answer(self, proc) -> None:
        self.gate.write_text("")
        proc.wait(120)

    def assert_gone(self, proc) -> None:
        """The process itself: it has ended, and it was reaped (nothing is left to wait for)."""
        self.assertIsNotNone(proc.returncode)
        with self.assertRaises(ChildProcessError):
            os.waitpid(proc.pid, os.WNOHANG)

    def test_1_a_check_that_does_not_answer_does_not_hold_the_round(self):
        self.assertEqual(kernels.WOULD_START_SECONDS, 60)
        self.ask()
        self.assertEqual(self.events("config_reload_failed"), [])  # and this code did not read the config meanwhile
        kernels.reexec.assert_not_called()

    def test_2_an_answer_between_two_rounds_is_seen_by_the_next_round(self):
        proc = self.ask()
        self.answer(proc)
        with self.assertRaises(Switched) as caught:
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.pool.asking, ())

    def test_3_a_non_zero_exit_is_recorded_as_cannot_read(self):
        proc = self.ask(models={"nobody": "model-x"})
        self.answer(proc)
        self.assertGreater(proc.returncode, 0)
        self.rounds()
        self.assertEqual(self.pool.asked_new[2], False)
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.events("kernel_switch_waiting")), 1)
        self.assertEqual(self.events("kernel_switch_unsure"), [])
        self.assertEqual(self.asked.call_count, 1)
        kernels.reexec.assert_not_called()

    def test_4_no_answer_in_time_ends_the_process_and_asks_again(self):
        mock.patch.object(kernels, "WOULD_START_SECONDS", 0.2).start()
        proc = self.ask()
        time.sleep(0.3)
        self.assertTrue(self.pool.switch_kernel())  # the round that finds it out of time ends it
        self.assert_gone(proc)
        self.assertEqual(self.pool.unsure[2], 1)  # not known, as #800 made it: not kept as "cannot read"
        self.assertEqual(self.pool.asked_new, ())
        self.assertEqual(len(self.events("kernel_switch_unsure")), 1)
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertTrue(self.pool.switch_kernel())  # the same Kernel and config are asked again
        self.assertEqual(self.asked.call_count, 2)
        again = self.pool.asking[1]
        self.assertNotEqual(again.pid, proc.pid)
        self.answer(again)
        with self.assertRaises(Switched):
            self.pool.switch_kernel()

    def test_5_rounds_while_it_is_running_start_no_second_process(self):
        proc = self.ask()
        self.rounds(5)
        self.assertEqual(self.asked.call_count, 1)
        self.assertIs(self.pool.asking[1], proc)
        self.assertIsNone(proc.poll())

    def run_loop(self, *ticks) -> None:
        mock.patch.object(parallel, "_report", return_value=(0, "")).start()
        with mock.patch.object(self.pool, "tick", side_effect=ticks):
            self.pool.run()

    def test_6_the_loop_ends_normally_and_the_process_is_gone(self):
        proc = self.ask()
        self.run_loop(True, False)
        self.assert_gone(proc)

    def test_6_the_loop_ends_with_an_error_and_the_process_is_gone(self):
        proc = self.ask()
        with self.assertRaises(RuntimeError):
            self.run_loop(True, RuntimeError("broken"))
        self.assert_gone(proc)

    def test_6_a_stop_ends_the_process(self):
        proc = self.ask()
        self.pool.keeping = mock.Mock(**{"wind_down.return_value": False})
        mock.patch.object(self.k, "stop_requested", return_value=True).start()
        self.assertFalse(self.pool.tick())  # stopping, and nothing is left to wait for: the loop is done
        self.assert_gone(proc)

    def test_6_moving_over_ends_the_process_first(self):
        proc = self.ask()
        self.file.write_text(self.file.read_text().replace(', "models": {"scout": "model-s"}', ""))
        os.utime(self.file, ns=(self.before.st_atime_ns, self.before.st_mtime_ns))  # the config is as it was read
        with self.assertRaises(Switched):
            self.pool.switch_kernel()
        self.assert_gone(proc)

    def test_6_a_changed_config_ends_the_process_asked_about_the_old_one(self):
        proc = self.ask()
        again = self.ask(models={"scout": "model-longer"})
        self.assert_gone(proc)
        self.assertEqual(self.asked.call_count, 2)
        self.assertIsNone(again.poll())


if __name__ == "__main__":
    unittest.main()
