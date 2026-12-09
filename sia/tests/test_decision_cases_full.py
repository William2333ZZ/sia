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


if __name__ == "__main__":
    unittest.main()
