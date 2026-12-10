"""远程检查执行程序（kernel.candidate_checks.EXECUTOR_SOURCE）的测试：用假 bwrap 顶替真的。"""

import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

from kernel import candidate_checks

FAKE_BWRAP = """#!%s
import os, sys
a = sys.argv[1:]
os.chdir(a[a.index("--chdir") + 1])
os.execvp(a[a.index("--") + 1], a[a.index("--") + 1:])
"""


def make_tar(members):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for name, kind, extra in members:
            info = tarfile.TarInfo(name)
            if kind == "file":
                info.size = len(extra)
                tf.addfile(info, io.BytesIO(extra))
            elif kind == "link":
                info.type = tarfile.SYMTYPE
                info.linkname = extra
                tf.addfile(info)
            else:
                info.type = tarfile.DIRTYPE
                info.mode = extra
                tf.addfile(info)
    return buf.getvalue()


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        fake = os.path.join(self.bin, "bwrap")
        with open(fake, "w") as f:
            f.write(FAKE_BWRAP % sys.executable)
        os.chmod(fake, 0o755)
        self.root = os.path.join(self.tmp, "root")
        os.mkdir(self.root, 0o700)
        self.out = os.path.join(self.tmp, "out")
        os.mkdir(self.out)
        self.path = self.bin + ":/usr/bin:/bin"

    def start(self, cmd, members=(), path=None, **over):
        tar = make_tar(members)
        cfg = {"cmd": cmd, "root": self.root, "timeout": 20, "disk_mb": 1, "tree_mb": 1, "tar_size": len(tar)}
        cfg.update(over)
        env = dict(os.environ, PATH=path or self.path)
        argv = [sys.executable, "-I", "-c", candidate_checks.EXECUTOR_SOURCE]
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env)
        p.stdin.write(json.dumps(cfg).encode() + b"\n" + tar)
        p.stdin.flush()
        return p

    def run_it(self, cmd, members=(), **kw):
        over = {k: v for k, v in kw.items() if k != "path"}
        p = self.start(cmd, members, kw.get("path"), **over)
        out = p.stdout.readline()
        p.stdin.close()
        p.wait(timeout=30)
        p.stdout.close()
        return json.loads(out)

    def leftovers(self):
        return [n for n in os.listdir(self.root) if n.startswith("rc-")]

    def test_pass_and_log(self):
        res = self.run_it(["sh", "-c", "echo hello; cat a.txt"], [("a.txt", "file", b"data")])
        self.assertEqual(res["outcome"], "pass")
        self.assertEqual(res["exit"], 0)
        self.assertIn("hello\ndata", res["log_head"])
        self.assertEqual(self.leftovers(), [])

    def test_fail(self):
        res = self.run_it(["sh", "-c", "exit 3"])
        self.assertEqual((res["outcome"], res["exit"]), ("fail", 3))
        self.assertEqual(self.leftovers(), [])

    def test_timeout(self):
        res = self.run_it(["sleep", "30"], timeout=1)
        self.assertEqual(res["outcome"], "timeout")
        self.assertEqual(self.leftovers(), [])

    def test_log_truncated(self):
        res = self.run_it(["sh", "-c", "yes x | head -c 200000"])
        self.assertEqual(len(res["log_head"]), 16 * 1024)
        self.assertEqual(len(res["log_tail"]), 48 * 1024)
        self.assertAlmostEqual(res["truncated"], 200000 - 64 * 1024, delta=200)

    def test_stdin_closed_kills_everything(self):
        pidfile = os.path.join(self.out, "pid")
        p = self.start(["sh", "-c", "echo $$ > %s; exec sleep 300" % pidfile])
        deadline = time.time() + 10
        while not os.path.exists(pidfile) and time.time() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        pid = int(open(pidfile).read())
        p.stdin.close()
        p.wait(timeout=5)
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(self.leftovers(), [])

    def test_stalled_when_bytes_stop(self):
        res = self.run_it(["sleep", "30"], stall=1)
        self.assertEqual(res["outcome"], "stalled")
        self.assertEqual(self.leftovers(), [])

    def test_no_bwrap(self):
        res = self.run_it(["true"], path="/nonexistent")
        self.assertEqual(res["outcome"], "env")
        self.assertIn("bwrap", res["detail"])

    def test_disk_limit(self):
        res = self.run_it(["sh", "-c", "head -c 5000000 /dev/zero > big; sleep 30"])
        self.assertEqual(res["outcome"], "disk")
        self.assertEqual(self.leftovers(), [])

    def test_root_is_link(self):
        link = os.path.join(self.tmp, "link")
        os.symlink(self.root, link)
        res = self.run_it(["true"], root=link)
        self.assertEqual(res["outcome"], "env")

    def test_root_wrong_mode_or_owner(self):
        os.chmod(self.root, 0o755)
        self.assertEqual(self.run_it(["true"])["outcome"], "env")
        self.assertEqual(self.run_it(["true"], root="/")["outcome"], "env")

    def test_tar_bad_paths(self):
        for name in ("../x", "/abs", "a/../../x"):
            res = self.run_it(["true"], [(name, "file", b"x")])
            self.assertEqual(res["outcome"], "bad_tar", name)
        self.assertEqual(self.leftovers(), [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x")))

    def test_tar_too_big(self):
        res = self.run_it(["true"], [("big", "file", b"x" * (2 * 1024 * 1024))])
        self.assertEqual(res["outcome"], "bad_tar")

    def test_tar_link_then_same_name_file(self):
        victim = os.path.join(self.out, "victim")
        open(victim, "w").write("keep")
        res = self.run_it(["true"], [("a", "link", victim), ("a", "file", b"evil")])
        self.assertEqual(res["outcome"], "bad_tar")
        self.assertEqual(open(victim).read(), "keep")

    def test_tar_dot_slash_link_then_member_under_it(self):
        res = self.run_it(["true"], [("./b", "link", self.out), ("b/outside.txt", "file", b"evil")])
        self.assertEqual(res["outcome"], "bad_tar")
        self.assertEqual(os.listdir(self.out), [])

    def test_read_only_dirs_are_removed(self):
        members = [("d", "dir", 0o555), ("d/f", "file", b"x")]
        res = self.run_it(["sh", "-c", "mkdir -p e/g; touch e/g/h; chmod 555 e/g e"], members)
        self.assertEqual(res["outcome"], "pass")
        self.assertNotIn("cleanup_error", res)
        self.assertEqual(self.leftovers(), [])

    def test_old_rc_is_cleaned(self):
        old = os.path.join(self.root, "rc-old")
        os.makedirs(os.path.join(old, "d"))
        open(os.path.join(old, "d", "f"), "w").close()
        os.chmod(os.path.join(old, "d"), 0o555)
        self.assertEqual(self.run_it(["true"])["outcome"], "pass")
        self.assertEqual(self.leftovers(), [])

    def test_bwrap_args(self):
        args = candidate_checks.bwrap_args(["make", "test"], "/r/rc-1", ["/opt/x"])
        self.assertEqual(args[0], "bwrap")
        for flag in ("--unshare-all", "--die-with-parent", "--new-session", "--clearenv"):
            self.assertIn(flag, args)
        self.assertEqual(args[-3:], ["--", "make", "test"])
        self.assertIn("/opt/x", args)
        i = args.index("--bind")
        self.assertEqual(args[i + 1:i + 3], ["/r/rc-1", "/r/rc-1"])
        self.assertEqual(args.count("--bind"), 1)


if __name__ == "__main__":
    unittest.main()
