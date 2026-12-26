"""Which home a command works on that names none (kernel/doctor.py home_meant), through the real bin/sia with a HOME of the
test's own:

    python3 -m unittest tests.test_which_home
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import doctor, runs, versions
from tests.test_kernel_skeleton import SIA


class WhichHome(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name))
        self.usual = self.person / "sia-home"

    def make(self, name: str) -> Path:
        """A home where SIA's own part answers each command of its own with the home's name."""
        home = self.person / name
        doctor.make_home(home, 5, 60, None)

        def own_part(tree: Path) -> None:
            (tree / "sia").mkdir(parents=True)
            (tree / "sia" / "commands.py").write_text(f"print({name!r})\n")
        versions.VersionStore(home / "kernel").bootstrap(own_part)
        return home

    def sia(self, *argv: str, **env: str) -> tuple[int, str]:
        r = subprocess.run([*SIA, *argv], env={"HOME": str(self.person), "PATH": os.environ["PATH"], **env}, cwd=self.person,
                           capture_output=True, text=True, timeout=120)
        return r.returncode, r.stdout + r.stderr

    def test_a_new_terminal_finds_the_usual_home(self):
        self.make("sia-home")
        self.assertEqual(self.sia("lines"), (runs.EXIT_OK, "sia-home\n"))
        code, out = self.sia("inbox", "--json")
        self.assertEqual((code, out[:1]), (runs.EXIT_OK, "{"), out)

    def test_sia_home_goes_before_the_usual_one_and_a_home_on_the_command_line_before_both(self):
        self.make("sia-home")
        other, third = str(self.make("other")), str(self.make("third"))
        self.assertEqual(self.sia("lines", SIA_HOME=other)[1], "other\n")
        for named in (("--home", third), (f"--home={third}",)):
            self.assertEqual(self.sia(*named, "lines", SIA_HOME=other)[1], "third\n")
            self.assertEqual(self.sia(*named, "lines")[1], "third\n")

    def test_without_a_home_every_command_says_in_one_sentence_how_to_get_one(self):
        for argv in (("status",), ("serve",), ("lines",), ("open", "--no-browser"), ("order", "drop", "1", "--", "-h")):
            with self.subTest(argv):
                code, out = self.sia(*argv)
                self.assertEqual(code, runs.EXIT_REFUSED, out)
                self.assertRegex(out, rf"\AThere is no SIA home at {self.usual}: name yours with --home or SIA_HOME, or make one "
                                      r"with `\S+ \S+bin/sia start` for your project or `\S+ \S+bin/sia demo` for a sample\.\n\Z")
        self.assertEqual(list(self.person.iterdir()), [])

    def test_an_empty_sia_home_means_no_home(self):
        self.make("sia-home")
        code, out = self.sia("status", SIA_HOME="")
        self.assertEqual((code, out[:18]), (runs.EXIT_REFUSED, "SIA_HOME is empty,"))

    def test_a_home_may_stand_behind_the_command(self):
        self.make("sia-home")
        other = str(self.make("other"))
        for words in (("lines", "--home", other), ("lines", f"--home={other}")):
            self.assertEqual(self.sia(*words), (runs.EXIT_OK, "other\n"))
        self.assertIn(f"SIA home {other}\n", self.sia("doctor", "--no-login-check", "--home", other)[1])

    def test_below_commands_for_another_home_stands_how_to_write_them(self):
        """`sia unpause` in what SIA says about one home would end the pause of another one."""
        self.make("sia-home")
        other = str(self.make("other"))
        self.sia("--home", other, "pause")
        code, out = self.sia("--home", other, "status")
        self.assertIn("  sia unpause  ", out)
        self.assertRegex(out, rf"\n\nThis is about the SIA home at {other}\. In the commands above, write `\S+ \S+bin/sia --home "
                              rf"{other}` in place of `sia`\.\n\Z")
        for argv, env in ((("--home", other, "status"), {"SIA_HOME": other}), (("status",), {})):
            self.assertNotIn("in place of", self.sia(*argv, **env)[1])

    def test_help_and_the_version_need_no_home(self):
        for argv, says in (((), "SIA is "), (("status", "--help"), "usage: sia status "), (("--version",), "SIA ")):
            code, out = self.sia(*argv)
            self.assertEqual((code, out[:len(says)]), (runs.EXIT_OK, says))

    def test_a_command_that_sia_prints_names_the_home_only_where_it_would_mean_another_one(self):
        other = self.make("other")
        for home, env, named in ((self.usual, {}, True), (other, {}, True), (other, {"SIA_HOME": str(other)}, True)):
            self.assertEqual(self.names(home, env), named, (home, env))
        self.make("sia-home")
        for home, env, named in ((self.usual, {}, False), (self.usual, {"SIA_HOME": str(self.usual)}, False),
                                 (self.usual, {"SIA_HOME": str(other)}, True), (self.usual, {"SIA_HOME": ""}, True),
                                 (other, {}, True)):
            self.assertEqual(self.names(home, env), named, (home, env))

    def names(self, home: Path, env: dict) -> bool:
        with mock.patch.dict(os.environ, {"HOME": str(self.person), **env}):
            if not env:
                del os.environ["SIA_HOME"]
            return f"--home {home}" in doctor.sia(home, "serve")


if __name__ == "__main__":
    unittest.main()
