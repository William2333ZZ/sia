"""第二轮带来源 Run 状态的盲做数据：必须与第一轮的数据逐条相同（题目和 truth_answer 不许改）。"""

import json
import unittest
from pathlib import Path

BENCH = Path(__file__).resolve().parent / "triage_bench"


def load(name):
    return json.loads((BENCH / name).read_text(encoding="utf-8"))


class Runstate2Data(unittest.TestCase):
    def setUp(self):
        self.new = load("questions-runstate-2.json")
        self.old = load("questions-runstate.json")

    def test_exactly_fourteen(self):
        self.assertEqual(len(self.new), 14)

    def test_state_fields_present(self):
        for i, case in enumerate(self.new, 1):
            self.assertTrue(case.get("source_run_status"), f"第 {i} 条没有 source_run_status")
            self.assertIn("blocked_by", case, f"第 {i} 条没有 blocked_by")
            self.assertIsInstance(case["blocked_by"], list, f"第 {i} 条 blocked_by 不是列表")

    def test_question_and_truth_unchanged(self):
        self.assertEqual(len(self.new), len(self.old))
        for i, (new, old) in enumerate(zip(self.new, self.old), 1):
            self.assertEqual(new["question"], old["question"], f"第 {i} 条 question 被改了")
            self.assertEqual(new["truth_answer"], old["truth_answer"], f"第 {i} 条 truth_answer 被改了")


if __name__ == "__main__":
    unittest.main()
