"""Order #1254: docs/order-format.md is in English; Chinese stays only in backticks."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "order-format.md"

CJK = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
FENCED = re.compile(r"```.*?```", re.DOTALL)
CODE_SPAN = re.compile(r"`[^`]*`", re.DOTALL)


def prose(text):
    """The document without fenced code blocks and inline code spans."""
    return CODE_SPAN.sub("", FENCED.sub("", text))


class OrderFormatDocLanguage(unittest.TestCase):
    def test_chinese_appears_only_in_backticks(self):
        text = DOC.read_text(encoding="utf-8")
        outside = CJK.findall(prose(text))
        self.assertEqual(outside, [], f"Chinese outside backticks: {''.join(outside)}")

    def test_chinese_form_signs_stay_in_backticks(self):
        text = DOC.read_text(encoding="utf-8")
        spans = " ".join(CODE_SPAN.findall(text))
        for sign in ("第N节第M条", "附录第M条", "作废"):
            self.assertIn(sign, spans, sign)

    def test_document_is_english(self):
        text = DOC.read_text(encoding="utf-8")
        body = prose(text)
        self.assertGreater(len(re.findall(r"[A-Za-z]{2,}", body)), 100)
        for heading in ("## Fields", "### `title` and `why` examples", "## Dispatch check"):
            self.assertIn(heading, text)


if __name__ == "__main__":
    unittest.main()
