"""按操作系统选沙箱和残留进程的口子（ADR-0030，工作项 #635）。"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import kernel
from kernel import launcher, survivors
from kernel.limits import ConfigError

REPO = Path(kernel.__file__).resolve().parent.parent

NO_LIBSYSTEM = """
import ctypes
def boom(*a, **k):
    raise OSError("no libSystem")
ctypes.CDLL = boom
import kernel.cli
print("ok")
"""


class PlatformSeamTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))

    def instance(self, role, program):
        login = self.tmp / "login" if program == "codex" else None
        return launcher.Instance(role, self.tmp / "attempt", self.tmp / "state", program, login)

    def test_darwin_argv_unchanged(self):
        argv = ["echo", "hi"]
        roles = (*launcher.ROLES, launcher.ORCHESTRATOR)
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            for program in ("claude-code", "codex"):
                for role in roles:
                    inst = self.instance(role, program)
                    expected = ["/usr/bin/sandbox-exec", "-p", launcher.build_profile(inst), *argv]
                    self.assertEqual(launcher.sandboxed_argv(inst, argv), expected)

    def test_import_cli_without_libsystem(self):
        done = subprocess.run([sys.executable, "-c", NO_LIBSYSTEM], cwd=REPO,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ok", done.stdout)

    def test_linux_refuses(self):
        inst = self.instance("implementer", "claude-code")
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            with mock.patch.object(subprocess, "Popen") as popen:
                with self.assertRaises(ConfigError) as ctx:
                    launcher.sandboxed_argv(inst, ["echo"])
                self.assertIn("linux", str(ctx.exception))
                with self.assertRaises(ConfigError):
                    survivors.clear(self.tmp)
                with self.assertRaises(ConfigError):
                    survivors.find(self.tmp)
                popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
