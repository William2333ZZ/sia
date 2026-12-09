"""真实分诊基准 1/3：数据能读、条数为 29，报告的汇总数与逐条表自洽（不写死一致率）。"""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((ROOT / "sia" / "tests" / "triage_bench" / "part-1.json").read_text(encoding="utf-8"))
DOC = (ROOT / "docs" / "research" / "triage-bench-1.md").read_text(encoding="utf-8")
CATS = ["一致", "不一致", "上交", "缺材料"]
WHYS = ["说明没写清", "规则缺口", "真实决定与规则不符", "材料仍不够"]


def table():
    body = DOC.partition("## 逐条")[2].partition("\n## ")[0]
    out = []
    for ln in body.splitlines():
        m = re.match(r"\| (\d+) \|", ln)
        if m:
            cells = [c.strip() for c in ln.strip().strip("|").split(" | ")]
            assert len(cells) == 5, ln
            out.append({"id": int(m.group(1)), "dec": cells[1], "real": cells[2], "cat": cells[3], "why": cells[4]})
    return out


def summary(label):
    m = re.search(rf"^- {label}：(\d+)", DOC, re.M)
    assert m, label
    return int(m.group(1))


class TriageBenchPart1(unittest.TestCase):
    def test_data_has_29_cases_with_truth(self):
        self.assertEqual(len(DATA), 29)
        for c in DATA:
            for k in ("issue", "title", "body", "reviewer_comments", "decided_at", "truth"):
                self.assertIn(k, c)
            self.assertIsInstance(c["truth"]["approved"], bool)

    def test_table_covers_every_case_once(self):
        self.assertEqual([r["id"] for r in table()], [c["issue"] for c in DATA])

    def test_summary_matches_table(self):
        rows = table()
        for cat in CATS:
            self.assertEqual(summary(cat), sum(r["cat"] == cat for r in rows), cat)
        self.assertEqual(summary("合计"), len(rows))
        self.assertTrue(all(r["cat"] in CATS for r in rows))

    def test_truth_and_category_agree(self):
        truth = {c["issue"]: c["truth"]["approved"] for c in DATA}
        for r in table():
            self.assertTrue(r["real"].startswith("批准" if truth[r["id"]] else "未批准"), r)
            said_yes = r["dec"].startswith("决定：批准")
            if r["cat"] in ("一致", "不一致"):
                self.assertEqual(said_yes == truth[r["id"]], r["cat"] == "一致", r)
            elif r["cat"] == "上交":
                self.assertTrue(r["dec"].startswith("决定：上交给人"), r)
            else:
                self.assertTrue(r["dec"].startswith("决定：缺材料"), r)

    def test_disagreements_have_one_reason_category(self):
        rows = table()
        counted = {w: 0 for w in WHYS}
        for r in rows:
            if r["cat"] == "不一致":
                hits = [w for w in WHYS if r["why"].startswith(w + "：")]
                self.assertEqual(len(hits), 1, r)
                counted[hits[0]] += 1
            elif r["cat"] != "缺材料":
                self.assertEqual(r["why"], "—")
        for w in WHYS:
            self.assertEqual(summary(w), counted[w], w)
        self.assertEqual(sum(counted.values()), summary("不一致"))

    def test_missing_material_each_says_what(self):
        for r in table():
            if r["cat"] == "缺材料":
                self.assertTrue(r["why"].startswith("缺："), r)
                self.assertIsNotNone(re.search(rf"^- #{r['id']}：", DOC, re.M))


if __name__ == "__main__":
    unittest.main()
