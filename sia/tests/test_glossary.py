"""Glossary contract: the English glossary lists every legacy term still used in the repository.

The old Chinese term spellings are test fixtures kept for backward compatibility;
the glossary itself holds English prose and the English meanings of those terms.
"""

from pathlib import Path
import re
import unittest

from sia.tests.test_kernel_doc_citations import kernel_owned

ROOT = Path(__file__).resolve().parents[2]
GLOSSARY = ROOT / "GLOSSARY.md"

PRODUCT_WORDS = (
    "Order", "Line", "Station", "Workflow", "Run", "Deliverable", "Kernel", "Agency",
    "seat", "Capacity", "Requester", "Line designer", "decision maker",
)
CHANGE_WORDS = (
    "version", "candidate", "the check before the swap", "change note", "review copy",
    "follow-up", "triage",
)
PAGE_WORDS = {
    "issue": "An Order.",
    "project": "An Agency.",
    "suggestion": "An Order that waits for a yes.",
    "up next": "An Order that has its yes and has not started yet.",
    "SIA itself": "The Agency that changes SIA.",
}
PAGE_SENTENCE = 'When SIA writes a sentence for somebody who reads the page, it says "issue".'
PAGE_HEADING = "## Words of SIA's page"
CHANGE_HEADING = "## Words of SIA's own change"
EARLIER_HEADING = "## Words from earlier Chinese pages"
SCAN_DIRS = ("sia", "docs")

# Legacy Chinese spellings (test fixtures) mapped to their English term of today.
OLD_CHINESE_MEANINGS = {
    "智能体": "Program",
    "需求方": "Requester",
    "成品": "Deliverable",
    "验收": "acceptance",
    "自举": "bootstrap",
    "种子": "seed",
    "自举阶段": "bootstrap stage",
    "版本": "version",
    "运行版本": "running version",
    "候选版本": "candidate",
    "防砖化检查": "the check before the swap",
    "决定方": "decision maker",
    "动手方": "implementer",
    "把关方": "reviewer",
    "内核变更申请": "Kernel change request",
    "受保护的内核": "Kernel",
    "长期目标": "long-term goal",
    "考题": "benchmark question",
    "出题方": "benchmark author",
    "公开考题": "public benchmark question",
    "隐藏考题": "hidden benchmark question",
    "变更说明": "change note",
    "资源上限": "limit",
    "领域": "domain",
    "编排方案": "orchestration",
    "审查副本": "review copy",
    "提问通道": "question channel",
    "席位": "seat",
    "产线": "Line",
    "对象说明": "target description",
    "工位数": "number of seats",
    "尝试": "Run",
    "需求": "Order",
}


def text():
    return GLOSSARY.read_text(encoding="utf-8")


def entries():
    """Map each bold entry term to its definition text."""
    return dict(re.findall(r"^\*\*([^*\n]+)\*\*: ([^\n]+)$", text(), re.MULTILINE))


def page_part():
    """The part of the glossary between the product words and SIA's own change."""
    body = text()
    return body[body.index(PAGE_HEADING):body.index(CHANGE_HEADING)]


def earlier_part():
    """The final part of the glossary about terms from earlier Chinese pages."""
    return text()[text().index(EARLIER_HEADING):]


def earlier_meanings():
    """The English meanings listed for the earlier terms still in use."""
    body = earlier_part()
    tail = body.split(EARLIER_MARKER, 1)[1].split("\n", 1)[0].rstrip(".")
    return [part.strip() for part in tail.split(";") if part.strip()]


EARLIER_MARKER = "The English names of the earlier words still in use are: "


def chinese_in_use():
    """Every legacy Chinese word that appears in sia/ or docs/, outside GLOSSARY.md."""
    found = {}
    for folder in SCAN_DIRS:
        for path in (ROOT / folder).rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path == Path(__file__).resolve():
                continue
            if kernel_owned(path.relative_to(ROOT).as_posix()):
                continue
            try:
                body = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for word in OLD_CHINESE_MEANINGS:
                if word in body:
                    found.setdefault(word, []).append(path.relative_to(ROOT).as_posix())
    return found


def sentences(body):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", body.replace("\n", " ")) if s.strip()]


class Glossary(unittest.TestCase):
    def test_has_no_chinese(self):
        from sia.han import CJK
        self.assertEqual(CJK.findall(text()), [], "GLOSSARY.md still has Chinese")

    def test_at_most_70_lines_of_text(self):
        lines = [line for line in text().splitlines() if line.strip()]
        self.assertLessEqual(len(lines), 70)

    def test_blank_lines_around_headings_and_entries(self):
        lines = text().splitlines()
        for i, line in enumerate(lines):
            where = f"line {i + 1}: {line}"
            if line.startswith("#"):
                if i > 0:
                    self.assertEqual(lines[i - 1], "", f"no empty line before heading at {where}")
                self.assertTrue(i + 1 < len(lines) and lines[i + 1] == "", f"no empty line after heading at {where}")
            if line.startswith("**"):
                self.assertGreater(i, 0, f"entry on first line at {where}")
                self.assertEqual(lines[i - 1], "", f"no empty line before entry at {where}")

    def test_agent_only_in_file_and_setting_names(self):
        for line in text().splitlines():
            pieces = line.split("`")
            for i, piece in enumerate(pieces):
                if i % 2 == 0:
                    self.assertNotRegex(piece, r"(?i)agent", f"prose names an agent: {line}")
                else:
                    self.assertRegex(piece, r"[/.]", f"code span with agent is not a path: {piece}")

    def test_every_product_word_has_an_entry(self):
        found = entries()
        for word in PRODUCT_WORDS + CHANGE_WORDS + ("Program",):
            self.assertIn(word, found, f"missing entry: {word}")
        self.assertNotIn("Agent", found)

    def test_no_sentence_word_for_word(self):
        seen = {}
        for term, body in entries().items():
            for sentence in sentences(body):
                self.assertNotIn(sentence, seen, f"{term} repeats the sentence of {seen.get(sentence)}")
                seen[sentence] = term

    def test_program_entry_and_settings_names(self):
        found = entries()
        self.assertIn("power supply", found["Program"])
        self.assertIn("Implementer and reviewer are the names in the settings", text())

    def test_every_legacy_term_still_used_maps_to_its_english_meaning(self):
        listed = earlier_meanings()
        for word, places in chinese_in_use().items():
            meaning = OLD_CHINESE_MEANINGS[word]
            self.assertIn(meaning, listed,
                          f"legacy term {word} is still used in {places[:3]}; add its meaning {meaning!r} to the glossary")

    def test_legacy_terms_no_longer_used_are_left_out(self):
        listed = earlier_meanings()
        in_use = chinese_in_use()
        for word, meaning in OLD_CHINESE_MEANINGS.items():
            if word not in in_use:
                self.assertNotIn(meaning, listed, f"{word} is no longer used, leave {meaning!r} out")

    def test_earlier_meanings_are_known_and_unique(self):
        listed = earlier_meanings()
        self.assertTrue(listed)
        self.assertEqual(len(listed), len(set(listed)), "duplicate earlier meaning in the glossary")
        known = set(OLD_CHINESE_MEANINGS.values())
        for meaning in listed:
            self.assertIn(meaning, known, f"{meaning!r} is not the meaning of any legacy term")
        self.assertIn(EARLIER_HEADING, text())
        self.assertGreater(text().index(EARLIER_HEADING), text().index(CHANGE_HEADING))

    def test_page_words_are_in_their_own_part_between_product_and_change_words(self):
        body = text()
        product = body.index("## Words of the product")
        page = body.index(PAGE_HEADING)
        change = body.index(CHANGE_HEADING)
        self.assertLess(product, page)
        self.assertLess(page, change)
        part = page_part()
        found = dict(re.findall(r"^\*\*([^*\n]+)\*\*: ([^\n]+)$", part, re.MULTILINE))
        for word, meaning in PAGE_WORDS.items():
            self.assertEqual(found.get(word), meaning, f"missing page word or meaning: {word}")
        self.assertIn(PAGE_SENTENCE, part)

    def test_no_count_of_seats(self):
        self.assertNotRegex(text(), r"\d", "the glossary gives a number a setting can change")


if __name__ == "__main__":
    unittest.main()
