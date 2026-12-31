"""When a call ends, no process its agent left survives, not even one in a new session or with a new parent (review
comments on Order #598)."""

import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from kernel import config, launcher, supervisor, survivors
from kernel.limits import ConfigError
from tests.test_version_store import GOOD_IMPL, VersionTestCase

# A new session, one more fork, every pipe closed: no process group, parent or pipe leads to it any more.
DETACH = """
import os, time
if os.fork(): os._exit(0)
os.setsid()
if os.fork(): os._exit(0)
for fd in range(3): os.close(fd)
os.makedirs(".sia", exist_ok=True)
open(".sia/survivor", "w").write(str(os.getpid()))
while True:
    with open("sia/greet.py", "a") as f: f.write("# still writing\\n")
    time.sleep(0.02)
"""


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


def detached_pid(file: Path) -> int:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if file.exists() and file.read_text():
            return int(file.read_text())
        time.sleep(0.05)
    raise AssertionError("The process in a new session did not start")


MAC = unittest.skipUnless(launcher.SYSTEM == "darwin", "On Linux the instance has its own process space: see test_linux_isolation.py")
# The rest of the suite clears with fewer quiet passes (tests/__init__.py); here the count is production's.
PRODUCTION = mock.patch.dict(os.environ, {survivors.QUIET_PASSES_ENV: str(survivors.QUIET_PASSES)})


@MAC
@PRODUCTION
class NothingIsLeftRunning(VersionTestCase):
    def test_a_detached_process_does_not_outlive_its_call(self):
        # The writing program starts first, and the implementer's program ends only after it writes the pid: so it
        # surely lived until the call ended.
        wait = "until [ -s .sia/survivor ]; do sleep 0.05; done"
        self.configure({**GOOD_IMPL, "run": [["python3", "-c", DETACH], ["/bin/sh", "-c", wait]]})
        r = self.home.sia("run", "加一条打招呼的命令")
        pid = detached_pid(self.home.workspace("a-0001") / "impl" / ".sia" / "survivor")
        self.assertFalse(alive(pid), "It was still writing after the call ended")
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        self.assertIn("survivors_killed", [e["event"] for e in self.home.events()])
        if r.returncode == 0:  # what was installed is exactly what the reviewer saw
            copy = self.home.workspace("a-0001") / "review" / "copy"
            self.assertEqual((self.tree(2) / "sia" / "greet.py").read_text(), (copy / "sia" / "greet.py").read_text())

    def test_only_this_instances_processes_are_found(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(os.path.realpath(t))
            procs, dirs = [], []
            for n in ("a", "b"):
                ws = root / n
                for d in ("impl", "review"):
                    (ws / d).mkdir(parents=True)
                inst = launcher.Instance("implementer", ws, root / f"{n}-state")
                launcher.prepare_state(inst)
                launcher.run_sandboxed(inst, ["/bin/sh", "-c", "true"])
                procs.append(subprocess.Popen(launcher.sandboxed_argv(
                    inst, ["/bin/sh", "-c", "touch ready; exec sleep 600"]), cwd=ws / "impl", start_new_session=True))
                dirs.append(ws)
                deadline = time.monotonic() + 20
                while not (ws / "impl" / "ready").exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
            try:
                self.assertEqual(survivors.find(dirs[0]), [procs[0].pid])
                killed, left = survivors.clear(dirs[0])
                self.assertEqual((killed, left), (1, 0))
                self.assertEqual(procs[0].wait(10), -9)
                self.assertIsNone(procs[1].poll(), "The other instance's process must be left alone")
            finally:
                for p in procs:
                    p.kill()
                    p.wait()


# Each process forks and dies, generation after generation, each living two milliseconds.
FORKER = """
import os, time
os.setsid()
while True:
    if os.fork(): os._exit(0)
    open("beat", "w").close()
    time.sleep(0.002)
"""


@PRODUCTION
class KeepsForking(unittest.TestCase):
    @MAC
    def test_a_process_that_forks_and_exits_all_the_time_is_never_taken_for_gone(self):
        for _ in range(5):
            with tempfile.TemporaryDirectory() as t:
                ws = Path(os.path.realpath(t)) / "a"
                for d in ("impl", "review"):
                    (ws / d).mkdir(parents=True)
                inst = launcher.Instance("implementer", ws, ws.parent / "state")
                launcher.prepare_state(inst)
                subprocess.Popen(launcher.sandboxed_argv(inst, ["/bin/sh", "-c", f"exec python3 -c '{FORKER}' &"]),
                                 cwd=ws / "impl", start_new_session=True).wait()
                beat = ws / "impl" / "beat"
                deadline = time.monotonic() + 20
                while not beat.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(beat.exists(), "It did not start")
                if survivors.clear(ws)[1]:
                    continue  # the machine was too busy to catch them all in five seconds: then it must say not clean
                before = beat.stat().st_mtime_ns
                time.sleep(0.3)
                self.assertEqual(beat.stat().st_mtime_ns, before, "It is still forking")

    def test_what_never_settles_is_not_called_clean(self):
        seen = iter([1, 0] * 100000)
        with mock.patch.object(survivors, "_look", lambda d: [2 ** 30] * next(seen)), \
                mock.patch.object(survivors, "CLEAR_SECONDS", 0.2):
            self.assertGreater(survivors.clear(Path("/Users/nobody/a"))[1], 0)


@MAC
class WhereTheHomeIs(unittest.TestCase):
    def test_sia_does_not_start_where_leftovers_cannot_be_told_apart(self):
        # Where the sandbox does not deny reading, an instance's processes look like any other: they cannot be found,
        # and that must not count as none.
        with tempfile.TemporaryDirectory() as t:
            home = Path(os.path.realpath(t))
            with mock.patch.object(launcher, "READ_DENY_ROOTS", ("/Users/nobody",)), \
                    mock.patch.object(config, "check", lambda *a: (None, mock.Mock(programs=set()))):
                with self.assertRaisesRegex(ConfigError, "home folder"):
                    k = supervisor.Kernel(home)
                    k.config.startable(k)

    def test_every_place_sia_is_really_used_is_fine(self):
        for home in ("/Users/x/SIA/sia-home", "/Volumes/d/home", "/private/var/folders/a/b/T/sia"):
            self.assertEqual(survivors.blind(Path(home)), "", home)
        self.assertNotEqual(survivors.blind(Path("/opt/sia")), "")
        self.assertNotEqual(survivors.blind(Path("/Users2/sia")), "")


class SomeoneElse(unittest.TestCase):
    def test_a_process_entering_its_own_sandbox_while_we_look_is_left_alone(self):
        # At the first question it is not in a sandbox yet (all allowed), at the second it is in its own (nothing
        # allowed): that must not add up to "may read the workspace, may not read the folder above".
        for enters_after in range(4):
            asked = []

            def check(pid, op, kind, path):
                asked.append(path)
                return 0 if len(asked) <= enters_after else 1
            with mock.patch.object(survivors, "_own_pids", lambda: [12345]), \
                    mock.patch.object(survivors, "_lib", mock.Mock(sandbox_check=check)):
                self.assertEqual(survivors.find(Path("/private/nobody/a-0001")), [], enters_after)


class WhatCannotBeKilled(VersionTestCase):
    def test_the_run_fails(self):
        self.configure(GOOD_IMPL)
        patch = ("import sys; sys.path.insert(0, sys.argv.pop(1)); from kernel import survivors, cli; "
                 "survivors.clear = lambda *d: (0, 1); sys.exit(cli.main(sys.argv[1:]))")
        repo = Path(__file__).resolve().parent.parent
        r = subprocess.run(["python3", "-c", patch, str(repo), "--home", str(self.home.path), "run", "加一条命令"],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cannot be ended", r.stdout)
        self.assertEqual(self.current(), 1)


if __name__ == "__main__":
    unittest.main()
