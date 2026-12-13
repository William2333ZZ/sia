"""A command line holding half a character is refused before anything is written.

The shell can cut a multibyte character in half (a deletion or a paste); Python then holds a lone surrogate, which no
record can store. `sia answer 1 "..."` crashed with UnicodeEncodeError halfway through writing the inbox and left
kernel/channel/inbox.<pid>.tmp behind. Every command that takes free text (answer, accept, reject, overrule,
triage-note, approve-kernel, reject-kernel, run) now says so in plain words and changes nothing.

Rerun: bin/test tests.test_half_character
"""
import unittest
from pathlib import Path

from kernel import cli, decision, runs
from tests.test_orchestration import Home

HALF = "好的，就这样\udce5\udca5"  # 好 is e5 a5 bd in UTF-8: its first two bytes, as the child process reads them


def files(root: Path) -> dict[str, tuple[int, int]]:
    return {str(p.relative_to(root)): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


class HalfCharacter(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Home()
        self.addCleanup(self.home.cleanup)
        self.home.config({}, decision={"kind": "cli"})
        dm = decision.CommandLineDecisionMaker(self.home.kernel)
        for key, ask in (("a-0001:q", lambda: dm.ask("先做哪一个？", "上下文", key)),
                         ("a-0001:o", lambda: dm.approve("一张工作项", "正文", key))):
            with self.assertRaises(decision.Waiting):
                ask()

    def test_every_free_text_command_refuses_it_in_plain_words_and_writes_nothing(self):
        before = files(self.home.path)
        for args in (("answer", "1", HALF), ("accept", "2", HALF), ("reject", "2", HALF), ("overrule", "1", HALF),
                     ("triage-note", "1", "agree", HALF), ("approve-kernel", "a-0001", "0" * 12, HALF),
                     ("reject-kernel", "a-0001", "0" * 12, HALF), ("run", HALF)):
            with self.subTest(command=args[0]):
                r = self.home.sia(*args)
                self.assertEqual(r.returncode, runs.EXIT_REFUSED, r.stdout + r.stderr)
                self.assertIn(cli.HALF_CHARACTER, r.stdout)
                self.assertNotIn("Traceback", r.stdout + r.stderr)
                self.assertEqual(files(self.home.path), before)

    def test_the_same_answer_typed_whole_is_still_taken(self):
        self.home.sia("answer", "1", HALF)
        r = self.home.sia("answer", "1", "好的，就这样")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(decision.CommandLineDecisionMaker(self.home.kernel).open_items()[0]["number"], 2)


if __name__ == "__main__":
    unittest.main()
