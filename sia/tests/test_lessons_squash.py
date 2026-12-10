"""教训第 8 条：提交会被压成一个，过程证据要放在产物里（工作项 #534）。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class LessonsSquash(unittest.TestCase):
    def test_lesson_8_states_squash_and_artifact_evidence(self):
        text = (ROOT / "docs/agents/lessons.md").read_text(encoding="utf-8")
        m = re.search(r"^8\..*?(?=^9\.|\Z)", text, re.S | re.M)
        self.assertIsNotNone(m, "lessons.md 里没有以 8. 开头的条目")
        for word in ("#325", "压成一个", "提交顺序", "产物"):
            self.assertIn(word, m.group(0))


if __name__ == "__main__":
    unittest.main()
