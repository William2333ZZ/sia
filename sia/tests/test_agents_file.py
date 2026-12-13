"""#840: the builder kickoff says 'Read AGENTS.md first.', so the repository root has to hold that file.

AGENTS.md is a pointer to the lessons and the coding standards. Their rules stay written in those two documents.
"""

import re
import unittest
from pathlib import Path

from sia import kickoff

ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / "AGENTS.md"
SENTENCE = "Read AGENTS.md first."
POINTS_AT = ("docs/agents/lessons.md", "CODING_STANDARDS.md")
REPO_PATH = re.compile(r"[\w./-]+\.md\b")
ORDER = {"number": 9, "title": "t", "body": "Fix it.", "labels": []}


def agents_text() -> str:
    return AGENTS.read_text(encoding="utf-8") if AGENTS.is_file() else ""


class AgentsFile(unittest.TestCase):
    def test_every_path_it_names_is_a_file(self):
        self.assertTrue(AGENTS.is_file(), "AGENTS.md is missing from the repository root")
        named = set(REPO_PATH.findall(agents_text()))
        self.assertLessEqual({*POINTS_AT, "GLOSSARY.md"}, named)
        for path in sorted(named):
            self.assertTrue((ROOT / path).is_file(), f"AGENTS.md names {path}, which is not a file in the repository")

    def test_the_file_the_builder_kickoff_names_points_at_the_lessons_and_the_standards(self):
        if SENTENCE not in kickoff.builder(ORDER):
            return
        fix = ("Restore AGENTS.md in the repository root with both pointers, or change the kickoff in "
               "sia/kickoff.py so it no longer sends the builder there.")
        self.assertTrue(AGENTS.is_file(), f"The builder kickoff says '{SENTENCE}' but AGENTS.md is missing. {fix}")
        for path in POINTS_AT:
            self.assertIn(path, agents_text(),
                          f"The builder kickoff says '{SENTENCE}' but AGENTS.md does not name {path}. {fix}")

    def test_it_stays_a_pointer(self):
        self.assertTrue(AGENTS.is_file(), "AGENTS.md is missing from the repository root")
        lines = agents_text().splitlines()
        self.assertLessEqual(len(lines), 15, "AGENTS.md is a pointer: put rules in docs/agents/lessons.md or "
                                             "CODING_STANDARDS.md, not here")


if __name__ == "__main__":
    unittest.main()
