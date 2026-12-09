"""真实分诊基准 2/3：数据能读、条数对、报告的汇总数与逐条表自洽（不写死一致率）。"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PART = ROOT / "sia/tests/triage_bench/part-2.json"
REPORT = ROOT / "docs/research/triage-bench-2.md"
CATEGORIES = {"说明没写清", "规则缺口", "真实决定与规则不符", "材料仍不够"}


def _section(text, title):
    m = re.search(r"^## %s\n(.*?)(?=^## |\Z)" % re.escape(title), text, re.S | re.M)
    assert m, "报告缺“%s”一节" % title
    return m.group(1)


def _table(section):
    rows = []
    for line in section.splitlines():
        if line.startswith("|") and not line.startswith("| ---") and not line.startswith("| 单号"):
            rows.append([c.strip() for c in line.strip().strip("|").split(" | ")])
    return rows


def _kind(decision_line):
    d = decision_line.split("：", 1)[1]
    if d.startswith("上交给人"):
        return "上交"
    if d.startswith("缺材料"):
        return "缺材料"
    if d.startswith("批准"):
        return "approve"
    if d.startswith(("不批准", "并入", "先观察")):
        return "reject"
    raise AssertionError("认不出的决定：" + decision_line)


class TriageBench2(unittest.TestCase):
    def setUp(self):
        self.cases = json.loads(PART.read_text(encoding="utf-8"))
        self.text = REPORT.read_text(encoding="utf-8")
        self.rows = _table(_section(self.text, "逐条"))

    def test_data_has_29_cases_with_truth(self):
        self.assertEqual(len(self.cases), 29)
        for c in self.cases:
            self.assertIsInstance(c["truth"]["approved"], bool)

    def test_items_list_exists(self):
        self.assertTrue((ROOT / "sia/tests/triage_bench/items-2.txt").read_text(encoding="utf-8").strip())

    def test_table_has_one_row_per_case_in_order(self):
        self.assertEqual([r[0] for r in self.rows], ["#%d" % c["issue"] for c in self.cases])

    def test_each_row_class_follows_the_fixed_rule(self):
        for row, case in zip(self.rows, self.cases):
            lines = row[1].split("<br>")
            self.assertEqual(len(lines), 3, row[0])
            k = _kind(lines[0])
            if k in ("上交", "缺材料"):
                expect = k
            else:
                expect = "一致" if (k == "approve") == case["truth"]["approved"] else "不一致"
            self.assertEqual(row[3], expect, row[0])
            # 真实结果列与数据里的 approved 一致
            self.assertEqual(row[2].startswith("批准"), case["truth"]["approved"], row[0])

    def test_summary_matches_table(self):
        summary = _section(self.text, "汇总")
        for label in ("一致", "不一致", "上交", "缺材料"):
            m = re.search(r"^- %s：(\d+) 条$" % label, summary, re.M)
            self.assertTrue(m, label)
            self.assertEqual(int(m.group(1)), sum(1 for r in self.rows if r[3] == label), label)
        self.assertIn("共 %d 条" % len(self.rows), summary)

    def test_every_disagreement_has_one_reason_category(self):
        section = _section(self.text, "不一致的原因")
        reasons = {r[0]: r[1] for r in _table(section)}
        disagree = {r[0] for r in self.rows if r[3] == "不一致"}
        self.assertEqual(set(reasons), disagree)
        for n, cat in reasons.items():
            self.assertIn(cat, CATEGORIES, n)
        for label in CATEGORIES:
            m = re.search(r"^- %s：(\d+) 条$" % label, section, re.M)
            self.assertTrue(m, label)
            self.assertEqual(int(m.group(1)), sum(1 for c in reasons.values() if c == label), label)


if __name__ == "__main__":
    unittest.main()
