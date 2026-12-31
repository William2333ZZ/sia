"""The docs lead where they say, and README.zh-CN.md says what README.md says.

A translation goes stale without anybody seeing it, because few people read both. No test can compare the prose, so a
sentence that says something else passes. This one compares what the two must share: the commands, the names in code
marks, the links and pictures in their order, the headings, list items and table rows in theirs, the cells of each row,
and the numbers in digits.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ENGLISH, CHINESE = "README.md", "README.zh-CN.md"
DOCS = (ENGLISH, CHINESE, "SECURITY.md", "CHANGELOG.md", "docs/operator-guide.md", "docs/build-your-own-line.md",
        "docs/developer-guide.md", "docs/adr/README.md")
FENCE = re.compile(r"^[ ]*```(\w*)\n(.*?)^[ ]*```$", re.M | re.S)
CODE = re.compile(r"`([^`\n]+)`")
LINK = re.compile(r"\]\(([^)\s]+)\)|^\[[^\]]+\]: (\S+)$|(?:src|srcset|href)=\"([^\"]+)\"", re.M)
REFERENCE = re.compile(r"\[[^\]\n]+\]\[([^\]\n]+)\]")
PART = re.compile(r"^ *(#+ |- |\d+\. |\|.*)", re.M)  # a heading, a list item or a table row
CELL_END = re.compile(r"(?<!\\)\|")  # \| is a sign in the text
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
PICTURE = re.compile(r"<picture>\s*<source media=\"\(prefers-color-scheme: dark\)\" srcset=\"([^\"]+)\">\s*"
                     r"<img src=\"([^\"]+)\" width=\"\d+\" alt=\"([^\"]+)\">\s*</picture>")


def read(rel: str) -> str:
    return (REPO / rel).read_text(encoding="utf-8")


def prose(text: str) -> str:
    return FENCE.sub("", text)


def links(text: str) -> list[str]:
    return ["".join(m) for m in LINK.findall(CODE.sub("", prose(text)))]


def anchors(text: str) -> set[str]:
    """The anchors GitHub gives a page's headings: lower case, no punctuation, a hyphen for each space."""
    titles = re.findall(r"^#+ (.+)$", prose(text), re.M)
    return {re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-") for title in titles}


def parts(text: str) -> list[str]:
    """The headings, list items and table rows in order: a row is its number of cells, the others their mark."""
    return [f"{len(CELL_END.findall(x)) - 1} cells" if x[0] == "|" else x for x in PART.findall(prose(text))]


def numbers(text: str) -> list[str]:
    """The numbers a reader sees, in order of size: a month's name counts as its number, an address does not count."""
    shown = re.sub(r"\]\([^)\s]+\)|^\[[^\]]+\]: \S+$|(?:src|srcset|href)=\"[^\"]+\"", "", prose(text), flags=re.M)
    for n, month in enumerate(MONTHS, 1):
        shown = re.sub(rf"\b{month}\b", str(n), shown)
    return sorted(re.findall(r"\d+(?:\.\d+)*", shown))


class TwoReadmes(unittest.TestCase):
    def setUp(self):
        self.en, self.zh = read(ENGLISH), read(CHINESE)

    def test_they_give_the_same_commands(self):
        self.assertTrue(FENCE.findall(self.en))
        self.assertEqual(FENCE.findall(self.en), FENCE.findall(self.zh))

    def test_they_name_the_same_things_in_code_marks(self):
        self.assertEqual(sorted(set(CODE.findall(prose(self.en)))), sorted(set(CODE.findall(prose(self.zh)))))

    def test_they_have_the_same_links_and_pictures_in_the_same_order(self):
        def shared(text):  # a page's own headings are in its own language, and each page links to the other
            return [x for x in links(text) if not x.startswith("#") and x not in (ENGLISH, CHINESE)]
        self.assertEqual(shared(self.en), shared(self.zh))
        self.assertIn(CHINESE, links(self.en))
        self.assertIn(ENGLISH, links(self.zh))

        self.assertEqual(REFERENCE.findall(self.en), REFERENCE.findall(self.zh))

    def test_they_have_the_same_parts_in_the_same_order(self):
        self.assertIn("3 cells", parts(self.en))
        self.assertEqual(parts(self.en), parts(self.zh))

    def test_they_give_the_same_numbers(self):
        self.assertIn("264", numbers(self.en))
        self.assertEqual(numbers(self.en), numbers(self.zh))

    def test_every_picture_is_light_and_dark_and_says_what_it_shows(self):
        for name, text in ((ENGLISH, self.en), (CHINESE, self.zh)):
            pictures = PICTURE.findall(text)
            self.assertEqual(len(pictures), text.count("<picture>"), f"{name}: a picture without a dark one or a text")
            self.assertEqual([dark for dark, _, _ in pictures],
                             [light.replace("-light.", "-dark.") for _, light, _ in pictures], name)
            self.assertEqual({x for dark, light, _ in pictures for x in (dark, light)},
                             {p.relative_to(REPO).as_posix() for p in (REPO / "docs/assets").glob("[!.]*")} - {"docs/assets/app.png"},
                             name)  # that one is the icon of `sia open --app`


class Links(unittest.TestCase):
    def test_every_link_inside_the_repository_leads_somewhere(self):
        broken = []
        for doc in DOCS:
            for link in links(read(doc)):
                if re.match(r"[a-z]+:", link):
                    continue
                path, _, anchor = link.partition("#")
                target = ((REPO / doc).parent / path).resolve() if path else REPO / doc
                if not target.exists() or (anchor and anchor not in anchors(target.read_text(encoding="utf-8"))):
                    broken.append(f"{doc}: {link}")
        self.assertEqual(broken, [])

    def test_the_form_that_a_page_asks_for_is_there(self):
        asked = {link.partition("?template=")[2] for doc in DOCS for link in links(read(doc)) if "/issues/new?" in link}
        self.assertEqual(asked, {p.name for p in (REPO / ".github/ISSUE_TEMPLATE").iterdir()})

    def test_every_named_link_has_its_address_and_every_address_is_used(self):
        for doc in DOCS:
            text = CODE.sub("", prose(read(doc)))
            self.assertEqual(sorted(set(REFERENCE.findall(text))),
                             sorted(re.findall(r"^\[([^\]]+)\]: \S+$", text, re.M)), doc)


if __name__ == "__main__":
    unittest.main()
