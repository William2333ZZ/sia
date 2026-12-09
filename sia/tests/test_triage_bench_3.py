"""分诊基准第 3 份：数据能读、条数为 29，报告的汇总数与逐条表自洽（不写死一致率）。"""
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PART = ROOT / "sia" / "tests" / "triage_bench" / "part-3.json"
ITEMS = ROOT / "sia" / "tests" / "triage_bench" / "items-3.txt"
REPORT = ROOT / "docs" / "research" / "triage-bench-3.md"

REASONS = ("说明没写清", "规则缺口", "真实决定与规则不符", "材料仍不够")
CLASSES = ("一致", "不一致", "上交", "缺材料")


def _decision_kind(cell):
    m = re.search(r"决定：([^<]*)", cell)
    assert m, "逐条表里这一行没有“决定：”：%s" % cell[:60]
    d = m.group(1)
    if d.startswith(("不批准", "并入", "先观察")):
        return "reject"
    if d.startswith("批准"):
        return "approve"
    if d.startswith("上交给人"):
        return "escalate"
    if d.startswith("缺材料"):
        return "missing"
    raise AssertionError("认不出的决定种类：" + d)


def _rows():
    rows = {}
    for line in REPORT.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\| #(\d+) \| (.*) \| (批准|未批准)（[^|]*） \| (\S+) \| (\S*) \|$", line)
        if m:
            rows[int(m.group(1))] = m.groups()[1:]
    return rows


def _summary(label):
    m = re.search(r"^- %s：(\d+)$" % label, REPORT.read_text(encoding="utf-8"), re.M)
    assert m, "报告里缺汇总行“- %s：N”" % label
    return int(m.group(1))


class TriageBench3(unittest.TestCase):
    def test_data_loads_with_29_cases(self):
        data = json.loads(PART.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 29)
        self.assertEqual(len({c["issue"] for c in data}), 29)
        for c in data:
            for key in ("issue", "title", "body", "reviewer_comments", "decided_at", "truth"):
                self.assertIn(key, c)
            self.assertIsInstance(c["truth"]["approved"], bool)

    def test_items_list_covers_every_case(self):
        text = ITEMS.read_text(encoding="utf-8")
        for c in json.loads(PART.read_text(encoding="utf-8")):
            self.assertRegex(text, r"(?m)^#%d " % c["issue"])

    def test_table_has_one_row_per_case(self):
        data = json.loads(PART.read_text(encoding="utf-8"))
        self.assertEqual(set(_rows()), {c["issue"] for c in data})

    def test_each_row_matches_truth_and_rule(self):
        for c in json.loads(PART.read_text(encoding="utf-8")):
            cell, real, cls, why = _rows()[c["issue"]]
            self.assertEqual(real, "批准" if c["truth"]["approved"] else "未批准", c["issue"])
            kind = _decision_kind(cell)
            if kind == "escalate":
                expected = "上交"
            elif kind == "missing":
                expected = "缺材料"
            else:
                expected = "一致" if (kind == "approve") == c["truth"]["approved"] else "不一致"
            self.assertEqual(cls, expected, "#%d 的归类与口径不符" % c["issue"])
            if cls == "不一致":
                self.assertIn(why, REASONS, "#%d 的不一致原因不在四类之内" % c["issue"])
            else:
                self.assertEqual(why, "", "#%d 不是不一致，不该有原因" % c["issue"])

    def test_summary_numbers_match_table(self):
        rows = _rows()
        for k in CLASSES:
            self.assertEqual(_summary(k), sum(1 for r in rows.values() if r[2] == k), k)
        self.assertEqual(_summary("合计"), len(rows))
        for k in REASONS:
            self.assertEqual(_summary(k), sum(1 for r in rows.values() if r[3] == k), k)
        self.assertEqual(sum(_summary(k) for k in REASONS), _summary("不一致"))


if __name__ == "__main__":
    unittest.main()
