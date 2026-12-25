"""`bin/seed`: master's copy of SIA's own part comes from the newest version, without what is about its owner, and a
release whose copy is old or not whole is refused (ADR-0045).

A throwaway repository stands in for this one, and another for the branch `sia-live` on its origin. The lists of what a
new home does not get are short ones made for these tests; tests/test_seed_project.py looks at what the real ones leave.

python3 -m unittest tests.test_seed_tool -v
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

from kernel import ownership

REPO = Path(__file__).resolve().parent.parent
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
loader = SourceFileLoader("seed_tool", str(REPO / "bin/seed"))
seed = importlib.util.module_from_spec(importlib.util.spec_from_loader("seed_tool", loader))
loader.exec_module(seed)

TESTS = '''class OwnersCases:
    def test_a_case(self):
        pass

class Rules:
    def test_a_rule(self):
        pass

    def test_the_owners_goal(self):
        for x in (1, 2):

            pass

    def test_another_rule(self):
        pass
'''
VERSION_2 = {"sia/a.py": "new\n", "docs/adr/1001-a.md": "Status: in use (#77)\n", "kernel/cli.py": "x\n", "docs/goal.md": "the owner's goal\n",
             "docs/bootstrap-acceptance.md": "how far it is\n", "sia/tests/decision_cases.json": "{}",
             "docs/research/private.md": "notes\n", "sia/tests/test_a.py": TESTS}


class SeedTool(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo, self.live = Path(tmp.name) / "repo", Path(tmp.name) / "live"
        for patch in (mock.patch.multiple(seed, REPO=self.repo, REWORDED={"docs/adr/*.md": ((r" \(#\d+\)", ""),)}, LEFT_OUT={
                          "the owner's papers": (*ownership.NEW_HOME_FILES, "docs/research/*", "sia/tests/test_a.py::OwnersCases",
                                                 "sia/tests/test_a.py::test_the_owners_goal")}),
                      mock.patch.object(ownership, "SEED", self.repo / "kernel/seed.json")):
            patch.start()
            self.addCleanup(patch.stop)
        subprocess.run([*GIT, "init", "-q", str(self.repo)], check=True)
        subprocess.run([*GIT, "init", "-q", "-b", "sia-live", str(self.live)], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "remote", "add", "origin", str(self.live)], check=True)
        self.commit(self.live, "Version 2: a better a", VERSION_2)
        self.commit(self.repo, "an old seed", {
            "sia/a.py": "old\n", "sia/gone.py": "old\n", "docs/goal.md": "a new home's goal\n", "kernel/seed.json": json.dumps(
                {"version": 1, "commit": "", "files": seed.digests({"sia/a.py": (b"old\n", 0), "sia/gone.py": (b"old\n", 0)})})})

    def commit(self, root: Path, subject: str, files: dict[str, str] = {}) -> None:
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text)
        subprocess.run([*GIT, "-C", str(root), "add", "-A"], check=True)
        subprocess.run([*GIT, "-C", str(root), "commit", "-q", "--allow-empty", "-m", subject], check=True)

    def seed(self, *argv: str) -> tuple[int, str]:
        said = io.StringIO()
        with mock.patch("sys.argv", ["bin/seed", *argv]), contextlib.redirect_stdout(said):
            try:
                return seed.main(), said.getvalue()
            except SystemExit as e:
                return 1, str(e)

    def take(self, *argv: str) -> None:
        code, said = self.seed("take", *argv)
        self.assertEqual(code, 0, said)
        self.commit(self.repo, "take the seed")

    def test_an_old_seed_is_refused_until_it_is_taken_again(self):
        self.assertEqual(self.seed("check"), (1, "The seed in HEAD is version 1. SIA now runs version 2. Files that differ: 4. Run bin/seed take.\n"))
        self.take()
        self.assertEqual(self.seed("check"), (0, "The seed in HEAD is version 2. SIA now runs version 2. The files are the same.\n"))
        self.commit(self.live, "Version 3: a again", {"sia/a.py": "newer\n"})
        self.assertEqual(self.seed("check")[0], 1)

    def test_it_takes_the_version_without_what_is_about_its_owner(self):
        self.take()
        self.assertEqual(sorted(json.loads((self.repo / "kernel/seed.json").read_text())["files"]),
                         ["docs/adr/1001-a.md", "sia/a.py", "sia/tests/test_a.py"])
        self.assertEqual((self.repo / "sia/a.py").read_text(), "new\n")
        self.assertEqual((self.repo / "docs/adr/1001-a.md").read_text(), "Status: in use\n")
        self.assertEqual((self.repo / "docs/goal.md").read_text(), "a new home's goal\n")
        self.assertEqual((self.repo / "sia/tests/test_a.py").read_text(), "class Rules:\n    def test_a_rule(self):\n        pass\n\n"
                                                                          "    def test_another_rule(self):\n        pass\n")
        for rel in ("sia/gone.py", "kernel/cli.py", "docs/research/private.md"):
            self.assertFalse((self.repo / rel).exists(), rel)

    def test_a_page_that_no_longer_says_what_a_new_home_does_not_get_stops_it(self):
        self.commit(self.live, "Version 3: other words", {"docs/adr/1001-a.md": "Status: since Order 77\n", "sia/tests/test_a.py": "class Rules:\n    pass\n"})
        before = (self.repo / "kernel/seed.json").read_text()
        for what in ("take", "check"):
            code, said = self.seed(what)
            self.assertEqual(code, 1)
            for named in ("docs/adr/*.md", "OwnersCases", "test_the_owners_goal"):
                self.assertIn(named, said)
        self.assertEqual((self.repo / "kernel/seed.json").read_text(), before)

    def test_a_file_that_a_new_home_does_not_get_and_that_moved_stops_it(self):
        subprocess.run([*GIT, "-C", str(self.live), "mv", "docs/research", "docs/studies"], check=True)
        self.commit(self.live, "Version 3: another folder")
        code, said = self.seed("take")
        self.assertEqual(code, 1)
        self.assertIn("- docs/research/*: no such file", said)
        self.assertFalse((self.repo / "docs/studies").exists())

    def test_a_version_that_changes_only_what_is_left_out_is_not_ahead(self):
        self.take()
        self.commit(self.live, "Version 3: more notes", {"docs/research/more.md": "notes\n"})
        self.commit(self.live, "Align Kernel files to the running Kernel", {"kernel/cli.py": "y\n"})
        self.assertEqual(self.seed("check"), (0, "The seed in HEAD is version 2. SIA now runs version 3. The files are the same.\n"))

    def test_the_commit_to_be_released_counts_and_not_the_folder(self):
        self.assertEqual(self.seed("take")[0], 0)
        self.assertEqual(self.seed("check")[0], 1)  # taken and not committed
        subprocess.run([*GIT, "-C", str(self.repo), "add", "kernel/seed.json", "sia/a.py"], check=True)
        subprocess.run([*GIT, "-C", str(self.repo), "commit", "-q", "-m", "part of it"], check=True)
        code, said = self.seed("check")
        self.assertEqual(code, 1)
        self.assertIn("HEAD does not hold the seed its kernel/seed.json lists. Files that differ: 3", said)
        self.commit(self.repo, "all of it")
        self.assertEqual(self.seed("check")[0], 0)
        self.assertEqual(self.seed("check", "HEAD~1")[0], 1)  # another commit than the one checked out

    def test_an_older_version_is_taken_only_when_it_is_named(self):
        self.take()
        self.commit(self.live, "Version 3: a minute ago", {"sia/a.py": "newer\n"})
        self.assertEqual(self.seed("check")[0], 1)
        self.assertEqual(self.seed("check", "--version", "2"), (0, "The seed in HEAD is version 2. You asked for version 2; the newest is 3. The files are the same.\n"))
        self.take()
        self.assertEqual(self.seed("check", "--version", "2")[0], 1)  # it is not the version you named
        self.take("--version", "2")
        self.assertEqual((self.repo / "sia/a.py").read_text(), "new\n")
        self.assertEqual(self.seed("check", "--version", "9"), (1, "seed: sia-live names no version 9 of SIA's own part"))
        self.assertEqual(self.seed("take", "--version", "0"), (1, "seed: sia-live names no version 0 of SIA's own part"))

    def test_after_a_rollback_the_version_in_use_is_the_newest(self):
        self.commit(self.live, "Version 3: a mistake", {"sia/a.py": "wrong\n"})
        self.take()
        self.commit(self.live, "Roll back to version 2", {"sia/a.py": "new\n"})
        self.assertEqual(self.seed("check"), (1, "The seed in HEAD is version 3. SIA now runs version 2. Files that differ: 1. Run bin/seed take.\n"))


if __name__ == "__main__":
    unittest.main()
