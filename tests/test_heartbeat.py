"""The dispatch loop's heartbeat (ADR-0023 point 6, item 1 of the hookup list).

The guard (guard/) tells from the modification time of `<home>/kernel/state/dispatcher-heartbeat` whether the
dispatcher is stuck. The rule: the dispatch loop touches it every round; a normal stop (`sia stop`, all done) removes
it, since a person stopping it is no failure; when killed or crashed the file stays, so the guard can tell. Rerun with
one command:
    python3 -m unittest tests.test_heartbeat -v
"""

from __future__ import annotations

import os
import signal
import time
import unittest

from tests.test_parallel import Case, impl_writes


class Heartbeat(Case):
    def beat(self):
        return self.home.kernel / "state" / "dispatcher-heartbeat"

    def start(self):
        self.home.setup({1: impl_writes({"sia/a.py": "A = 1\n"})})
        proc = self.home.background("serve")
        self.addCleanup(proc.kill)
        self.home.wait_for(self.beat().exists)
        return proc

    def test_it_keeps_beating_while_serving_and_is_gone_after_a_stop(self):
        proc = self.start()
        first = self.beat().stat().st_mtime_ns
        self.home.wait_for(lambda: self.beat().stat().st_mtime_ns > first)
        self.assertEqual(self.home.sia("stop").returncode, 0)
        proc.communicate(timeout=60)
        self.assertFalse(self.beat().exists())  # a person stopped it: no heartbeat left, so the guard does not take it for a failure

    def test_it_is_gone_after_serve_runs_out_of_work(self):
        self.home.setup({1: impl_writes({"sia/a.py": "A = 1\n"})})
        self.approve(1)
        self.serve()
        self.assertFalse(self.beat().exists())

    def test_it_stays_when_the_dispatcher_is_killed(self):
        proc = self.start()
        os.kill(proc.pid, signal.SIGKILL)
        proc.wait(timeout=30)
        self.assertTrue(self.beat().exists())  # not a normal stop: it stays, and once it goes stale the guard knows
        last = self.beat().stat().st_mtime_ns
        time.sleep(1)
        self.assertEqual(self.beat().stat().st_mtime_ns, last)
        os.utime(self.beat(), (1, 1))  # long ago: `sia stop` does not wait for a dispatcher that is about to take the lock again
        begin = time.monotonic()
        r = self.home.sia("stop")
        self.assertEqual((r.returncode, time.monotonic() - begin < 6), (2, True), r.stdout)


if __name__ == "__main__":
    unittest.main()
