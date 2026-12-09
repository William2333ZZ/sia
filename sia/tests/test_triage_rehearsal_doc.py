"""docs/research/triage-rehearsal.md 的计数必须与逐条表、decision-policy.md 点名的单号对得上。"""

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
DOC = (ROOT / "docs" / "research" / "triage-rehearsal.md").read_text(encoding="utf-8")
POLICY = (ROOT / "docs" / "agents" / "decision-policy.md").read_text(encoding="utf-8")

NAMED = [155, 161, 169, 180, 188, 214, 240, 245, 250]


def rows():
    table = DOC.partition("## 逐条")[2].partition("\n说明：")[0]
    out = {}
    for ln in table.splitlines():
        m = re.match(r"\| (\d+) \|", ln)
        if m:
            out[int(m.group(1))] = [c.strip() for c in ln.strip().strip("|").split("|")][-1]
    return out


class TriageRehearsalDoc(unittest.TestCase):
    def test_table_has_20_rows(self):
        self.assertEqual(len(rows()), 20)

    def test_named_issues_are_in_policy_examples(self):
        for n in NAMED:
            self.assertIn(f"#{n}", POLICY)

    def test_numbers_match_table(self):
        r = rows()
        loose = sum(v.startswith("是") for v in r.values())
        strict = loose - (1 if r[214].startswith("是") else 0)
        indep = [n for n in r if n not in NAMED]
        agree = sum(r[n].startswith("是") for n in indep)
        self.assertEqual((loose, strict), (11, 10))
        self.assertEqual((agree, len(indep)), (6, 11))
        self.assertIn("11/20 = 55%", DOC)
        self.assertIn("10/20 = 50%", DOC)
        self.assertIn("6/11 = 55%", DOC)
        self.assertNotIn("6/13", DOC.partition("旧稿")[0])

    def test_contamination_list_in_doc(self):
        section = DOC.partition("- **污染说明**")[2].partition("\n\n")[0]
        for n in NAMED:
            self.assertIn(f"#{n}", section)

    def test_233_line_consistent_with_table(self):
        r = rows()
        self.assertEqual((r[161], r[233]), ("否", "否"))
        self.assertIn("两次都错", DOC)
        self.assertNotIn("一次对、一次错", DOC)


if __name__ == "__main__":
    unittest.main()
