"""#605：沙箱和残留进程按操作系统选；macOS 上的行为一个字不变。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import launcher, survivors
from kernel.limits import ConfigError

ROOT = Path(__file__).resolve().parents[2]


class PlatformSeam(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        for name in ("attempt", "login", "kernel"):
            (self.root / name).mkdir()

    def instance(self, role, program):
        login = self.root / "login" if program == "codex" else None
        return launcher.Instance(role, self.root / "attempt", self.root / f"state-{role}",
                                 program=program, login_dir=login)

    def test_darwin_argv_is_unchanged(self):
        argv = ["tool", "--flag", "x y"]
        protected = (self.root / "kernel",)
        with mock.patch.object(launcher, "SYSTEM", "darwin"):
            for program in launcher.PROGRAMS:
                for role in launcher.ROLES:
                    inst = self.instance(role, program)
                    # 改之前的写法：写死 sandbox-exec，规则文本就是 build_profile 的结果。
                    before = ["/usr/bin/sandbox-exec", "-p", launcher.build_profile(inst, protected), *argv]
                    self.assertEqual(launcher.sandboxed_argv(inst, argv, protected), before, (program, role))

    def test_other_system_refuses(self):
        inst = self.instance("implementer", "claude-code")
        with mock.patch.object(launcher, "SYSTEM", "linux"):
            with mock.patch("subprocess.Popen") as popen, mock.patch("subprocess.run") as run:
                with self.assertRaises(ConfigError) as cm:
                    launcher.sandboxed_argv(inst, ["tool"])
                self.assertIn("linux", str(cm.exception))
                with self.assertRaises(ConfigError):
                    survivors.clear(self.root / "attempt")
                with self.assertRaises(ConfigError):
                    survivors.find(self.root / "attempt")
            popen.assert_not_called()
            run.assert_not_called()

    def test_import_does_not_load_libsystem(self):
        code = (
            "import ctypes\n"
            "def boom(*a, **k):\n"
            "    raise OSError('no libSystem')\n"
            "ctypes.CDLL = boom\n"
            "import kernel.cli\n"
            "import kernel.survivors\n"
            "print('ok')\n"
        )
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ok", done.stdout)


if __name__ == "__main__":
    unittest.main()
