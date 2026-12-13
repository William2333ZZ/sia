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
MD_NAME = re.compile(r"[\w./-]+\.md\b")
BACKTICK_SPAN = re.compile(r"`([^`]*)`")
ORDER = {"number": 9, "title": "t", "body": "Fix it.", "labels": []}


def agents_text() -> str:
    return AGENTS.read_text(encoding="utf-8") if AGENTS.is_file() else ""


def named_paths(text: str) -> set:
    """A backtick span with no white space and a slash or a dot, or outside backticks a name ending in .md.

    Anything with :// is a web address, which a pointer file may link to, not a repository path.
    """
    spans = {span for span in BACKTICK_SPAN.findall(text) if not re.search(r"\s", span) and re.search(r"[/.]", span)}
    words = BACKTICK_SPAN.sub(" ", text).split()
    bare = {name for word in words if "://" not in word for name in MD_NAME.findall(word)}
    return {span for span in spans if "://" not in span} | bare


def missing_paths(text: str) -> list:
    """The repository paths the text names that do not exist: a directory when written with a trailing slash, else a file."""
    return sorted(path for path in named_paths(text)
                  if not ((ROOT / path).is_dir() if path.endswith("/") else (ROOT / path).is_file()))


class AgentsFile(unittest.TestCase):
    def test_every_path_it_names_is_a_file(self):
        self.assertTrue(AGENTS.is_file(), "AGENTS.md is missing from the repository root")
        self.assertLessEqual({*POINTS_AT, "GLOSSARY.md"}, named_paths(agents_text()))
        missing = missing_paths(agents_text())
        self.assertEqual(missing, [], f"AGENTS.md names {', '.join(missing)}, which the repository does not hold (a name "
                                      "ending in a slash has to be a directory, any other a file). Create what is "
                                      "missing or correct the path in AGENTS.md.")

    def test_a_missing_file_and_a_missing_directory_are_both_reported(self):
        text = agents_text() + "See `sia/nope.py` and `docs/nodir/`.\n"
        self.assertEqual(missing_paths(text), ["docs/nodir/", "sia/nope.py"])

    def test_a_web_address_is_not_a_repository_path(self):
        self.assertEqual(missing_paths(agents_text() + "See https://example.com/x.md\n"), [])

    def test_an_existing_file_an_existing_directory_and_a_command_are_not_reported(self):
        text = agents_text() + "See `sia/kickoff.py`, `docs/agents/` and run `python3 -m unittest`.\n"
        self.assertEqual(missing_paths(text), [])

    def test_a_trailing_slash_means_a_directory_and_no_slash_means_a_file(self):
        text = "See `docs/agents/lessons.md/` and `docs/agents`.\n"
        self.assertEqual(missing_paths(text), ["docs/agents", "docs/agents/lessons.md/"])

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
