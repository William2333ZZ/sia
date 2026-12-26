"""Which home a command works on that names none (kernel/doctor.py home_meant), through the real bin/sia with a HOME of the
test's own:

    python3 -m unittest tests.test_which_home
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from kernel import doctor, kernels, runs, versions
from tests.test_kernel_skeleton import SIA


def how_to_write_them(home: str) -> str:
    """What stands with an answer about a home that `sia` alone would not work on."""
    return rf"This is about the SIA home at {home}\. For its commands, write `\S+ \S+bin/sia --home {home}` in place of `sia`\."


class WhichHome(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(dir="/tmp")  # a home's path may only be so long (model_login.no_room)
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

    def test_an_answer_that_nobody_reads_to_its_end_is_still_an_answer(self):
        """As in `sia status | head`."""
        read, write = os.pipe()
        os.close(read)
        self.addCleanup(os.close, write)
        r = subprocess.run([*SIA, "--home", str(self.make("other")), "inbox"], env={"HOME": str(self.person), "PATH": os.environ["PATH"]},
                           stdout=write, stderr=subprocess.PIPE, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stderr), (runs.EXIT_OK, ""))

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
            self.assertEqual(self.sia(*named, "lines", SIA_HOME=other)[1].splitlines()[0], "third")
            self.assertEqual(self.sia(*named, "lines")[1].splitlines()[0], "third")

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
            code, out = self.sia(*words)
            self.assertEqual((code, out.splitlines()[0]), (runs.EXIT_OK, "other"))
        self.assertIn(f"SIA home {other}\n", self.sia("doctor", "--no-login-check", "--home", other)[1])

    def test_each_answer_about_another_home_ends_with_how_to_write_its_commands(self):
        """`sia accept 1` in what SIA says about one home would accept what waits in another one."""
        self.make("sia-home")
        other = str(self.make("other"))
        for says, *words in (("Nothing is going on", "status"), ("Nothing is waiting", "inbox"), ("no item 1 waits", "accept", "1"),
                             ("other\n", "lines"), ("usage: sia order drop", "order", "drop", "--", "--home")):
            with self.subTest(words):
                out = self.sia("--home", other, *words)[1]
                self.assertIn(says, out)
                (self.assertNotRegex if says.startswith("usage") else self.assertRegex)(out, rf"\n\n{how_to_write_them(other)}\n\Z")
        for argv, env in ((("--home", other, "status"), {"SIA_HOME": other}), (("status",), {}), (("--home", other, "inbox", "--json"), {}),
                          (("--home", str(self.person / "no home"), "status"), {})):
            self.assertNotIn("in place of", self.sia(*argv, **env)[1], argv)

    def test_a_kernel_that_is_too_old_to_say_it_gets_it_said_above_its_answer(self):
        """As after an update, while the home still works with the Kernel that it had."""
        self.make("sia-home")
        other = self.make("other")
        old = other / "kernel" / "kernels" / "old"
        for file, text in (("bin/sia", "print('Write `sia unpause`.')\n"), ("kernel/supervisor.py", ""), ("kernel/doctor.py", "")):
            (old / file).parent.mkdir(parents=True, exist_ok=True)
            (old / file).write_text(text)
        (old.parent / "current.json").write_text(json.dumps({"current": old.name}))
        self.assertRegex(self.sia("--home", str(other), "status")[1], rf"\A{how_to_write_them(str(other))}\n\nWrite `sia unpause`\.\n\Z")
        self.assertEqual(self.sia("--home", str(other), "inbox", "--json")[1], "Write `sia unpause`.\n")
        (old / "kernel" / "doctor.py").write_text("def elsewhere(home):\n")
        self.assertEqual(self.sia("--home", str(other), "status")[1], "Write `sia unpause`.\n")

    def test_a_home_that_never_ran_has_the_lines_and_versions_of_a_new_one(self):
        doctor.make_home(self.usual, 5, 60, None)
        self.assertIn("Implement → Review", self.sia("lines")[1])
        self.assertEqual(self.sia("versions"), (runs.EXIT_OK, "SIA has no versions yet.\n"))
        self.assertIsNone(versions.VersionStore(self.usual / "kernel").current())

    def test_the_place_of_a_new_home_may_be_named_as_every_other_home_is(self):
        for n, words in enumerate((("--home", "{}", "init"), ("init", "--home", "{}"), ("init", "{}"))):
            home = self.person / str(n)
            code, out = self.sia(*(word.format(home) for word in words), "--minutes", "60")
            self.assertEqual((code, doctor.is_home(home)), (runs.EXIT_OK, True), out)

    def test_help_and_the_version_need_no_home(self):
        for argv, says in (((), "SIA is "), (("status", "--help"), "usage: sia status "), (("--version",), "SIA ")):
            code, out = self.sia(*argv)
            self.assertEqual((code, out[:len(says)]), (runs.EXIT_OK, says))

    def test_the_version_is_that_of_the_usual_home_which_can_be_older_than_what_is_installed(self):
        """As after `sia switch-kernel --back`."""
        self.make("sia-home")
        old = self.usual / "kernel" / "kernels" / "old"
        for file, text in (("bin/sia", "print('SIA 0.1.9')\n"), ("kernel/supervisor.py", ""), ("kernel/kernels.py", 'VERSION = "0.1.9"\n')):
            (old / file).parent.mkdir(parents=True, exist_ok=True)
            (old / file).write_text(text)
        (old.parent / "current.json").write_text(json.dumps({"current": old.name}))
        self.assertEqual(self.sia("--version"), (runs.EXIT_OK, "SIA 0.1.9\n"))
        self.assertIn(f"SIA {kernels.VERSION}", self.sia("--version", SIA_HOME="")[1])  # the installer asks so which one is installed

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
