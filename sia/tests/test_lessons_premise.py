"""教训第 3 条的边界和动手方提示词里的“基线实际是”（工作项 #515）。"""
import re
import unittest
from pathlib import Path

from sia import workflow

ROOT = Path(__file__).resolve().parents[2]


class LessonsPremise(unittest.TestCase):
    def test_lesson_3_has_the_boundary(self):
        text = (ROOT / "docs/agents/lessons.md").read_text(encoding="utf-8")
        m = re.search(r"^3\..*?(?=^4\.)", text, re.S | re.M)
        self.assertIsNotNone(m)
        for word in ("#41", "#259", "先问", "基线实际是"):
            self.assertIn(word, m.group(0))

    def test_role_briefs(self):
        self.assertIn("基线实际是", workflow.ROLE_BRIEF[workflow.IMPLEMENTER])
        self.assertNotIn("基线实际是", workflow.ROLE_BRIEF[workflow.REVIEWER])


if __name__ == "__main__":
    unittest.main()
