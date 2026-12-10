import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

from kernel import candidate_checks

FAKE_BWRAP = """#!/usr/bin/env python3
import os, sys
args = sys.argv[1:]
os.chdir(args[args.index("--chdir") + 1])
os.execvp(args[args.index("--") + 1], args[args.index("--") + 1:])
"""


PID_CODE = "import os, time\nopen('pid', 'w').write(str(os.getpid()))\ntime.sleep(60)"


def make_tar(files=None, extra=None):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, body in (files or {}).items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
        for info in extra or []:
            tar.addfile(info)
    return buf.getvalue()


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve()
        self.bin = base / "bin"
        self.bin.mkdir()
        fake = self.bin / "bwrap"
        fake.write_text(FAKE_BWRAP)
        fake.chmod(0o755)
        self.root = base / "root"
        self.root.mkdir(mode=0o700)
        self.root.chmod(0o700)

    def start(self, command, tar=None, path=None, **over):
        tar = make_tar({"a.txt": b"hi"}) if tar is None else tar
        cfg = {"command": command, "root": str(self.root), "minutes": 1,
               "tree_mb": 5, "disk_mb": 50, "tar_bytes": len(tar)}
        cfg.update(over)
        env = {"PATH": path if path is not None else str(self.bin) + ":/usr/bin:/bin"}
        proc = subprocess.Popen(
            [sys.executable, "-I", "-c", candidate_checks.EXECUTOR_SOURCE],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        proc.stdin.write(json.dumps(cfg).encode() + b"\n" + tar)
        proc.stdin.flush()
        self.addCleanup(proc.kill)
        return proc

    def run_it(self, command, **kw):
        proc = self.start(command, **kw)
        out = proc.stdout.readline()
        proc.stdin.close()
        proc.wait(timeout=30)
        return json.loads(out)

    def leftovers(self):
        return [p.name for p in self.root.iterdir() if p.name.startswith("rc-")]

    def test_pass(self):
        res = self.run_it(["python3", "-c", "print(open('a.txt').read())"])
        self.assertEqual(res["outcome"], "ok")
        self.assertEqual(res["exit"], 0)
        self.assertIn("hi", res["head"])
        self.assertEqual(self.leftovers(), [])

    def test_fail(self):
        res = self.run_it(["python3", "-c", "raise SystemExit(3)"])
        self.assertEqual((res["outcome"], res["exit"]), ("failed", 3))
        self.assertEqual(self.leftovers(), [])

    def test_timeout(self):
        res = self.run_it(["sleep", "30"], minutes=0.03)
        self.assertEqual(res["outcome"], "timeout")
        self.assertEqual(self.leftovers(), [])

    def test_log_head_tail_cut(self):
        code = "print('x' * 200000, end='')"
        res = self.run_it(["python3", "-c", code])
        self.assertEqual(len(res["head"]), 16 * 1024)
        self.assertEqual(len(res["tail"]), 48 * 1024)
        self.assertGreaterEqual(res["cut"], 200000 - 64 * 1024)
        self.assertTrue(res["tail"].endswith("x"))

    def find_pid(self, proc):
        for _ in range(100):
            proc.stdin.write(b"k")
            proc.stdin.flush()
            for rc in self.root.glob("rc-*/tree/pid"):
                text = rc.read_text()
                if text:
                    return int(text)
            time.sleep(0.1)
        proc.kill()
        self.fail("command never started")

    def alive(self, pid):
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True

    def test_stdin_closed_kills_everything(self):
        code = PID_CODE
        proc = self.start(["python3", "-c", code])
        pid = self.find_pid(proc)
        proc.stdin.close()
        out = proc.communicate(timeout=5)[0]
        self.assertEqual(json.loads(out)["outcome"], "lost")
        time.sleep(0.2)
        self.assertFalse(self.alive(pid))
        self.assertEqual(self.leftovers(), [])

    def test_keepalive_byte_stops(self):
        code = PID_CODE
        proc = self.start(["python3", "-c", code], keepalive=3)
        pid = self.find_pid(proc)
        proc.stdin.write(b"k")
        proc.stdin.flush()
        out = proc.stdout.readline()
        self.assertEqual(json.loads(out)["outcome"], "lost")
        time.sleep(0.2)
        self.assertFalse(self.alive(pid))
        self.assertEqual(self.leftovers(), [])

    def test_no_bwrap(self):
        res = self.run_it(["true"], path="/nonexistent")
        self.assertEqual(res["outcome"], "env")
        self.assertIn("bwrap", res["reason"])

    def test_disk_over(self):
        code = "import time\nopen('big', 'wb').write(b'x' * 3000000)\ntime.sleep(30)"
        res = self.run_it(["python3", "-c", code], disk_mb=1)
        self.assertEqual(res["outcome"], "disk_over")
        self.assertEqual(self.leftovers(), [])

    def test_root_is_symlink(self):
        link = self.root.parent / "link"
        link.symlink_to(self.root)
        res = self.run_it(["true"], root=str(link))
        self.assertEqual(res["outcome"], "env")

    def test_root_wrong_mode(self):
        self.root.chmod(0o755)
        res = self.run_it(["true"])
        self.assertEqual(res["outcome"], "env")
        self.assertIn("700", res["reason"])

    def test_root_locked(self):
        first = self.start(["sleep", "30"])
        for _ in range(100):
            if list(self.root.glob("rc-*/tree")):
                break
            time.sleep(0.1)
        res = self.run_it(["true"])
        self.assertEqual(res["outcome"], "env")
        self.assertIn("locked", res["reason"])
        first.stdin.close()
        first.communicate(timeout=10)

    def test_old_rc_removed(self):
        old = self.root / "rc-old"
        old.mkdir()
        (old / "f").write_text("x")
        res = self.run_it(["true"])
        self.assertEqual(res["outcome"], "ok")
        self.assertFalse(old.exists())

    def test_tar_dotdot_and_absolute(self):
        for name in ("../evil", "a/../../evil", "/abs/evil"):
            res = self.run_it(["true"], tar=make_tar({name: b"x"}))
            self.assertEqual(res["outcome"], "env", name)
            self.assertIn("not allowed", res["reason"])
        self.assertFalse((self.root.parent / "evil").exists())

    def test_tar_special_type_and_size(self):
        info = tarfile.TarInfo("fifo")
        info.type = tarfile.FIFOTYPE
        res = self.run_it(["true"], tar=make_tar(extra=[info]))
        self.assertEqual(res["outcome"], "env")
        big = make_tar({"big": b"x" * 2000000})
        res = self.run_it(["true"], tar=big, tree_mb=1)
        self.assertEqual(res["outcome"], "env")
        self.assertIn("tree_mb", res["reason"])

    def test_tar_through_symlink(self):
        link = tarfile.TarInfo("l")
        link.type = tarfile.SYMTYPE
        link.linkname = "sub"
        tar = make_tar(extra=[link])
        tar2 = make_tar({"l/x": b"x"}, extra=[link])
        self.assertEqual(self.run_it(["true"], tar=tar)["outcome"], "ok")
        self.assertEqual(self.run_it(["true"], tar=tar2)["outcome"], "env")


class BwrapArgsTest(unittest.TestCase):
    def test_args(self):
        args = candidate_checks.bwrap_args("/r/rc-1", ["make", "t"], ["/opt/x"])
        for flag in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(flag, args)
        self.assertEqual(args[-3:], ["--", "make", "t"])
        self.assertIn("/opt/x", args)
        i = args.index("--bind")
        self.assertEqual(args[i + 1:i + 3], ["/r/rc-1", "/r/rc-1"])
        self.assertEqual(args.count("--bind"), 1)
        names = [args[j + 1] for j, a in enumerate(args) if a == "--setenv"]
        self.assertEqual(names, ["PATH", "HOME", "TMPDIR", "LANG"])
        self.assertEqual(args[args.index("--chdir") + 1], "/r/rc-1/tree")

    def test_source_is_standalone(self):
        src = candidate_checks.EXECUTOR_SOURCE
        compile(src, "executor", "exec")
        self.assertNotIn("kernel", src)


if __name__ == "__main__":
    unittest.main()
