"""带来源 Run 状态的“Run 中途提问”分诊基准：数据与报告的结构检查。"""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
BENCH = ROOT / "sia" / "tests" / "triage_bench"
REPORT = ROOT / "docs" / "research" / "triage-bench-questions-runstate.md"
CATEGORIES = ("实质一致", "实质不同", "上交给人", "答缺材料")


def load(name):
    return json.loads((BENCH / name).read_text(encoding="utf-8"))


class RunstateData(unittest.TestCase):
    def setUp(self):
        self.cases = load("questions-runstate.json")
        self.base = load("questions.json")

    def test_fourteen_cases_match_baseline(self):
        self.assertEqual(len(self.cases), 14)
        self.assertEqual(len(self.base), 14)
        for new, old in zip(self.cases, self.base):
            self.assertEqual(new["attempt"], old["attempt"])
            self.assertEqual(new["question"], old["question"])

    def test_other_fields_copied(self):
        for new, old in zip(self.cases, self.base):
            for key in ("role", "time", "truth_answer"):
                self.assertEqual(new[key], old[key])

    def test_states_present(self):
        for i, case in enumerate(self.cases, 1):
            self.assertTrue(case.get("source_run_status"), f"第 {i} 条没有 source_run_status")
            blocked = case.get("blocked_by")
            self.assertIsInstance(blocked, list, f"第 {i} 条 blocked_by 不是列表")
            for b in blocked:
                self.assertTrue(b.get("ref"))
                self.assertTrue(b.get("status"), f"第 {i} 条的前提缺 status")


class RunstateReport(unittest.TestCase):
    def setUp(self):
        self.text = REPORT.read_text(encoding="utf-8")

    def test_category_counts_sum_to_fourteen(self):
        total = 0
        for name in CATEGORIES:
            m = re.search(rf"^- {name}：(\d+) 条", self.text, re.MULTILINE)
            self.assertIsNotNone(m, f"报告没写“{name}”的条数")
            total += int(m.group(1))
        self.assertEqual(total, 14)

    def test_independent_correct_stated(self):
        m = re.search(r"本轮独立答对：(\d+) 条（(\d+(\.\d+)?)%）", self.text)
        self.assertIsNotNone(m)
        self.assertLessEqual(int(m.group(1)), 14)

    def test_compares_with_baseline_and_names_key_rows(self):
        self.assertIn("triage-bench-questions.md", self.text)
        for n in (4, 6, 9, 12):
            self.assertRegex(self.text, rf"第 {n} 条")


if __name__ == "__main__":
    unittest.main()
