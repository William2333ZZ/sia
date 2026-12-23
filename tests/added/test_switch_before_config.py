"""The dispatch process switches the Kernel first, then reads the config (#792, item 1 of #710).

After the running Kernel was switched, the Kernel config gets an item only the new Kernel knows: the next round, the dispatch process has the new Kernel's code
(in its own process) check this config; if it reads, it switches over first and does not read it with the old code.
When the Kernel was not switched, or the new Kernel cannot read it either,
it is as before.

The "new Kernel" here is a copy of this code that knows one more role, scout (the old code does not); the switch itself (os.execv) is replaced by a note.
No instance, no network, no login.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import agents, kernels, limits, parallel, survivors
from kernel.supervisor import Kernel

REPO = Path(__file__).resolve().parents[2]
NEW = "new-1"
# The process after the switch reads the config: with the new Kernel's code, reading the real one
READ = ("import sys; sys.path.insert(0, sys.argv[1]); from kernel import agents; "
        "from kernel.supervisor import Kernel; k = Kernel(sys.argv[2]); k.config.startable(k); "
        "print(agents.model_for('scout'))")


class Switched(Exception):
    """kernels.reexec was called: from here on the real one is the new Kernel's process and does not come back."""


class Dm:
    def __init__(self) -> None:
        self.said = []

    def report(self, text: str) -> None:
        self.said.append(text)


class Case(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(os.path.realpath(tempfile.mkdtemp(prefix="sia-switch-first-")))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.file = self.home / "kernel" / "config.json"
        self.file.parent.mkdir(parents=True)
        self.good = {
            "limits": {"per_attempt_usd": 5.0, "per_attempt_minutes": 10, "total_usd": 50.0},
            "sia_code_dir": str(REPO / "tests" / "fixtures" / "small_workflow"),
            "agent": {"adapter": "fake", "behaviors": {}},
            "github": {"kind": "fake"},
            "decision_maker": {"kind": "fake"},
        }
        self.file.write_text(json.dumps(self.good))
        # Where the home is kept is not this test's business (survivors.blind looks at it)
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(survivors, "blind", return_value="").start()
        self.addCleanup(agents.use_models, {})
        self.k = Kernel(self.home)
        cfg, _ = self.k.config.startable(self.k)
        self.dm = Dm()
        self.pool = parallel.Pool(
            self.k, object(), self.dm, [], True, cfg, conf=parallel.InUse(self.k, cfg), queues=None, keeping=None,
            resumer=None, adopted={}, touched=[])
        self.addCleanup(parallel.InUse.over, self.k)
        mock.patch.object(kernels, "reexec", side_effect=self.gone).start()
        self.asked = mock.patch.object(parallel, "_new_kernel_reads", side_effect=self.ask_and_wait).start()

    def ask_and_wait(self, k, target, real=parallel._new_kernel_reads):
        """The check process has ended before the round looks at it, so the round that asks sees the answer (#878)."""
        proc = real(k, target)
        if proc is not None:
            proc.wait(120)
        return proc

    def gone(self, k, target: Path, why: str) -> None:
        raise Switched(target.name, why)

    def write(self, **changed) -> dict:
        new = {**self.good, **changed}
        self.file.write_text(json.dumps(new))
        return new

    def switch(self) -> Path:
        """Swap in a new Kernel: one more copy in the store, and current points at it (what switch-kernel does is these two things)."""
        target = kernels.store(self.k) / NEW
        skip = shutil.ignore_patterns("__pycache__", "*.pyc")
        shutil.copytree(REPO / "kernel", target / "kernel", ignore=skip)
        shutil.copytree(REPO / "bin", target / "bin", ignore=skip)
        with open(target / "kernel" / "agents.py", "a") as f:
            f.write("\nMODELS['scout'] = 'sonnet'\n")
        with open(target / "kernel" / "survivors.py", "a") as f:
            f.write("\n\ndef blind(home):\n    return ''\n")
        kernels.save_state(self.k, {"current": NEW, "previous": None, "pending": None})
        self.assertEqual(kernels.should_reexec(self.k), target)
        return target

    def events(self, kind: str) -> list:
        f = self.home / "kernel" / "records" / "events.jsonl"
        if not f.exists():
            return []
        return [e for e in map(json.loads, f.read_text().splitlines()) if e["event"] == kind]

    def rounds(self, n: int = 3) -> None:
        for _ in range(n):
            self.assertTrue(self.pool.switch_kernel())


class SwitchThenRead(Case):
    def new_only(self) -> dict:
        new = self.write(models={"scout": "model-s"})
        with self.assertRaises(limits.ConfigError):  # the running (old) code does not know this item
            agents.checked_models(new["models"])
        return new

    def read_by_new(self, target: Path) -> str:
        r = subprocess.run([sys.executable, "-I", "-c", READ, str(target), str(self.home)],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.strip()

    def test_a_key_only_the_new_kernel_knows_is_read_after_switching(self):
        target = self.switch()
        self.new_only()
        with self.assertRaises(Switched) as caught:
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        # The old code did not read the config it cannot read: no config_reload_failed, and no "the Kernel switch waits for the config to be fixed"
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.events("kernel_switch_waiting"), [])
        self.assertEqual(self.dm.said, [])
        self.assertEqual(self.read_by_new(target), "model-s")

    def test_written_before_the_switch_it_still_gets_there(self):
        self.new_only()
        self.rounds()  # the Kernel is not switched yet: the old code cannot read it, and says so once as before
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.asked.assert_not_called()
        target = self.switch()
        with self.assertRaises(Switched):
            self.pool.switch_kernel()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(self.events("kernel_switch_waiting"), [])
        self.assertEqual(self.read_by_new(target), "model-s")

    def test_a_worker_not_yet_taken_over_is_waited_for_without_rereading(self):
        self.switch()
        self.new_only()

        class Starting:
            pid = -1

            def poll(self):
                return None
        self.pool.workers["a-0001"] = Starting()
        self.k.runs.get = lambda attempt_id: {}
        self.rounds()
        self.assertEqual(self.events("config_reload_failed"), [])
        self.assertEqual(self.asked.call_count, 1)
        self.k.runs.get = lambda attempt_id: {"supervisor_pid": -1}
        with self.assertRaises(Switched):
            self.pool.switch_kernel()


class NothingElseChanges(Case):
    def test_no_switch_and_the_config_is_reread_as_before(self):
        self.rounds()
        self.assertEqual(self.events("config_reloaded"), [])
        limits_ = {**self.good["limits"], "per_attempt_usd": 4.0}
        self.write(limits=limits_)
        self.rounds()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.assertEqual(self.pool.cfg.limits.per_attempt_usd, 4.0)
        self.write(limits=limits_, parallel_attempts=0)
        self.rounds()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.dm.said), 1)
        self.assertEqual(self.pool.cfg.limits.per_attempt_usd, 4.0)
        self.asked.assert_not_called()
        kernels.reexec.assert_not_called()

    def test_switched_with_the_config_unchanged_asks_nothing(self):
        self.switch()
        with self.assertRaises(Switched) as caught:
            self.pool.switch_kernel()
        self.assertEqual(caught.exception.args, (NEW, "rolling"))
        self.asked.assert_not_called()

    def test_once_on_the_current_kernel_no_round_switches_again(self):
        target = self.switch()
        mock.patch.object(kernels, "RUNNING_ROOT", Path(os.path.realpath(target))).start()
        self.rounds()
        self.write(limits={**self.good["limits"], "per_attempt_usd": 4.0})
        self.rounds()
        self.assertEqual(len(self.events("config_reloaded")), 1)
        self.asked.assert_not_called()
        kernels.reexec.assert_not_called()

    def test_a_config_the_new_kernel_cannot_read_either_waits_as_before(self):
        self.switch()
        self.write(models={"nobody": "model-x"})
        self.rounds()
        self.assertEqual(len(self.events("config_reload_failed")), 1)
        self.assertEqual(len(self.events("kernel_switch_waiting")), 1)
        self.assertEqual(self.asked.call_count, 1)
        kernels.reexec.assert_not_called()
        self.file.write_text(json.dumps(self.good))  # fixed: swapped in by itself as before
        with self.assertRaises(Switched):
            self.pool.switch_kernel()


if __name__ == "__main__":
    unittest.main()
