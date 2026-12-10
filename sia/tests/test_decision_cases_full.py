"""Check the full triage case set cites only rules that exist in the policy."""

import json
from pathlib import Path
import unittest

from sia.tests.test_decision_policy import policy_rules

DATA = json.loads(
    (Path(__file__).parent / "decision_cases_full.json").read_text(encoding="utf-8")
)
CASES = DATA["cases"]
ROOT = Path(__file__).resolve().parents[2]


class DecisionCasesFull(unittest.TestCase):
    def test_well_formed(self):
        self.assertTrue(CASES)
        ids = [c["issue"] for c in CASES]
        self.assertEqual(len(ids), len(set(ids)))
        for c in CASES:
            for key in ("title", "status", "decision", "final", "reason", "verdict", "note"):
                self.assertIsInstance(c.get(key), str, (c["issue"], key))
            self.assertTrue(c["reason"], c["issue"])
            self.assertIsInstance(c["rules"], list)
            self.assertIn(c["verdict"], DATA["verdicts"], c["issue"])

    def test_every_cited_rule_exists(self):
        rules = policy_rules()
        self.assertTrue(rules)
        for c in CASES:
            for r in c["rules"]:
                self.assertIn(r, rules, f"#{c['issue']} cites missing rule {r}")

    def test_covered_verdicts_cite_a_rule(self):
        for c in CASES:
            if c["verdict"] in ("一致", "推断一致", "不同"):
                self.assertTrue(c["rules"], f"#{c['issue']} has verdict without rule")

    def test_coverage_doc_lists_every_differing_case(self):
        doc = (ROOT / "docs/research/triage-coverage.md").read_text(encoding="utf-8")
        for c in CASES:
            if c["verdict"] == "不同":
                self.assertIn(f"#{c['issue']}", doc)

    def test_no_stale_claim_about_case_1_wording(self):
        doc = (ROOT / "docs/research/triage-coverage.md").read_text(encoding="utf-8")
        note = next(c for c in CASES if c["issue"] == 185)["note"]
        for text in (doc, note):
            for line in text.splitlines():
                if "指不出等哪一张" in line:
                    self.assertIn("过时", line)
        self.assertNotIn("案例 1 的“决定”与记录不符", doc)

    def test_coverage_doc_counts_match_data(self):
        import re
        from collections import Counter

        doc = (ROOT / "docs/research/triage-coverage.md").read_text(encoding="utf-8")
        counts = Counter(c["verdict"] for c in CASES)
        rows = dict(re.findall(r"^\| (一致|推断一致|不同|未覆盖|无法判断)[^|]* \| (\d+) \|", doc, re.M))
        self.assertEqual(set(rows), set(DATA["verdicts"]))
        for v, n in rows.items():
            self.assertEqual(int(n), counts[v], v)
        self.assertIn(f"共 {len(CASES)} 条", doc)
        self.assertIn(f"| 合计 | {len(CASES)} |", doc)
        explained = counts["一致"] + counts["推断一致"]
        self.assertIn(
            f"规则能解释的：{explained} 条，其中有理由或结构依据的 {counts['一致']} 条，"
            f"仅凭标题推断的 {counts['推断一致']} 条",
            doc,
        )
        self.assertIn(f"## 规则得出不同结论的（{counts['不同']} 条）", doc)

    def test_inferred_verdict_means_no_recorded_reason(self):
        # #207's reason is a bare "不做。" with no rationale; allowed as title-only.
        for c in CASES:
            if c["verdict"] == "推断一致" and c["issue"] != 207:
                self.assertEqual(c["reason"], "无记录", c["issue"])

    def test_decision_column_is_real_decision(self):
        by = {c["issue"]: c for c in CASES}
        self.assertEqual(by[270]["decision"].split("（")[0], by[270]["final"])

    def test_reasons_carry_full_decision_maker_text(self):
        import re

        by = {c["issue"]: c for c in CASES}
        bench = Path(__file__).parent / "triage_bench"
        truth = {}
        for part in sorted(bench.glob("part-*.json")):
            d = json.loads(part.read_text(encoding="utf-8"))
            items = d if isinstance(d, list) else next(
                v for v in d.values() if isinstance(v, list)
            )
            for it in items:
                truth[it["issue"]] = it["truth"]["decision_maker_comments"]
        for issue, src in ((237, 237), (240, 237), (222, 222)):
            reason = by[issue]["reason"]
            self.assertNotIn("……", reason, issue)
            for comment in truth[src]:
                body = re.sub(r"^决定方(补充（一并做）)?：", "", comment)
                self.assertIn(body, reason, issue)

    def test_ellipsis_reasons_say_record_truncated(self):
        for c in CASES:
            if "……" in c["reason"]:
                self.assertIn("记录截断", c["reason"], c["issue"])


if __name__ == "__main__":
    unittest.main()
