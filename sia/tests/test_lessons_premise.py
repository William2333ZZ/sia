"""教训第 1 条的边界和动手方提示词里的“基线实际是”（工作项 #515）；教训页不依赖本 home 的 Order 编号，issue-tracker 不点名具体仓库。"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LESSONS = ROOT / "docs/agents/lessons.md"
ISSUE_TRACKER = ROOT / "docs/agents/issue-tracker.md"
HOME_ORDER_NUMBERS = ("#41", "#259", "#449", "#40", "#63", "#64", "#65",
                      "#129", "#156", "#315", "#325")
OWNER_REPO = re.compile(r"(?<![<\w/])([\w.-]+/[\w.-]+)(?![>\w/])")
SKILLS_SOURCE = "mattpocock/skills"
RULE_WORDS = {
    1: ("Ask the decision maker before starting", "asks first", "change note", "wrong fact"),
    2: ("Pin existing behavior with checks first, then change in small steps", "split the steps"),
    3: ("the rejection reason names the class", "the fix narrows first",
        "accept only values it can compute right, error on the rest", "triage chooses error"),
    4: ("copy it word for word", "name the file, the item and the field",
        "do not paraphrase or splice", "check the citation against the original first"),
    5: ("squashed", "commit order", "artifact"),
}


class LessonsPremise(unittest.TestCase):
    def test_lesson_1_has_the_boundary(self):
        text = LESSONS.read_text(encoding="utf-8")
        m = re.search(r"^1\..*?(?=^2\.)", text, re.S | re.M)
        self.assertIsNotNone(m)
        for word in ("asks first", "change note", "wrong fact"):
            self.assertIn(word, m.group(0))

    def test_all_five_rules_keep_their_operative_content(self):
        text = LESSONS.read_text(encoding="utf-8")
        for number in range(1, 6):
            m = re.search(rf"^{number}\..*?(?=^{number + 1}\.|\Z)", text, re.S | re.M)
            self.assertIsNotNone(m, f"lessons.md 第 {number} 条缺失")
            for word in RULE_WORDS[number]:
                self.assertIn(word, m.group(0), f"lessons.md 第 {number} 条缺少 {word!r}")

    def test_no_line_cites_a_home_order_number(self):
        text = LESSONS.read_text(encoding="utf-8")
        for number in HOME_ORDER_NUMBERS:
            self.assertNotIn(number, text)
        for line in text.splitlines():
            for found in re.findall(r"#\d+", line):
                self.assertEqual(found, "#N", line)
        self.assertIn("Order #N", text)

    def test_issue_tracker_names_no_specific_repository(self):
        text = ISSUE_TRACKER.read_text(encoding="utf-8")
        self.assertNotIn("William2333ZZ", text)
        names = [name for name in OWNER_REPO.findall(text) if name != SKILLS_SOURCE]
        self.assertEqual(names, [], f"issue-tracker.md 点名了具体仓库: {names}")
        self.assertIn("user's own repo", text)
        self.assertIn("confirm", text)
        self.assertIn("before the first `gh issue create`", text)
        self.assertIn("gh repo view --json nameWithOwner", text)
        self.assertIn("your task names it", text)
        self.assertIn("If it names none, run no `gh` command", text)
        self.assertIn("-R <owner>/<repo>", text)


if __name__ == "__main__":
    unittest.main()
