"""A yes from the new Kernel is what the check process itself said, not only exit status 0 (#881).

Python reports exit status 0 as well for a child that another wait has collected already. The scene of
test_switch_before_config; "another wait" is a plain os.waitpid on the check process before the round looks at it.
No instance, no network, no login.
"""
import os
import subprocess
import sys
import unittest
from unittest import mock

from kernel import kernels, parallel
from tests.added.test_switch_before_config import NEW, Case, Switched

REAL_ASK = parallel._new_kernel_reads


class OwnAnswer(Case):
    def setUp(self) -> None:
        super().setUp()
        self.addCleanup(self.pool.end_ask)
        self.target = self.switch()

    def asks(self, ask) -> mock.Mock:
        return mock.patch.object(parallel, "_new_kernel_reads", side_effect=ask).start()

    def collected(self, k, target):
        """The real check, collected by another wait before the round looks: the loop will see status 0."""
        proc = REAL_ASK(k, target)
        self.status = os.waitstatus_to_exitcode(os.waitpid(proc.pid, 0)[1])
        return proc

    def says(self, text: str):
        """A check process that ends 0 having written `text`."""
        def ask(k, target):
            proc = subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.stdout.write(sys.argv[1])", text],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
            proc.wait(120)
            return proc
        return self.asks(ask)

    def right(self) -> str:
        return parallel._answer(self.target, parallel._stamp(self.file))

    def assert_no_answer(self, asked: mock.Mock) -> None:
        """One try with no answer, then everything as after a timeout: same tries, same events, no switch."""
        self.assertTrue(self.pool.switch_kernel())
        self.assertEqual(self.pool.unsure[2], 1)
        self.assertEqual(self.pool.asked_new, ())
        self.assertEqual(self.pool.asking, ())
        self.assertEqual(len(self.events("kernel_switch_unsure")), 1)
        self.assertEqual(self.events("config_reload_failed"), [])
        self.rounds(parallel.NEW_KERNEL_TRIES + 2)
        self.assertEqual(asked.call_count, parallel.NEW_KERNEL_TRIES)
        self.assertEqual(len(self.events("kernel_switch_unsure")), 1)
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        kernels.reexec.assert_not_called()

    def test_a_check_collected_by_another_wait_is_not_a_yes(self):
        self.write(models={"nobody": "model-x"})  # the new Kernel cannot read this either
        asked = self.asks(self.collected)
        self.assert_no_answer(asked)
        self.assertGreater(self.status, 0)  # what it really ended with; the loop saw 0

    def test_a_collected_check_that_said_yes_itself_still_switches(self):
        self.write(models={"scout": "model-s"})
        self.asks(self.collected)
        with self.assertRaises(Switched) as caught:
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        self.assertEqual(self.status, 0)

    def test_status_0_and_nothing_said_is_no_answer(self):
        self.write(models={"scout": "model-s"})
        self.assert_no_answer(self.says(""))

    def test_the_answer_asked_for_switches(self):
        self.write(models={"scout": "model-s"})
        self.says("noise\n" + self.right() + "\n")
        with self.assertRaises(Switched):
            self.pool.switch_kernel()

    def test_an_answer_for_another_kernel_is_no_answer(self):
        self.write(models={"scout": "model-s"})
        self.assertIn(f" {NEW} ", self.right())
        self.assert_no_answer(self.says(self.right().replace(NEW, "new-2") + "\n"))

    def test_an_answer_for_another_config_stamp_is_no_answer(self):
        self.write(models={"scout": "model-s"})
        other = parallel._answer(self.target, (1, 1))
        self.assertNotEqual(other, self.right())
        self.assertIn(str(parallel._stamp(self.file)), self.right())
        self.assert_no_answer(self.says(other + "\n"))


if __name__ == "__main__":
    unittest.main()
