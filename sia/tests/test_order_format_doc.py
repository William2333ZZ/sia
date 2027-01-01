"""Order #1254: docs/order-format.md is in English; Chinese stays only in backticks."""

import re
import unittest
from pathlib import Path

from sia.han import CJK

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "order-format.md"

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

    def test_form_signs_stay_in_backticks(self):
        text = DOC.read_text(encoding="utf-8")
        spans = " ".join(CODE_SPAN.findall(text))
        for sign in ("goal.md section N item M", "goal.md appendix item M", "作废"):
            self.assertIn(sign, spans, sign)

    def test_document_is_english(self):
        text = DOC.read_text(encoding="utf-8")
        body = prose(text)
        self.assertGreater(len(re.findall(r"[A-Za-z]{2,}", body)), 100)
        for heading in ("## Fields", "### `title` and `why` examples", "## Dispatch check"):
            self.assertIn(heading, text)

    def test_placeholder_examples_are_rejected_by_judge(self):
        import copy
        from sia import order
        from sia.tests.test_order import GOOD, LINES
        text = DOC.read_text(encoding="utf-8")
        rows = [line for line in text.splitlines()
                if line.startswith("| `placeholder_reference` |")]
        self.assertEqual(len(rows), 1, "placeholder_reference row missing from docs/order-format.md")
        example_part = rows[0].split("it looks like a placeholder", 1)
        self.assertEqual(len(example_part), 2, "placeholder examples wording changed; sync this test")
        examples = re.findall(r"`([^`]+)`", example_part[1])
        self.assertTrue(examples, "no placeholder examples on the placeholder_reference row")
        for content in examples:
            draft = copy.deepcopy(GOOD)
            draft["references"] = [{"ref": "#10", "content": content}]
            codes = order.judge(draft, LINES).codes()
            self.assertIn(order.PLACEHOLDER_REFERENCE, codes,
                          f"documented placeholder accepted: {content!r}")

    def test_unobservable_acceptance_example_is_not_thin(self):
        import copy
        from sia import order
        from sia.tests.test_order import GOOD, LINES
        text = DOC.read_text(encoding="utf-8")
        match = re.search(r"a condition like `([^`]+)` is long enough", text)
        self.assertIsNotNone(match, "unobservable acceptance example changed; sync this test")
        draft = copy.deepcopy(GOOD)
        draft["acceptance"] = [match.group(1)]
        self.assertNotIn(order.THIN_ACCEPTANCE, order.judge(draft, LINES).codes(),
                         f"documented long-enough example is thin: {match.group(1)!r}")


if __name__ == "__main__":
    unittest.main()
