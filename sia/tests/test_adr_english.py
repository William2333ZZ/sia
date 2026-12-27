"""Order #1269: ADR-1001 to ADR-1005 are in English; Chinese stays only in backticks."""

import re
import unittest
from pathlib import Path

from sia.han import CJK

ROOT = Path(__file__).resolve().parents[2]
ADR_DIR = ROOT / "docs" / "adr"
RECORDS = ("1001-wrapup-and-gate-params-are-line-data.md",
           "1002-station-requirements-two-layers.md",
           "1003-line-roles-wired-and-deliverable-is-the-tail-artifact.md",
           "1004-bootstrap-check-file-key-and-path-rule.md",
           "1005-pstack-in-default-line.md")

FENCED = re.compile(r"```.*?```", re.DOTALL)
CODE_SPAN = re.compile(r"`[^`]*`", re.DOTALL)


def prose(text):
    """The document without fenced code blocks and inline code spans."""
    return CODE_SPAN.sub("", FENCED.sub("", text))


class AdrLanguage(unittest.TestCase):
    def test_all_five_records_exist_with_their_numbers(self):
        for name in RECORDS:
            self.assertTrue((ADR_DIR / name).is_file(), name)

    def test_chinese_appears_only_in_backticks(self):
        for name in RECORDS:
            with self.subTest(record=name):
                text = (ADR_DIR / name).read_text(encoding="utf-8")
                outside = CJK.findall(prose(text))
                self.assertEqual(outside, [], f"{name} has Chinese outside backticks: {''.join(outside)}")

    def test_han_in_supplementary_planes_and_later_extensions_is_caught(self):
        for char in ("\U00020000", "\U0002ebf0", "\U0002ee5d", "\U0002fff0", "\U000323b0", "\U0003347f"):
            with self.subTest(char=hex(ord(char))):
                sample = f"This sentence contains {char} outside backticks."
                self.assertEqual(CJK.findall(prose(sample)), [char])
                self.assertEqual(CJK.findall(prose(f"`{char}`")), [])

    def test_each_record_is_english_prose(self):
        for name in RECORDS:
            with self.subTest(record=name):
                text = (ADR_DIR / name).read_text(encoding="utf-8")
                body = prose(text)
                self.assertGreater(len(re.findall(r"[A-Za-z]{2,}", body)), 100, name)
                self.assertIn("## Decision", text, name)

    def test_the_orders_words_that_stay_in_backticks_are_kept(self):
        text = (ADR_DIR / "1005-pstack-in-default-line.md").read_text(encoding="utf-8")
        spans = " ".join(CODE_SPAN.findall(text))
        for word in ("类型：修毛病", "Type: fix", "bug"):
            self.assertIn(word, spans, word)


if __name__ == "__main__":
    unittest.main()
