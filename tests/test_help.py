"""`sia`, `sia help` and `sia help <command>`: the page a person finds the commands on, through the real bin/sia with a
HOME of the test's own.

    python3 -m unittest tests.test_help
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from kernel import cli, runs
from tests.test_kernel_skeleton import SIA

ROOT = Path(__file__).resolve().parent.parent


class Help(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.person = Path(os.path.realpath(tmp.name))

    def sia(self, *argv: str) -> tuple[int, str]:
        r = subprocess.run([*SIA, *argv], env={"HOME": str(self.person), "PATH": os.environ["PATH"]}, cwd=self.person,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stderr, "")
        return r.returncode, r.stdout

    def test_sia_alone_shows_the_first_commands_on_one_screen(self):
        code, page = self.sia()
        self.assertEqual(code, runs.EXIT_OK)
        self.assertLessEqual(len(page.splitlines()), 40)
        self.assertIn("the SIA home at ~/sia-home. For another one, write\n`sia --home <folder> <command>`, or name it in SIA_HOME", page)
        for first in ("sia demo", "sia start", "sia order add", "sia approve", "sia status", "sia inbox", "sia serve"):
            self.assertIn(f"  {first} ", page)
        self.assertNotIn("sia triage-note", page)
        for same in (("help",), ("--help",), ("-h",), ("--home", "/no/home/there", "help")):
            self.assertEqual(self.sia(*same), (code, page), same)

    def test_a_damaged_home_does_not_stand_in_the_way(self):
        (self.person / "sia-home" / "kernel").mkdir(parents=True)
        (self.person / "sia-home" / "kernel" / "config.json").write_text("{")
        self.assertEqual(self.sia("help", "--all")[0], runs.EXIT_OK)

    def test_help_all_has_every_command_once(self):
        forms = [form for front, more in cli.GUIDE.values() for form in (*front, *more)]
        named = [cli._named(form) for form in forms]
        self.assertCountEqual(named, [*cli._parser()[2], *cli.OWN])
        page = self.sia("help", "--all")[1]
        for form in forms:
            self.assertEqual(page.count(f"\n  sia {form} "), 1, form)
        self.assertEqual([line for line in page.splitlines() if len(line) > 80 and not line.startswith("Here `sia` is: ")], [])

    def test_sias_own_part_has_the_commands_that_the_page_names(self):
        own = (ROOT / "sia" / "commands.py").read_text()
        for name in cli.OWN:
            self.assertIn(f'@command("{name}")', own)

    def test_help_for_one_command_is_what_the_command_says_itself(self):
        for words in (("status",), ("order",), ("order", "drop"), ("open",), ("demo",), ("start",), ("init",)):
            code, text = self.sia("help", *words)
            self.assertEqual((code, text), self.sia(*words, "--help"), words)
            self.assertEqual(code, runs.EXIT_OK)
            self.assertIn(f"usage: sia {' '.join(words)} ", text)
        for words in (("help",), ("--all",), ("help", "--all")):
            self.assertEqual(self.sia("help", *words), self.sia("help", *("--all",) * ("--all" in words)), words)
        self.assertEqual(self.sia("help", "--all", "status"), self.sia("status", "--help"))

    def test_help_for_a_command_of_sias_own_part_needs_no_home(self):
        for name in cli.OWN:
            code, text = self.sia("help", name)
            self.assertEqual((code, text.splitlines()[0][:len(f"usage: sia {name} [")]), (runs.EXIT_OK, f"usage: sia {name} ["))
            for same in ((name, "--help"), (name, "-h"), ("--home", "/no/home/there", name, "--help")):
                self.assertEqual(self.sia(*same), (code, text), same)

    def test_an_unknown_word_gets_one_sentence(self):
        code, text = self.sia("help", "no-such-command")
        self.assertEqual((code, len(text.splitlines())), (runs.EXIT_REFUSED, 1))
        self.assertIn("sia help --all", text)


if __name__ == "__main__":
    unittest.main()
