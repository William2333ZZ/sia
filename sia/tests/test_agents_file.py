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
BACKTICKS = re.compile(r"`+")
FILE_SUFFIX = re.compile(r"\.(md|py|json|toml|txt|yml|yaml|sh|cfg)$")
ORDER = {"number": 9, "title": "t", "body": "Fix it.", "labels": []}


def agents_text() -> str:
    return AGENTS.read_text(encoding="utf-8") if AGENTS.is_file() else ""


def named_paths(text: str) -> set:
    """The paths the text names, read line by line from the pieces between runs of backticks.

    A span with no white space is a path when it has a slash or ends in a FILE_SUFFIX: a dotted word such as e.g. is
    not a file. In prose, and in a span with white space (a command), only the words ending in .md are paths.
    On a line whose backtick runs pair up, the pieces at odd positions are the spans and the rest is prose. A stray
    backtick leaves an odd number of runs: then every piece may be a span, so the real span after it is not lost.
    Anything with :// is a web address, which a pointer file may link to, not a repository path.
    """
    names = set()
    for line in text.splitlines():
        pieces = BACKTICKS.split(line)
        stray = len(pieces) % 2 == 0
        for position, piece in enumerate(pieces):
            if (stray or position % 2) and not re.search(r"\s", piece):
                if "://" not in piece and ("/" in piece or FILE_SUFFIX.search(piece)):
                    names.add(piece)
            else:
                names.update(name for word in piece.split() if "://" not in word for name in MD_NAME.findall(word))
    return names


def in_repository(path: str) -> bool:
    """A relative path under the repository root: a directory when written with a trailing slash, else a file."""
    target = (ROOT / path).resolve()
    return (not Path(path).is_absolute() and target.is_relative_to(ROOT)
            and (target.is_dir() if path.endswith("/") else target.is_file()))


def missing_paths(text: str) -> list:
    """The paths the text names that the repository does not hold: absent, or outside the repository root."""
    return sorted(path for path in named_paths(text) if not in_repository(path))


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

    def test_a_path_outside_the_repository_is_reported_even_when_it_exists(self):
        self.assertTrue(Path("/etc/hosts").is_file(), "this test needs /etc/hosts on the machine")
        text = "See `/etc/hosts`, `/etc/`, `../`, `docs/../../` and `docs/../sia/kickoff.py`.\n"
        self.assertEqual(missing_paths(text), ["../", "/etc/", "/etc/hosts", "docs/../../"])
        self.assertEqual(missing_paths(f"See `{AGENTS}`."), [str(AGENTS)])

    def test_prose_between_two_spans_is_not_a_span(self):
        for text in ("Use `foo`/`bar`.", "Config is `yml`/`yaml`.", "Read `AGENTS.md`/`GLOSSARY.md` first.",
                     "`a`and/or`b`", "See `a`.md"):
            self.assertEqual(missing_paths(text), [], text)
        self.assertEqual(missing_paths("`x`,docs/nope.md"), ["docs/nope.md"])

    def test_a_md_name_inside_a_command_span_is_checked(self):
        self.assertEqual(missing_paths("Run `cat docs/nope.md`."), ["docs/nope.md"])
        self.assertEqual(missing_paths("Run `cat docs/agents/lessons.md`."), [])
        self.assertNotIn("cat", named_paths("Run `cat docs/nope.md`."))

    def test_double_backticks_and_a_stray_backtick_do_not_hide_a_span(self):
        self.assertEqual(missing_paths("See ``sia/nope.py``."), ["sia/nope.py"])
        self.assertEqual(missing_paths("A ` alone, then `sia/nope.py`."), ["sia/nope.py"])

    def test_a_dotted_word_is_a_path_only_with_a_file_suffix(self):
        self.assertEqual(missing_paths("Use `e.g.` or `v1.2` or `kickoff.builder`."), [])
        self.assertEqual(missing_paths("See `nope.py` and `nope.md`."), ["nope.md", "nope.py"])

    def test_a_web_address_in_backticks_or_bare_is_not_a_repository_path(self):
        text = "See `https://example.com/x.md` and https://example.com/y.md and `curl https://example.com/z.md`.\n"
        self.assertEqual(missing_paths(text), [])
        self.assertEqual(missing_paths(agents_text()), [])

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
