"""Order #1263: docs/target.md is in English; Chinese stays only in backticks."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "target.md"

CJK = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]")
FENCED = re.compile(r"```.*?```", re.DOTALL)
CODE_SPAN = re.compile(r"`[^`]*`", re.DOTALL)


def prose(text):
    """The document without fenced code blocks and inline code spans."""
    return CODE_SPAN.sub("", FENCED.sub("", text))


class TargetDocLanguage(unittest.TestCase):
    def test_chinese_appears_only_in_backticks(self):
        text = DOC.read_text(encoding="utf-8")
        outside = CJK.findall(prose(text))
        self.assertEqual(outside, [], f"Chinese outside backticks: {''.join(outside)}")

    def test_chinese_words_from_target_files_stay_in_backticks(self):
        text = DOC.read_text(encoding="utf-8")
        spans = " ".join(CODE_SPAN.findall(text))
        for word in ("改了什么", "跑了什么", "没跑什么", "退回几次",
                     "做了什么", "怎么试", "没做什么", "变更说明", "交付说明",
                     "基线", "换上后", "合并进项目后", "取自 #N", "没有就不用管"):
            self.assertIn(word, spans, word)

    def test_document_is_english(self):
        text = DOC.read_text(encoding="utf-8")
        body = prose(text)
        self.assertGreater(len(re.findall(r"[A-Za-z]{2,}", body)), 100)
        for heading in ("## Which description is used", "## Fields", "## Known gaps", "## Adding a description"):
            self.assertIn(heading, text)


if __name__ == "__main__":
    unittest.main()
