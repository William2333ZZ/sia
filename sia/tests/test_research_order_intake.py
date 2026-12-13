"""检查 #175 研究记录的交付结构、案例出处及后续单依赖。"""

import re
import unittest
from pathlib import Path


DOC = Path(__file__).resolve().parents[2] / "docs/research/order-intake.md"


class OrderIntakeResearch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sections = re.split(r"^## ", DOC.read_text(encoding="utf-8"), flags=re.M)[1:]

    def test_five_questions_and_three_traceable_examples(self):
        self.assertEqual([section.split(".", 1)[0] for section in self.sections], list("12345"))
        cases = re.split(r"^### ", self.sections[1], flags=re.M)[1:]
        self.assertEqual(len(cases), 3)
        issue_numbers = set()
        for case in cases:
            issue = re.match(r"#(\d+) ", case)
            self.assertIsNotNone(issue, "例子标题要标出真实工作项编号")
            issue_numbers.add(issue[1])
            source = re.search(r"\]\(([^)]+\.(?:md|json))\)", case)
            self.assertIsNotNone(source, "each example links to its source material in the repository")
            material = (DOC.parent / source[1]).read_text(encoding="utf-8")
            named_after_issue = Path(source[1]).name.startswith(issue[1] + "-")
            self.assertTrue(named_after_issue or re.search(rf"#{issue[1]}\b", material),
                            f"{source[1]} is not about #{issue[1]}: neither its name nor its text carries the number")
            self.assertGreaterEqual(len(re.findall(r"^- .*？$", case, flags=re.M)), 2)
        self.assertEqual(len(issue_numbers), 3)

    def test_single_followup_with_owned_steps_in_dependency_order(self):
        followup = self.sections[4]
        self.assertEqual(len(re.findall(r"^### ", followup, flags=re.M)), 1)
        rows = re.findall(r"^\| (\d+) \| (SIA 自己|内核) \| ([^|]+) \|", followup, flags=re.M)
        self.assertEqual({owner for _, owner, _ in rows}, {"SIA 自己", "内核"})
        for expected, (step, _, dependency) in enumerate(rows, 1):
            self.assertEqual(int(step), expected)
            if expected > 1:
                sources = re.findall(r"\d+", dependency)
                self.assertTrue(sources, f"步骤 {step} 缺少依赖")
                self.assertTrue(all(0 < int(source) < expected for source in sources))
