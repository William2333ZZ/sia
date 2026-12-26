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
FILE_SUFFIX = re.compile(r"\.(md|py|json|toml|txt|yml|yaml|sh|cfg|html|css|js|ts|ini|lock|rs|go)$", re.IGNORECASE)
ORDER = {"number": 9, "title": "t", "body": "Fix it.", "labels": []}


def agents_text() -> str:
    return AGENTS.read_text(encoding="utf-8") if AGENTS.is_file() else ""


def is_path(word: str) -> bool:
    """A word with a slash, or one ending in a FILE_SUFFIX whatever its case. A web address (://) is neither."""
    return "://" not in word and ("/" in word or FILE_SUFFIX.search(word) is not None)


def line_pieces(line: str) -> list:
    """The line cut at its backtick runs into (piece, is a span) pairs, in order.

    Runs pair as Markdown pairs them: a span opens with a run of n backticks and closes at the next run of exactly n,
    so a shorter or longer run in between belongs to the span. A run with no partner is a stray backtick, and which
    runs the writer meant to pair cannot be known. On such a line a piece is a span only when it stands between two
    runs, has no white space, has a letter or a digit and is a path; the first and the last piece are prose.
    """
    runs = list(BACKTICKS.finditer(line))
    pieces, at, opening = [], 0, 0
    while opening < len(runs):
        length = len(runs[opening].group())
        closing = next((i for i in range(opening + 1, len(runs)) if len(runs[i].group()) == length), None)
        if closing is None:
            cut = BACKTICKS.split(line)
            return [(piece, 0 < position < len(cut) - 1 and not re.search(r"\s", piece)
                     and re.search(r"[^\W_]", piece) is not None and is_path(piece))
                    for position, piece in enumerate(cut)]
        pieces += [(line[at:runs[opening].start()], False), (line[runs[opening].end():runs[closing].start()], True)]
        at, opening = runs[closing].end(), closing + 1
    return pieces + [(line[at:], False)]


def named_paths(text: str) -> set:
    """The paths the text names, read line by line from the pieces line_pieces cuts.

    A span is read without the spaces and backticks around its inside, so the form that shows literal backticks
    (`` `path` ``) names the path. With no white space left it is a path when is_path says so: a dotted word such as
    e.g. or v1.2 is not a file. In prose, and in a span with white space (a command), only the words ending in .md
    are paths.
    """
    names = set()
    for line in text.splitlines():
        for piece, is_span in line_pieces(line):
            inside = piece.strip(" `") if is_span else ""
            if inside and not re.search(r"\s", inside):
                if is_path(inside):
                    names.add(inside)
            else:
                words = piece.replace("`", " ").split()
                names.update(name for word in words if "://" not in word for name in MD_NAME.findall(word))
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
                                      "missing or correct the path in AGENTS.md. Backticks are paired as Markdown "
                                      "pairs them (a run of n closes at the next run of n); if a name here is not "
                                      "one you wrote, pair the stray backtick on its line.")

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
        self.assertTrue(Path("/usr/bin/env").is_file(), "this test needs /usr/bin/env on the machine")
        text = "See `/usr/bin/env`, `/usr/`, `../`, `docs/../../` and `docs/../sia/kickoff.py`.\n"
        self.assertEqual(missing_paths(text), ["../", "/usr/", "/usr/bin/env", "docs/../../"])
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

    def test_prose_on_a_line_with_a_stray_backtick_is_not_a_path(self):
        self.assertEqual(missing_paths("`a`/`b` and a stray `"), [])
        self.assertEqual(missing_paths("It's ` then `foo`/x"), [])

    def test_a_md_name_before_a_stray_backtick_is_checked(self):
        self.assertEqual(missing_paths("nope.md,`"), ["nope.md"])

    def test_a_path_shown_with_literal_backticks_is_checked(self):
        self.assertEqual(missing_paths("`` `sia/nope.py` ``"), ["sia/nope.py"])
        self.assertEqual(missing_paths("`` `sia/kickoff.py` ``"), [])

    def test_a_file_suffix_is_matched_without_case(self):
        self.assertEqual(missing_paths("`nope.rs`"), ["nope.rs"])
        self.assertEqual(missing_paths("`nope.html`"), ["nope.html"])
        self.assertEqual(missing_paths("`a.PY`"), ["a.PY"])
        self.assertEqual(missing_paths("`NOPE.MD`"), ["NOPE.MD"])

    def test_what_the_pairing_rule_leaves_as_it_was(self):
        self.assertEqual(missing_paths("A ` alone, then `sia/nope.py`."), ["sia/nope.py"])
        self.assertEqual(missing_paths("`e.g.` `v1.2` `kickoff.builder` `E.G.`"), [])
        self.assertEqual(missing_paths("``sia/nope.py`` and `docs/nodir/`"), ["docs/nodir/", "sia/nope.py"])
        self.assertEqual(missing_paths(agents_text()), [])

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
