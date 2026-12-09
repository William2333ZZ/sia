"""triage-role.md must only cite rules that exist in decision-policy.md."""

import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
ROLE = (ROOT / "docs/agents/triage-role.md").read_text(encoding="utf-8")
POLICY = (ROOT / "docs/agents/decision-policy.md").read_text(encoding="utf-8")
CASES = {
    c["id"]: c
    for c in json.loads(
        (Path(__file__).parent / "decision_cases.json").read_text(encoding="utf-8")
    )["cases"]
}


def policy_ids():
    return set(re.findall(r"^### ([A-Z])\. ", POLICY, flags=re.MULTILINE))


def cited_ids(text):
    return set(re.findall(r"规则 ([A-Z])\b", text))


class TriageRole(unittest.TestCase):
    def test_cited_rules_exist(self):
        cited = cited_ids(ROLE)
        self.assertTrue(cited)
        self.assertLessEqual(cited, policy_ids(), cited - policy_ids())

    def test_rule_lines_cite_only_existing_rules(self):
        lines = re.findall(r"^规则：(.*)$", ROLE, flags=re.MULTILINE)
        self.assertGreaterEqual(len(lines), 3)
        for line in lines:
            for r in cited_ids(line):
                self.assertIn(r, policy_ids(), line)

    def test_examples_match_real_cases(self):
        for case_id in (2, 11, 12):
            section = ROLE.split(f"案例 {case_id}：", 1)[1].split("###")[0]
            self.assertEqual(
                cited_ids(section), set(CASES[case_id]["rules"]), case_id
            )

    def test_rule_l_quoted_verbatim(self):
        body = POLICY.split("### L. ", 1)[1].split("###", 1)[0]
        conclusion = re.search(r"\*\*结论\*\*：(.*)", body).group(1)
        self.assertIn(conclusion, ROLE)


if __name__ == "__main__":
    unittest.main()
