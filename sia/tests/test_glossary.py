"""The glossary: short, in today's words, with a table for the Chinese words still in use."""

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
# Chinese words the old glossary defined, or named in bold as names for a product word.
OLD_CHINESE_WORDS = (
    "智能体", "需求方", "成品", "验收", "自举", "种子", "自举阶段", "版本", "运行版本",
    "候选版本", "防砖化检查", "决定方", "动手方", "把关方", "内核变更申请", "受保护的内核",
    "长期目标", "考题", "出题方", "公开考题", "隐藏考题", "变更说明", "资源上限", "领域",
    "编排方案", "审查副本", "提问通道", "席位", "产线", "对象说明", "工位数", "尝试", "需求",
)
SCAN_DIRS = ("sia", "docs")


def text():
    return GLOSSARY.read_text(encoding="utf-8")


def entries():
    """Map each bold entry term to its definition text."""
    return dict(re.findall(r"^\*\*([^*\n]+)\*\*: ([^\n]+)$", text(), re.MULTILINE))


def page_part():
    """The part of the glossary between the product words and SIA's own change."""
    body = text()
    return body[body.index(PAGE_HEADING):body.index(CHANGE_HEADING)]


def table():
    """Map each Chinese word in the last table to its English word."""
    out = {}
    for line in text().splitlines():
        m = re.match(r"^\| ([^|]+?) \| ([^|]+?) \|$", line)
        if m and m.group(1) not in ("Chinese word", "---"):
            out[m.group(1).strip()] = m.group(2).strip()
    return out


def sentences(body):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", body.replace("\n", " ")) if s.strip()]


def chinese_in_use():
    """Every old Chinese word that appears in sia/ or docs/, outside GLOSSARY.md."""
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
            for word in OLD_CHINESE_WORDS:
                if word in body:
                    found.setdefault(word, []).append(path.relative_to(ROOT).as_posix())
    return found


class Glossary(unittest.TestCase):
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

    def test_chinese_words_in_use_are_in_the_table(self):
        listed = table()
        for word, places in chinese_in_use().items():
            self.assertIn(word, listed, f"{word} is still used in {places[:3]}, add it to the table")
        for word in listed:
            self.assertIn(word, OLD_CHINESE_WORDS, f"{word} was not a word of the old glossary")

    def test_unused_words_are_left_out(self):
        listed = table()
        for word in OLD_CHINESE_WORDS:
            if word not in chinese_in_use():
                self.assertNotIn(word, listed, f"{word} is no longer used, leave it out of the table")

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
