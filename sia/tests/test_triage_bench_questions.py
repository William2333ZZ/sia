"""分诊基准“Run 中途的提问”：questions.json 能读、条数对、报告汇总数与逐条表自洽。"""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "sia" / "tests" / "triage_bench" / "questions.json"
DOC = (ROOT / "docs" / "research" / "triage-bench-questions.md").read_text(encoding="utf-8")

KINDS = ["实质一致", "实质不同", "上交给人", "答缺材料"]
EXPECTED_COUNT = 14


def table_rows():
    table = DOC.partition("## 逐条")[2].partition("### 实质不同")[0]
    out = []
    for ln in table.splitlines():
        m = re.match(r"\| (\d+) \|", ln)
        if m:
            cells = [c.strip() for c in ln.strip().strip("|").split(" | ")]
            assert len(cells) == 6, ln
            out.append({"n": int(m.group(1)), "attempt": cells[1], "role": cells[2], "kind": cells[5]})
    return out


class QuestionsData(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(DATA.read_text(encoding="utf-8"))

    def test_count(self):
        self.assertEqual(len(self.data), EXPECTED_COUNT)

    def test_fields(self):
        for q in self.data:
            self.assertEqual(set(q), {"attempt", "role", "time", "question", "truth_answer"})
            self.assertTrue(q["question"])
            self.assertIn(q["role"], {"implementer", "reviewer"})
        self.assertEqual(len([q for q in self.data if not q["truth_answer"]]), 1)


class ReportConsistent(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(DATA.read_text(encoding="utf-8"))
        self.rows = table_rows()

    def test_one_row_per_question_in_order(self):
        self.assertEqual([r["n"] for r in self.rows], list(range(1, len(self.data) + 1)))
        for r, q in zip(self.rows, self.data):
            self.assertEqual((r["attempt"], r["role"]), (q["attempt"], q["role"]))

    def test_every_row_has_a_known_kind(self):
        for r in self.rows:
            self.assertIn(r["kind"], KINDS)

    def test_summary_counts_match_table(self):
        section = DOC.partition("## 各类条数")[2].partition("\n## ")[0]
        total = 0
        for kind in KINDS:
            m = re.search(rf"- {kind}：(\d+) 条（第 ([\d、]+) 条）", section)
            self.assertTrue(m, kind)
            ids = [int(x) for x in m.group(2).split("、")]
            self.assertEqual(int(m.group(1)), len(ids))
            self.assertEqual(ids, [r["n"] for r in self.rows if r["kind"] == kind], kind)
            total += int(m.group(1))
        m = re.search(r"- 合计：(\d+) 条", section)
        self.assertEqual(int(m.group(1)), total)
        self.assertEqual(total, len(self.data))

    def test_each_different_row_is_explained(self):
        section = DOC.partition("### 实质不同：差在哪")[2].partition("\n## ")[0]
        for r in self.rows:
            if r["kind"] == "实质不同":
                self.assertIn(f"**第 {r['n']} 条**", section)

    def test_row_10_is_substantively_different_and_conclusion_follows(self):
        kinds = {r["n"]: r["kind"] for r in self.rows}
        self.assertEqual(kinds[10], "实质不同")
        self.assertEqual(kinds[13], "实质一致")
        conclusion = DOC.partition("## 结论")[2]
        self.assertIn("独立答对的是 0 条", conclusion)
        self.assertNotIn("独立答对的只有第 10 条", conclusion)


if __name__ == "__main__":
    unittest.main()
