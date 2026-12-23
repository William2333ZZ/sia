"""把关方的规则：验收条件用现有操作做不到时，第一次审查就写明并建议 amend（#146 第 2 条）。
这条只写在把关方的 prompt 里，动手方的 prompt 里没有。
"""

import json
import re
import unittest
from pathlib import Path

from sia import workflow

KEYS = ("先核对", "amend", "第一次审查")


def prompts():
    path = Path(workflow.__file__).parent / "definitions" / "default.roles.json"
    roles = json.loads(path.read_text(encoding="utf-8"))["roles"]
    return {r["name"]: r["prompt"] for r in roles}


def matching_sentences(prompt):
    parts = re.split(r"[。\n]", prompt)
    return [p for p in parts if all(k in p for k in KEYS)]


class ReviewerUnreachableCriterionTest(unittest.TestCase):
    def test_reviewer_has_the_rule_exactly_once(self):
        self.assertEqual(len(matching_sentences(prompts()["reviewer"])), 1)

    def test_rule_names_the_first_review_and_unreachable_criterion(self):
        sentence = matching_sentences(prompts()["reviewer"])[0]
        self.assertIn("用现有操作做不到", sentence)
        self.assertIn("判 fail", sentence)

    def test_implementer_does_not_have_the_rule(self):
        self.assertEqual(matching_sentences(prompts()["implementer"]), [])


if __name__ == "__main__":
    unittest.main()
