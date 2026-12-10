import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import launcher, survivors
from kernel.limits import ConfigError

ROOT = Path(__file__).resolve().parents[2]
ROLES = (*launcher.ROLES, launcher.ORCHESTRATOR, launcher.TRIAGE, launcher.KEEPER)


class PlatformSeam(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(os.path.realpath(tmp.name))

    def instances(self):
        for program in ("claude-code", "codex"):
            for role in ROLES:
                login = self.base / "login" if program == "codex" else None
                yield launcher.Instance(
                    role=role, attempt_dir=self.base / "a", state_dir=self.base / "s",
                    program=program, login_dir=login,
                )

    def test_darwin_argv_is_unchanged(self):
        argv = ["echo", "hi"]
        for inst in self.instances():
            expected = ["/usr/bin/sandbox-exec", "-p", launcher.build_profile(inst), *argv]
            with mock.patch.object(launcher, "SYSTEM", "darwin"):
                self.assertEqual(launcher.sandboxed_argv(inst, argv), expected, (inst.program, inst.role))

    def test_other_system_is_refused(self):
        inst = next(self.instances())
        with mock.patch.object(launcher, "SYSTEM", "linux"), mock.patch("subprocess.Popen") as popen:
            with self.assertRaises(ConfigError) as ctx:
                launcher.sandboxed_argv(inst, ["echo"])
            self.assertIn("linux", str(ctx.exception))
            with self.assertRaises(ConfigError):
                survivors.clear(self.base)
            with self.assertRaises(ConfigError):
                survivors.find(self.base)
            popen.assert_not_called()

    def test_import_without_system_library(self):
        code = (
            "import ctypes\n"
            "def boom(*a, **k):\n"
            "    raise OSError('no libSystem')\n"
            "ctypes.CDLL = boom\n"
            "import kernel.cli\n"
            "import kernel.survivors\n"
        )
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
